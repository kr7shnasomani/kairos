import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

// Recharts 3 makes every chart an svg with role="application" and tabIndex 0
// unless told otherwise. The SLA, Events and Model Gate charts were nameless tab stops, and a Pie
// adds a second, inert one of its own. A chart either names itself (`accessibilityLayer aria-label=`,
// as the overview does; never `title=`, which the browser draws as a black box over the chart's own hover box) or leaves the tab order (`accessibilityLayer={false}` inside a named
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
        if (!/accessibilityLayer=\{false\}/.test(m[2]) && !/\baria-label=/.test(m[2])) offenders.push(`${f}: <${m[1]}>`);
      }
    }
    expect(offenders).toEqual([]);
  });

  it("gives every chart the shared hover box, and no native one", () => {
    const offenders = sources.flatMap(([f, src]) => [
      ...[...src.matchAll(/<(?:BarChart|LineChart|AreaChart|PieChart)\b[^>]*\btitle=/g)].map(() => `${f}: title`),
      ...[...src.matchAll(/<Tooltip\b(?!\s+\{\.\.\.(?:BAR_)?TOOLTIP\})[^>]*>/g)].map((m) => `${f}: ${m[0]}`),
      // A chart that draws itself in again on every visit undoes an instant page.
      ...[...src.matchAll(/isAnimationActive=\{(?!false)[^}]*\}/g)].map((m) => `${f}: ${m[0]}`),
    ]);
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

  // The text tones are dark, heavy blocks as fills; the chart fills are too light to read as a legend's words.
  it("fills shapes with the chart colours and writes legends in grey", () => {
    const offenders = sources.flatMap(([f, src]) => [
      ...[...src.matchAll(/<(?:Bar|Cell|Area)\b[^>]*fill="var\(--(?!chart-)[^>]*>/g)].map((m) => `${f}: ${m[0]}`),
      ...[...src.matchAll(/<Legend\b(?!\s+\{\.\.\.LEGEND\})[^>]*>/g)].map((m) => `${f}: ${m[0]}`),
    ]);
    expect(offenders).toEqual([]);
  });
});
