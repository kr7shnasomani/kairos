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

  // Blue means "opens something". Ten pages had orange links beside blue ones to the same records.
  it("never colours a link orange", () => {
    const offenders = sources.flatMap(([f, src]) =>
      [...src.matchAll(/<(?:Link|a)\b[^<]*?(?<![\w:-])text-accent(?![\w-])|(?<![\w:-])text-accent(?![\w-])[^\n]*<LinkArrow/g)].map((m) => `${f}: ${m[0].slice(-60)}`),
    );
    expect(offenders).toEqual([]);
  });
});

describe("tables in the workspace", () => {
  // A paged table's footer says "Showing 1-25 of 712"; three tables said the total again above the header.
  it("count their rows only in the footer", () => {
    const offenders = sources.filter(([, src]) => /pageSize=|<Pager/.test(src))
      .flatMap(([f, src]) => src.split("\n").filter((line) => /(?:\.length|matched)\} of \$?\{[\w.]+(?:length|total)\} (?:events|findings|assets|documents|items|entries)/.test(line) && !line.includes("sr-only")).map((line) => `${f}: ${line.trim()}`));
    expect(offenders).toEqual([]);
  });

  // Four queues had a row of tiles that said the same numbers as the filter tabs right below them.
  it("never say a filter tab's count again on a tile", () => {
    const names = (src: string, field: string) => [...src.matchAll(new RegExp(`label: "([^"]+)", ${field}:`, "g"))].map((m) => m[1]);
    const offenders = sources.flatMap(([f, src]) => {
      const tabs = new Set(names(src, "count"));
      return names(src, "value").filter((n) => tabs.has(n)).map((n) => `${f}: ${n}`);
    });
    expect(offenders).toEqual([]);
  });
});

// The owner's rule: a status mark matches the square chrome. A radio button and the recording light stay round.
describe("status marks", () => {
  it("are square", () => {
    const round = new Set(["/app/(app)/field/elicitation/[workOrderId]/page.tsx", "/components/voice-recorder.tsx"]);
    const offenders = sources.flatMap(([f, src]) =>
      [...src.matchAll(/["'`][^"'`\n]*(?<![\w-])size-(?:1|1\.5|2|2\.5|3)(?![\w.])[^"'`\n]*["'`]/g)].filter((m) => m[0].includes("rounded-full")).map((m) => `${f}: ${m[0]}`),
    ).filter((o) => !round.has(o.slice(0, o.indexOf(": "))));
    expect(offenders).toEqual([]);
  });
});

// A white Cancel on a white dialog read as text in a frame.
describe("the way out of a dialog or a form", () => {
  it("is grey everywhere", () => {
    const offenders = sources.flatMap(([f, src]) =>
      [...src.matchAll(/<Button\b(?:(?!<Button\b|<\/Button>)[\s\S])*?>\s*(?:Cancel|Close)\s*<\/Button>/g)].filter((m) => !m[0].includes('variant="cancel"')).map((m) => `${f}: ${m[0]}`),
    );
    expect(offenders).toEqual([]);
  });
});
