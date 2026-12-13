import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

// Red team 2026-12-12: Recharts 3 makes every chart an svg with role="application" and tabIndex 0
// unless told otherwise. The SLA, Events and Model Gate charts were nameless tab stops, and a Pie
// adds a second, inert one of its own. A chart either names itself (`accessibilityLayer title=`,
// as the overview does) or leaves the tab order (`accessibilityLayer={false}` inside a named
// wrapper, as the shared Donut and BarList do), and every Pie sets `rootTabIndex={-1}`.
function files(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) return name === "node_modules" ? [] : files(p);
    return /\.tsx$/.test(name) && !/\.test\.tsx$/.test(name) ? [p] : [];
  });
}

describe("chart keyboard and screen-reader exposure", () => {
  const root = join(process.cwd(), "src");
  const sources = [...files(join(root, "app")), ...files(join(root, "components"))].map((f) => [f.slice(root.length), readFileSync(f, "utf8")] as const);

  it("names every chart root or keeps it out of the tab order", () => {
    const offenders: string[] = [];
    for (const [f, src] of sources) {
      for (const m of src.matchAll(/<(BarChart|LineChart|AreaChart|PieChart|ComposedChart|RadialBarChart|ScatterChart|RadarChart)\b([^>]*)>/g)) {
        if (!/accessibilityLayer=\{false\}/.test(m[2]) && !/\btitle=/.test(m[2])) offenders.push(`${f}: <${m[1]}>`);
      }
    }
    expect(offenders).toEqual([]);
  });

  it("keeps every Pie layer out of the tab order", () => {
    const offenders: string[] = [];
    for (const [f, src] of sources) {
      // Up to the closing tag: a prop like `filter((d) => d.value > 0)` holds a ">".
      for (const m of src.matchAll(/<Pie\b([\s\S]*?)<\/Pie>/g)) {
        if (!/rootTabIndex=\{-1\}/.test(m[1])) offenders.push(f);
      }
    }
    expect(offenders).toEqual([]);
  });
});
