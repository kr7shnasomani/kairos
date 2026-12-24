import { readFileSync } from "node:fs";
import { join } from "node:path";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { SystemMap } from "./system-map";
import { ALWAYS_ON, features, lineLength, lines, partKeys, partOf, timeline } from "./system-map-data";

const repo = (...path: string[]) => readFileSync(join(process.cwd(), "..", ...path), "utf8");
const text = (key: Parameters<typeof partOf>[0]) => JSON.stringify(partOf(key));

/** The map answers a judge's or a buyer's questions, so a number in it must be the number in the code. */
describe("system map figures match the backend", () => {
  it("push limit and the wait before a brief", () => {
    const config = repo("backend", "api", "config.py");
    expect(config).toMatch(/MAX_PUSH_PER_USER_PER_HOUR: int = 6\b/);
    expect(text("del")).toContain("six an hour");
    expect(config).toMatch(/LATE_ARRIVAL_WINDOW_MINUTES: int = 5\b/);
    expect(text("evt")).toContain("wait 5 min");
  });

  it("deadlines of a conflict", () => {
    expect(repo("backend", "api", "services", "graph.py")).toContain('sla_hours = 24 if track == "engineering" else 5 * 24');
    expect(text("conf")).toContain("Small: 5 days");
    expect(text("conf")).toContain("Safety value: 24 h");
  });

  it("lookups the root cause agent has, and how far back it reads", () => {
    const tools = repo("backend", "api", "services", "rca_agent.py").match(/^TOOLS: dict\[str, str\] = \{\n([\s\S]*?)^\}/m)![1];
    expect(tools.match(/^ {4}"/gm)).toHaveLength(6);
    expect(repo("backend", "api", "routers", "search.py")).toContain("timedelta(days=90)");
    expect(text("rca")).toContain("six lookup tools and a 90-day timeline");
  });

  it("queues, and kinds of item in the graph", () => {
    const queues = repo("backend", "workers", "celery_app.py").matchAll(/\{"queue": "(\w+)"\}/g);
    expect(new Set([...queues].map((q) => q[1])).size).toBe(6);
    expect(text("job")).toContain("six queues");
    expect(repo("db", "neo4j", "init_schema.cypher").match(/^CREATE CONSTRAINT \w+_id_unique/gm)).toHaveLength(6);
    expect(text("neo")).toContain("six kinds of item");
  });
});

describe("system map paths", () => {
  it("follows the eight features of Capabilities, in the same order", () => {
    const page = readFileSync(join(process.cwd(), "src", "app", "page.tsx"), "utf8");
    const capabilities = page.slice(page.indexOf("const capabilities"), page.indexOf("const audiences"));
    expect([...capabilities.matchAll(/^ {4}name: "([^"]+)"/gm)].map((m) => m[1])).toEqual(features.map((f) => f.name));
  });

  it("reaches every part and draws every line in at least one feature", () => {
    const used = new Set<string>(features.flatMap((f) => f.path.flat()));
    expect(partKeys.filter((k) => !used.has(k) && !ALWAYS_ON.includes(k))).toEqual([]);
    expect(Object.keys(lines).filter((k) => !used.has(k))).toEqual([]);
  });

  it("measures a line with corners", () => {
    expect(lineLength("M10 10H30V5H25")).toBe(30);
  });

  it.each(features)("$name: a part lights only once the line before it has arrived", (feature) => {
    const plan = timeline(feature);
    const order = feature.path.flat();
    for (const { key, at } of plan.lit) {
      if (key === "check") continue;
      for (const line of plan.lines) {
        if (order.indexOf(line.key) < order.indexOf(key)) expect(at).toBeGreaterThanOrEqual(line.to);
        else expect(line.from).toBeGreaterThanOrEqual(at);
      }
    }
    expect(plan.end).toBeGreaterThanOrEqual(Math.max(...plan.lines.map((l) => l.to)));
  });
});

describe("SystemMap", () => {
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    vi.useRealTimers();
  });

  /** Returns a function that says whether the map is on screen. */
  const stubScreen = () => {
    let tell: (e: { isIntersecting: boolean }[]) => void = () => {};
    vi.stubGlobal("IntersectionObserver", class {
      constructor(callback: typeof tell) { tell = callback; }
      observe() {}
      disconnect() {}
    });
    return (isIntersecting: boolean) => act(() => tell([{ isIntersecting }]));
  };

  const bar = () => screen.getByRole("slider");
  const lit = (name: RegExp) => within(screen.getByRole("group", { name: "Map of the parts of Kairos" })).getByRole("button", { name }).getAttribute("data-on");
  /** The words of every part are in the page to hold its height; only one is visible. */
  const openPart = () => screen.getAllByRole("heading", { level: 3 }).filter((h) => !h.closest(".invisible")).map((h) => h.textContent);

  it("starts dark, then lights the whole path at the end of the bar", () => {
    render(<SystemMap>Heading</SystemMap>);
    expect(lit(/^Event processing, /)).toBe("false");
    expect(lit(/^Audit log$/)).toBe("true");

    fireEvent.change(bar(), { target: { value: bar().getAttribute("max") } });
    expect(bar()).toHaveAttribute("aria-valuetext", "Result");
    for (const name of [/^Event processing, /, /^Brief engine, /, /^Delivery, /]) expect(lit(name)).toBe("true");
    expect(lit(/^Compliance, /)).toBe("false");
    // Moving the bar holds the map there.
    expect(screen.getAllByRole("button", { name: "Play the map" })).not.toHaveLength(0);
  });

  it("steps through the path with the arrow keys", () => {
    render(<SystemMap>Heading</SystemMap>);
    fireEvent.keyDown(bar(), { key: "ArrowRight" });
    expect(bar()).toHaveAttribute("aria-valuetext", "Step 1 of 4: Event processing");
    fireEvent.keyDown(bar(), { key: "ArrowRight" });
    expect(bar()).toHaveAttribute("aria-valuetext", "Step 2 of 4: Knowledge graph");
    fireEvent.keyDown(bar(), { key: "ArrowLeft" });
    expect(bar()).toHaveAttribute("aria-valuetext", "Step 1 of 4: Event processing");
  });

  it("opens a part on click and by keyboard, and holds it", () => {
    const scroll = vi.fn();
    Element.prototype.scrollIntoView = scroll; // jsdom has none
    render(<SystemMap>Heading</SystemMap>);
    fireEvent.click(screen.getByRole("button", { name: /^File vault, / }));
    expect(scroll).toHaveBeenCalled();
    expect(openPart()).toEqual(["File vault"]);
    fireEvent.keyDown(screen.getByRole("button", { name: /^Safety gate, / }), { key: "Enter" });
    expect(openPart()).toEqual(["Safety gate"]);
    expect(screen.getAllByRole("button", { name: "Play the map" })).not.toHaveLength(0);
  });

  it("offers every part outside the map too, which a narrow window does not show", () => {
    render(<SystemMap>Heading</SystemMap>);
    const map = screen.getByRole("group", { name: "Map of the parts of Kairos" });
    const tabs = within(screen.getByRole("group", { name: /feature to follow/i }));
    const offered = new Set<string>();
    for (const { name } of features) {
      fireEvent.click(tabs.getByRole("button", { name }));
      for (const button of screen.getAllByRole("button")) if (!map.contains(button)) offered.add(button.querySelector("span + span")?.textContent ?? button.textContent!);
    }
    expect(partKeys.map((key) => partOf(key).name).filter((name) => !offered.has(name))).toEqual([]);

    Element.prototype.scrollIntoView = vi.fn(); // jsdom has none
    fireEvent.click(within(screen.getByRole("group", { name: "Other parts" })).getByRole("button", { name: "Access check" }));
    expect(openPart()).toEqual(["Access check"]);
  });

  it("plays by itself: each step at its time, then the result, then the next feature", () => {
    vi.useFakeTimers();
    vi.spyOn(Element.prototype, "animate").mockImplementation(() => {
      let at = 0;
      let since: number | null = null;
      const now = () => (since === null ? at : at + Date.now() - since);
      return {
        get currentTime() { return now(); },
        set currentTime(ms: number) { at = ms; if (since !== null) since = Date.now(); },
        play() { since ??= Date.now(); },
        pause() { at = now(); since = null; },
        cancel() {},
      } as unknown as Animation;
    });
    const show = stubScreen();
    render(<SystemMap>Heading</SystemMap>);
    show(true);

    const wait = (ms: number) => act(() => { vi.advanceTimersByTime(ms); });
    for (const feature of features.slice(0, 2)) {
      expect(screen.getByRole("button", { name: feature.name })).toHaveAttribute("aria-pressed", "true");
      const plan = timeline(feature);
      let now = 0;
      const until = (ms: number) => { wait(ms - now); now = ms; };
      for (const [i, { key, at }] of plan.stops.entries()) {
        until(at + 5);
        expect(bar()).toHaveAttribute("aria-valuetext", `Step ${i + 1} of ${plan.stops.length}: ${partOf(key).name}`);
        expect(openPart()).toEqual([partOf(key).name]);
      }
      until(plan.end + 5);
      expect(bar()).toHaveAttribute("aria-valuetext", "Result");
      until(plan.total + 5);
    }
    expect(screen.getByRole("button", { name: features[2].name })).toHaveAttribute("aria-pressed", "true");
  });

  it("switches feature", () => {
    render(<SystemMap>Heading</SystemMap>);
    const tabs = within(screen.getByRole("group", { name: /feature to follow/i }));
    fireEvent.click(tabs.getByRole("button", { name: "Governance" }));
    expect(tabs.getByRole("button", { name: "Governance" })).toHaveAttribute("aria-pressed", "true");
    expect(bar()).toHaveAttribute("aria-valuetext", "Step 1 of 4: Knowledge graph");
  });

  it("plays only while it is on screen, and never by itself when motion is reduced", () => {
    const show = stubScreen();
    const play = vi.fn();
    vi.spyOn(Element.prototype, "animate").mockImplementation(() => ({ currentTime: 0, play, pause() {}, cancel() {} }) as unknown as Animation);

    const first = render(<SystemMap>Heading</SystemMap>);
    expect(play).not.toHaveBeenCalled();
    show(true);
    expect(play).toHaveBeenCalled();
    first.unmount();

    play.mockClear();
    vi.stubGlobal("matchMedia", (query: string) => ({ matches: query.includes("reduce") }));
    render(<SystemMap>Heading</SystemMap>);
    show(true);
    expect(play).not.toHaveBeenCalled();
    expect(bar()).toHaveAttribute("aria-valuetext", "Result");
  });
});
