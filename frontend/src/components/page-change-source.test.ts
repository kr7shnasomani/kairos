import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

// Moving between pages showed an empty page for a tenth of a second: the shell faded each page in from
// nothing, System Health drew nothing until it knew the user, and tiles rose in one after another.
// docs/FRONTEND.md, Page changes.
function files(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) return files(p);
    return /\.tsx$/.test(name) && !/\.test\.tsx$/.test(name) ? [p] : [];
  });
}

const root = join(process.cwd(), "src");
const pages = files(join(root, "app/(app)")).map((f) => [f.slice(root.length), readFileSync(f, "utf8")] as const);

describe("changing pages", () => {
  it("dissolves in the shell and nowhere starts from an empty page", () => {
    expect(readFileSync(join(root, "components/app-shell.tsx"), "utf8")).toMatch(/<ViewTransition key=\{pathname\} name="page" share="page"/);
    expect(readFileSync(join(root, "app/globals.css"), "utf8")).not.toMatch(/\.app-route\s*\{[^}]*animation/);
    const offenders = pages.flatMap(([f, src]) =>
      [...src.matchAll(/\bstagger\b|animate-\[(?:rise-in|page-in)|opacity-0"/g)].map((m) => `${f}: ${m[0]}`));
    expect(offenders).toEqual([]);
  });

  it("never draws nothing, and never asks who is signed in, before a page can show", () => {
    const offenders = pages.filter(([f]) => f.endsWith("/page.tsx")).flatMap(([f, src]) =>
      [...src.matchAll(/^  if \([^)]*(?:=== null|loading|ready|authorized)[^)]*\) return null;|useEffect\(\(\) => \{\s*(?:let alive = true;\s*)?getMe\(/gm)].map((m) => `${f}: ${m[0]}`));
    expect(offenders).toEqual([]);
  });
});
