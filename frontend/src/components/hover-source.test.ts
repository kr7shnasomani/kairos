import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

// The workspace has one hover effect per kind of control (docs/FRONTEND.md, Hover). Each page used
// to write its own, so the same kind of row went grey on one page, orange on the next and only
// underlined its text on a third. A row, card or button takes a shared class from globals.css, a
// text link underlines, and a quiet control (icon, menu item, tab, sort header) goes grey or dark.
const ALLOWED = new Set(["hover:underline", "hover:text-ink", "hover:bg-surface-2"]);
// The Plant State button colours the state's name, and hands it to the button's own hover colour.
const EXCEPTIONS = new Set(["/app/(app)/overview/page.tsx: group-hover:text-inherit"]);

function files(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) return files(p);
    return /\.tsx$/.test(name) && !/\.test\.tsx$/.test(name) ? [p] : [];
  });
}

const root = join(process.cwd(), "src");
const sources = [...files(join(root, "app/(app)")), ...files(join(root, "components"))].map((f) => [f.slice(root.length), readFileSync(f, "utf8")] as const);

describe("hover effects in the workspace", () => {
  it("uses only the shared effects", () => {
    const offenders = sources.flatMap(([f, src]) =>
      [...src.matchAll(/(?<![\w-])(?:[\w-]+:)*(?:group-|peer-)?hover:[^\s"'`}]+|(?<![\w-])lp-card\b/g)]
        .map((m) => m[0])
        .filter((c) => !ALLOWED.has(c))
        .map((c) => `${f}: ${c}`)
        .filter((o) => !EXCEPTIONS.has(o)),
    );
    expect(offenders).toEqual([]);
  });

  it("never underlines a row or card as well as filling it", () => {
    const offenders = sources.flatMap(([f, src]) =>
      [...src.matchAll(/["'`][^"'`\n]*\b(?:row-hover|lp-cell)\b[^"'`\n]*["'`]/g)].filter((m) => m[0].includes("hover:")).map((m) => `${f}: ${m[0]}`),
    );
    expect(offenders).toEqual([]);
    const css = readFileSync(join(root, "app/globals.css"), "utf8");
    expect(css).toMatch(/:is\(\.row-hover, \.lp-cell\) :is\(a, button\):hover \{\s*text-decoration: none;/);
  });
});
