"use client";

import { Fragment, memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { ALWAYS_ON, CHECK, STOPS, VIEW, features, lines, partKeys, partOf, timeline, type LineKey, type PartKey } from "./system-map-data";

/**
 * The landing page's system map. The browser's own animations move the lines and the bar, so nothing runs
 * per frame here; a timer wakes React only when the path reaches something. The words of every part are
 * built once, outside the component, so those renders skip them.
 *
 * Wide windows get the map. Below 72rem its labels would be too small to read, so the same path is a list.
 */
const timelines = features.map(timeline);
/** Never a step of any feature, so the narrow list offers them on their own. */
const others = partKeys.filter((key) => !timelines.some((t) => t.stops.some((s) => s.key === key)));
const isIn = (keys: readonly PartKey[], key: PartKey) => keys.includes(key);

/** How many things the path has reached: each part or check, then the result. */
const reached = (feature: number, at: number) =>
  timelines[feature].lit.filter((l) => at >= l.at).length + (at >= timelines[feature].end ? 1 : 0);

export function SystemMap({ children }: { children: React.ReactNode }) {
  const [feature, setFeature] = useState(0);
  const [phase, setPhase] = useState(0);
  const [picked, setPicked] = useState<PartKey | null>(null);
  const [playing, setPlaying] = useState(true);
  const [onScreen, setOnScreen] = useState(false);
  /** The bar comes first: its time is the map's clock. */
  const moving = useRef<Animation[]>([]);
  const from = useRef(0);
  const root = useRef<HTMLDivElement>(null);
  const bar = useRef<HTMLInputElement>(null);
  const fill = useRef<HTMLSpanElement>(null);
  const knob = useRef<HTMLSpanElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const wires = useRef(new Map<LineKey, SVGPathElement>());

  const plan = timelines[feature];
  const story = features[feature];
  const lit = useMemo(() => new Set<string>([...ALWAYS_ON, ...plan.lit.slice(0, phase).map((l) => l.key)]), [plan, phase]);
  const done = phase > plan.lit.length;
  const step = done ? plan.stops.length : plan.stops.filter((s) => lit.has(s.key)).length - 1;
  const open = picked ?? (done ? story.key : plan.stops[Math.max(0, step)].key);
  /** Nothing is reached yet, so the first part waits below with its steps dim. */
  const waiting = !picked && step < 0;

  const clock = () => Number(moving.current[0].currentTime);
  /** Go to a moment of a feature. A new feature mounts new wires, so the effect below starts it there. */
  const seek = useCallback((next: number, ms: number) => {
    from.current = ms;
    for (const a of moving.current) a.currentTime = ms;
    setFeature(next);
    setPhase(reached(next, ms));
  }, []);

  useLayoutEffect(() => {
    const move = (el: Element, frames: PropertyIndexedKeyframes, start = 0, end = plan.total) =>
      el.animate(frames, { delay: start, duration: end - start, endDelay: plan.total - end, fill: "both" });
    const made = [
      move(fill.current!, { transform: ["scaleX(0)", "scaleX(1)"] }),
      move(knob.current!, { transform: ["none", "translateX(100%)"] }),
      ...plan.lines.map((l) => move(wires.current.get(l.key)!, { strokeDashoffset: [1, 0] }, l.from, l.to)),
    ];
    for (const a of made) {
      a.pause();
      a.currentTime = from.current;
    }
    moving.current = made;
    return () => made.forEach((a) => a.cancel());
  }, [plan]);

  useEffect(() => {
    let still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const watch = new IntersectionObserver(([entry]) => {
      setOnScreen(entry.isIntersecting);
      if (!still) return;
      still = false; // only the first time: after that the visitor decides
      setPlaying(false);
      seek(0, timelines[0].total);
    }); // any part of it counts: in a small window the whole map is many screens tall
    if (root.current) watch.observe(root.current);
    return () => watch.disconnect();
  }, [seek]);

  const running = playing && onScreen;
  useEffect(() => {
    for (const a of moving.current) if (running) a.play(); else a.pause();
  }, [running, plan]);

  useEffect(() => {
    bar.current!.value = String(clock());
    if (!running) return;
    let timer = 0;
    const sleep = () => {
      const next = [...plan.lit.map((l) => l.at), plan.end].find((t) => t > clock()) ?? plan.total;
      timer = window.setTimeout(wake, next - clock() + 1);
    };
    const wake = () => {
      if (clock() >= plan.total) return seek((feature + 1) % features.length, 0);
      setPhase(reached(feature, clock()));
      sleep();
    };
    sleep();
    return () => clearTimeout(timer);
  }, [running, feature, phase, plan, seek]);

  const hold = (ms: number) => {
    setPlaying(false);
    setPicked(null);
    seek(feature, ms);
  };
  const choose = (next: number) => {
    const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    setPicked(null);
    setPlaying(!still);
    seek(next, still ? timelines[next].total : 0);
  };
  const pick = useCallback((key: PartKey) => {
    setPlaying(false);
    setPicked(key);
    // On a phone the part opens under the list, often below the screen.
    if (!window.matchMedia("(min-width: 48rem)").matches) panel.current?.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }, []);
  const toggle = () => {
    setPlaying(!playing);
    setPicked(null);
    if (!playing && clock() > plan.total - 50) seek(feature, 0);
  };
  const jump = (event: React.KeyboardEvent) => {
    const forward = event.key === "ArrowRight" || event.key === "ArrowUp";
    if (!forward && event.key !== "ArrowLeft" && event.key !== "ArrowDown") return;
    event.preventDefault();
    const stops = [0, ...plan.stops.map((s) => s.at), plan.end];
    hold((forward ? stops.find((t) => t > clock() + 1) : stops.findLast((t) => t < clock() - 1)) ?? clock());
  };

  const playButton = (className: string) => (
    <button
      type="button"
      onClick={toggle}
      aria-label={playing ? "Pause the map" : "Play the map"}
      className={`grid size-11 shrink-0 place-items-center bg-(--lp-band) text-(--lp-ink) transition-colors duration-150 hover:bg-(--lp-tab-line) ${className}`}
    >
      <svg viewBox="0 0 16 16" aria-hidden="true" className="size-4 fill-current">
        <path d={playing ? "M3 2h3.5v12H3zM9.500 2H13v12H9.500z" : "M3.500 1.500l10 6.500l-10 6.500z"} />
      </svg>
    </button>
  );

  const card = (
    <div className="flex h-full flex-col border border-(--lp-map-line) bg-(--lp-map-card) text-[13px] leading-[18px]">
      <div className="flex items-center justify-between border-b border-(--lp-map-line) pl-3.5">
        <p className="py-2.5 text-[12px] text-(--lp-dark-muted)">{story.who}</p>
        {playButton("min-[72rem]:hidden")}
      </div>
      {/* Every feature's words share one cell, so the card is as tall as the longest and never moves. */}
      <Stack items={asks} active={feature} className="px-3.5 pt-3.5 text-[14px]" />
      {/* Five steps is the longest path, so the narrow list keeps room for five. */}
      <ol className="my-auto min-h-[15.25rem] px-3.5 py-3 text-[13px] min-[72rem]:min-h-0">
        {plan.stops.map(({ key }, j) => (
          <li key={key} data-on={j <= step} className="group relative text-(--lp-dark-muted) transition-colors duration-300 data-[on=true]:text-white">
            {j ? (
              <span aria-hidden="true" className="absolute bottom-1/2 left-[4.5px] h-full w-px bg-(--lp-map-edge) min-[72rem]:hidden">
                <span className="block size-full origin-top scale-y-0 bg-(--lp-accent) transition-transform duration-500 group-data-[on=true]:scale-y-100" />
              </span>
            ) : null}
            <span className="hidden h-[22px] items-center gap-2.5 min-[72rem]:flex"><Tick />{partOf(key).name}</span>
            <button type="button" aria-pressed={open === key} onClick={() => pick(key)} className="flex min-h-11 w-full items-center gap-2.5 text-left min-[72rem]:hidden">
              <Tick />
              <span>{partOf(key).name}</span>
              <span className="ml-auto text-[12px] text-(--lp-dark-muted)">{partOf(key).sub}</span>
            </button>
          </li>
        ))}
      </ol>
      <div data-on={done} className="group m-3.5 mt-0 border border-(--lp-map-wire) px-3 pb-3 pt-2.5 transition-colors duration-300 data-[on=true]:border-(--lp-map-edge) data-[on=true]:bg-(--lp-map-box)">
        <p className="text-[12px] text-(--lp-map-sub)">Result</p>
        <Stack items={results} active={feature} className="mt-0.5 opacity-0 transition-opacity duration-300 group-data-[on=true]:opacity-100" />
      </div>
      <div role="group" aria-labelledby="other-parts" className="px-3.5 pb-3.5 min-[72rem]:hidden">
        <p id="other-parts" className="text-[12px] text-(--lp-dark-muted)">Other parts</p>
        <div className="mt-1.5 grid grid-cols-2 gap-1.5">
          {others.map((key) => (
            <button key={key} type="button" aria-pressed={open === key} onClick={() => pick(key)} className="min-h-11 border border-(--lp-map-edge) bg-(--lp-map-box) px-2 text-white last:odd:col-span-2 aria-pressed:border-(--lp-accent)">
              {partOf(key).name}
            </button>
          ))}
        </div>
      </div>
    </div>
  );

  return (
    <div ref={root}>
      <div className="flex items-start justify-between gap-6">
        <div>{children}</div>
        {playButton("hidden min-[72rem]:grid")}
      </div>

      <div role="group" aria-label="Feature to follow through the map" className="mt-10 grid grid-cols-2 gap-px border border-(--lp-map-line) bg-(--lp-map-line) sm:grid-cols-4 min-[72rem]:grid-cols-8">
        {features.map((f, i) => (
          <button
            key={f.name}
            type="button"
            aria-pressed={i === feature}
            onClick={() => choose(i)}
            className="min-h-11 bg-(--lp-dark) px-3 text-[14px] text-(--lp-dark-muted) transition-colors duration-150 hover:text-white aria-pressed:bg-(--lp-band) aria-pressed:text-(--lp-ink)"
          >
            {f.name}
          </button>
        ))}
      </div>

      <div className="mt-4 grid gap-3 md:max-[72rem]:grid-cols-[19rem_minmax(0,1fr)]">
        {/* The map. The card is laid over the space the drawing leaves for it. */}
        <div className="relative">
          <svg viewBox={`0 0 ${VIEW.w} ${VIEW.h}`} role="group" aria-label="Map of the parts of Kairos" className="hidden h-auto w-full min-[72rem]:block">
            {idleWires}
            {plan.lines.map(({ key }) => (
              <path
                key={`${feature}-${key}`}
                ref={(el) => { if (el) wires.current.set(key, el); else wires.current.delete(key); }}
                d={lines[key]}
                pathLength={1}
                strokeDasharray={1}
                strokeDashoffset={1}
                className="fill-none stroke-(--lp-accent) stroke-2"
              />
            ))}
            <rect x={724} y={56} width={150} height={352} className="fill-(--lp-map-card) stroke-(--lp-accent)" />
            <text x={724} y={46} className="fill-white text-[15px]">Plant memory</text>
            <text x={290} y={498} className="fill-(--lp-dark-muted) text-[13px]">Always on</text>
            {partKeys.map((key) => (
              <MapPart key={key} id={key} lit={lit.has(key)} open={open === key && !waiting} onOpen={pick} />
            ))}
            <g data-on={lit.has("check")} className="group">
              <rect x={CHECK.x - 7} y={CHECK.y - 7} width={14} height={14} className="fill-(--lp-map-box) stroke-(--lp-map-edge) transition-[fill] duration-300 group-data-[on=true]:fill-(--lp-accent-strong) group-data-[on=true]:stroke-(--lp-accent-strong)" />
              <path d={`M${CHECK.x - 3.5} ${CHECK.y}l2.5 2.5l4.5 -5`} className="fill-none stroke-(--lp-map-edge) [stroke-width:1.5] group-data-[on=true]:stroke-white" />
              <text x={CHECK.x} y={CHECK.y - 15} textAnchor="middle" className="fill-(--lp-dark-muted) text-[12.5px]">confidence</text>
            </g>
          </svg>
          <div className="h-full min-[72rem]:absolute min-[72rem]:left-0 min-[72rem]:top-[7.45%] min-[72rem]:h-[92.2%] min-[72rem]:w-[15.95%]">{card}</div>
        </div>

        {/* Every part's words share one cell for the same reason: the bar below must not move. */}
        <div ref={panel} className="grid scroll-mt-28 content-start border border-(--lp-map-line) bg-(--lp-map-card) p-4 min-[72rem]:grid-cols-[250px_minmax(0,1fr)] min-[72rem]:p-0">
          <Stack items={about} active={partKeys.indexOf(open)} className="min-[72rem]:border-r min-[72rem]:border-(--lp-map-line) min-[72rem]:p-4" />
          <div className="min-[72rem]:p-4">
            <StepMap key={`${open}-${waiting}`} id={open} waiting={waiting} />
            <StepList id={open} />
            <Stack items={builts} active={partKeys.indexOf(open)} />
          </div>
        </div>
      </div>

      {/* The real slider lies unseen over the drawn one, which moves without the page being laid out again. */}
      <div className="group relative mt-2 h-6">
        <span aria-hidden="true" className="absolute inset-x-0 top-[11px] h-0.5 bg-(--lp-map-wire)">
          <span ref={fill} style={{ transform: "scaleX(0)" }} className="block size-full origin-left bg-(--lp-accent)" />
        </span>
        <span ref={knob} aria-hidden="true" className="absolute left-0 right-3 top-1.5">
          <span className="block size-3 rounded-full bg-(--lp-accent) outline-offset-2 outline-white group-has-focus-visible:outline-2" />
        </span>
        <input
          ref={bar}
          type="range"
          min={0}
          max={plan.total}
          step="any"
          defaultValue={0}
          aria-label="Position in this feature's path"
          aria-valuetext={done ? "Result" : step < 0 ? "Start" : `Step ${step + 1} of ${plan.stops.length}: ${partOf(plan.stops[step].key).name}`}
          onChange={(event) => hold(Number(event.target.value))}
          onKeyDown={jump}
          className="lp-seek"
        />
      </div>
    </div>
  );
}

function Tick() {
  return <span aria-hidden="true" className="relative size-2.5 shrink-0 border border-(--lp-map-edge) bg-(--lp-map-card) transition-colors duration-300 group-data-[on=true]:border-(--lp-accent) group-data-[on=true]:bg-(--lp-accent)" />;
}

/** Renders every item in one grid cell and shows one, so the cell is always as tall as the tallest. */
function Stack({ items, active, className = "" }: { items: React.ReactNode[]; active: number; className?: string }) {
  return (
    <div className={`grid ${className}`}>
      {items.map((item, i) => (
        <div key={i} className={`min-w-0 [grid-area:1/1] ${i === active ? "" : "invisible"}`}>{item}</div>
      ))}
    </div>
  );
}

const MapPart = memo(function MapPart({ id, lit, open, onOpen }: { id: PartKey; lit: boolean; open: boolean; onOpen: (key: PartKey) => void }) {
  const { name, sub, box: [x, y, w, h] } = partOf(id);
  const cx = x + w / 2;
  const onKeyDown = (event: React.KeyboardEvent) => {
    if (event.key !== "Enter" && event.key !== " ") return;
    event.preventDefault();
    onOpen(id);
  };
  return (
    <g
      role="button"
      tabIndex={0}
      aria-label={sub ? `${name}, ${sub}` : name}
      aria-pressed={open}
      data-on={lit}
      onClick={() => onOpen(id)}
      onKeyDown={onKeyDown}
      className="lp-map-part"
      data-stop={isIn(STOPS, id)}
    >
      <rect x={x} y={y - h / 2} width={w} height={h} />
      {id === "door" ? (
        <text transform={`translate(${cx + 5} ${y}) rotate(-90)`} textAnchor="middle" className="text-[16px]">{name}</text>
      ) : (
        <text x={cx} y={sub ? y - 3 : y + 5} textAnchor="middle" className="text-[16px]">{name}</text>
      )}
      {sub ? <text x={cx} y={y + 14} textAnchor="middle" data-sub="" className="text-[13px]">{sub}</text> : null}
    </g>
  );
});

const STEP = { w: 980, h: 184, row: 36, box: 29 };

/** The steps inside a part, left to right, appearing one after another. */
function StepMap({ id, waiting }: { id: PartKey; waiting: boolean }) {
  const columns = partOf(id).steps.map((s) => (Array.isArray(s) ? s : [s]));
  const n = columns.length;
  const least = n > 5 ? 20 : 30;
  const w = Math.min(182, (STEP.w - (n - 1) * least) / n);
  const gap = Math.min(60, (STEP.w - n * w) / (n - 1));
  const mid = (count: number, i: number) => STEP.h / 2 + (i - (count - 1) / 2) * STEP.row;
  return (
    <svg viewBox={`0 0 ${STEP.w} ${STEP.h}`} role="img" aria-label={`Steps: ${partOf(id).steps.flat().join(", ")}`} data-waiting={waiting} className="lp-map-steps hidden h-auto w-full min-[72rem]:block">
      {columns.map((column, c) => {
        const x = c * (w + gap);
        const before = columns[c - 1] ?? [];
        const paired = before.length === column.length && column.length > 1;
        return (
          <g key={c} style={{ animationDelay: `${150 + c * 280}ms` }}>
            {before.flatMap((_, p) => column.map((_, q) => (paired && p !== q ? null : (
              <path key={`${p}-${q}`} d={`M${x - gap} ${mid(before.length, p)}H${x - gap / 2}V${mid(column.length, q)}H${x}`} className="fill-none stroke-(--lp-accent)" />
            ))))}
            {column.map((label, q) => (
              <Fragment key={label}>
                <rect x={x + 0.5} y={mid(column.length, q) - STEP.box / 2} width={w - 1} height={STEP.box} className={`fill-(--lp-map-box) ${c === n - 1 ? "stroke-(--lp-accent)" : "stroke-(--lp-map-edge)"}`} />
                <text x={x + w / 2} y={mid(column.length, q) + 4.5} textAnchor="middle" className={`fill-white ${w < 150 ? "text-[13px]" : "text-[14px]"}`}>{label}</text>
              </Fragment>
            ))}
          </g>
        );
      })}
    </svg>
  );
}

/** The same steps, top to bottom, for narrow windows. As tall as the longest list, so the bar stays put. */
const LIST_HEIGHT = Math.max(...partKeys.map((key) => partOf(key).steps.reduce<number>((sum, s) => sum + 10 + Math.ceil([s].flat().length / 2) * 38, 0)));
function StepList({ id }: { id: PartKey }) {
  return (
    <ol style={{ minHeight: LIST_HEIGHT }} className="mt-4 text-center text-[13px] leading-[18px] text-white min-[72rem]:hidden">
      {partOf(id).steps.map((s, i) => (
        <li key={i}>
          {i ? <span aria-hidden="true" className="mx-auto block h-2.5 w-px bg-(--lp-accent)" /> : null}
          <div className={Array.isArray(s) ? "grid grid-cols-2 gap-1.5" : ""}>
            {(Array.isArray(s) ? s : [s]).map((label) => (
              <p key={label} className="flex items-center justify-center border last:odd:col-span-2 border-(--lp-map-edge) bg-(--lp-map-box) px-2 py-1.5">{label}</p>
            ))}
          </div>
        </li>
      ))}
    </ol>
  );
}

function Built({ id }: { id: PartKey }) {
  const { built, safe } = partOf(id);
  return (
    <dl className="mt-3.5 grid gap-3 border-t border-(--lp-map-line) pt-3 text-pretty text-[14px] leading-5 text-white min-[72rem]:grid-cols-2 min-[72rem]:gap-7">
      <div><dt className="text-[12px] leading-4 text-(--lp-dark-muted)">Built with</dt><dd className="mt-0.5">{built}</dd></div>
      <div><dt className="text-[12px] leading-4 text-(--lp-dark-muted)">Safeguards</dt><dd className="mt-0.5">{safe}</dd></div>
    </dl>
  );
}

const asks = features.map((f) => <p key={f.name}>{f.ask}</p>);
const results = features.map((f) => (
  <Fragment key={f.name}>
    <p>{f.result}</p>
    <p className="mt-1 text-[12px] leading-4 text-(--lp-map-sub)">{f.note}</p>
  </Fragment>
));
const about = partKeys.map((key) => (
  <Fragment key={key}>
    <p className="text-[12px] leading-4 text-(--lp-dark-muted)">Inside this part</p>
    <h3 className="mt-1.5 text-[20px] text-white">{partOf(key).name}</h3>
    <p className="mt-2.5 text-pretty text-[14px] leading-5 text-(--lp-map-sub)">{partOf(key).does}</p>
  </Fragment>
));
const builts = partKeys.map((key) => <Built key={key} id={key} />);
const idleWires = Object.entries(lines).map(([key, d]) => <path key={key} d={d} className="fill-none stroke-(--lp-map-wire)" />);
