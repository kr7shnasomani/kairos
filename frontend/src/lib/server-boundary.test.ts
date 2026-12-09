import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

// Red team 2026-11-30: the document page (a server component) called statusTone() from
// components/ui.tsx, a "use client" module. Unit tests and `next build` both passed; the page
// crashed only when rendered. Calling a function, not rendering a component, across that
// boundary throws, so a server file may import only components (capitalised) from ui.tsx.
function files(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) return name === "node_modules" ? [] : files(p);
    return /\.tsx?$/.test(name) && !/\.test\.tsx?$/.test(name) ? [p] : [];
  });
}

describe("server components and client-only helpers", () => {
  it("no server file imports a function from the client-only components/ui", () => {
    const root = join(process.cwd(), "src");
    const offenders: string[] = [];
    for (const f of [...files(join(root, "app")), ...files(join(root, "components"))]) {
      const src = readFileSync(f, "utf8");
      if (/^\s*["']use client["']/m.test(src.split("\n").slice(0, 3).join("\n"))) continue;
      for (const m of src.matchAll(/import\s*\{([^}]*)\}\s*from\s*["']@\/components\/ui["']/g)) {
        for (const name of m[1].split(",").map((n) => n.trim().replace(/^type\s+/, "")).filter(Boolean)) {
          if (/^[a-z]/.test(name) && !m[1].includes(`type ${name}`)) offenders.push(`${f.slice(root.length)}: ${name}`);
        }
      }
    }
    expect(offenders).toEqual([]);
  });
});
