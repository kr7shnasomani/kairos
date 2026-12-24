import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

/**
 * The landing's eval bars carry a code comment saying they come from
 * benchmark/RESULTS.md. This proves it, so the constants cannot drift
 * from the benchmark of record unnoticed.
 */
describe("landing eval figures match the benchmark of record", () => {
  const results = readFileSync(join(process.cwd(), "..", "benchmark", "RESULTS.md"), "utf8");
  const page = readFileSync(join(process.cwd(), "src", "app", "page.tsx"), "utf8");

  const badgeFor = (label: string) => {
    const m = page.match(new RegExp(`label: "${label}"[^}]*badge: "(\\d+)/(\\d+)"`));
    expect(m, `could not find the ${label} bar in page.tsx`).not.toBeNull();
    return `${m![1]}/${m![2]}`;
  };

  it("retrieval badge appears in RESULTS.md", () => {
    expect(results).toContain(badgeFor("Retrieval"));
  });

  it("provenance badge appears in RESULTS.md", () => {
    expect(results).toContain(badgeFor("Provenance"));
  });

  // Drift resolved 2026-08-22. This carried an it.fails() marker while the
  // landing showed 34/37 against RESULTS.md's 33/37. The marker was built to
  // start failing the moment the two agreed, and it did: main's landing now
  // reads 33/37 at 89%, matching the benchmark of record. Marker removed.
  it("answer-quality badge appears in RESULTS.md", () => {
    expect(results).toContain(badgeFor("Answer quality"));
  });
});

/** A hand-exported mermaid SVG carries width="100%" and no height, so its <img> on
 *  the public docs page collapses to 0x0 and the diagram renders blank. */
describe("system diagrams carry an intrinsic size", () => {
  const dir = join(process.cwd(), "public", "diagrams");
  const srcs = readdirSync(dir).filter((f) => f.endsWith(".svg"));

  it("finds the seven diagrams", () => {
    expect(srcs).toHaveLength(7);
  });

  it.each(srcs)("%s has a pixel width and height (tools/render_diagrams.sh --stamp-only)", (src) => {
    const svg = readFileSync(join(dir, src), "utf8");
    expect(svg).toMatch(/^<svg[^>]* width="\d+" height="\d+"/);
  });
});
