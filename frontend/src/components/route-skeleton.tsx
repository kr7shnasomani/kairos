"use client";

import { usePathname } from "next/navigation";
import { cn } from "@/lib/utils";
import { CardSkeleton, KpiCardSkeleton, Skeleton, SpinnerPanel, TableSkeleton, TextLines } from "./skeleton";
import { StatPillsSkeleton } from "./stat-pills";
import { BackLink, PageHeader, PageIcon } from "./ui";

/* Each page's own outline while it loads, chosen by path. The sign-in check, the route fallback, error
   recovery and the pages' own loading states all draw it, so a page takes shape once and only fills in.
   The title, its icon and the back link are the real ones, so they never change. When a page's layout
   changes, change its entry here; the test checks the titles and back links against the pages. */

type Block =
  | number // the space before the next block, in spacing units (6 = mt-6)
  | { k: "kpis"; n: number } // KpiCard row in a mesh
  | { k: "pills"; n: number } // StatPills
  | { k: "filters"; tabs: number[][]; search?: boolean } // FilterTabs groups, by the width of each tab
  | { k: "table"; cols: number; rows: number; row?: number; bar?: number } // bar: its toolbar's height
  | { k: "chart"; plot: number } // the plot's height in px, as ChartCard takes it
  | { k: "card"; lines: number; h: number; p?: number; head?: boolean; className?: string } // head: a ruled heading
  | { k: "note"; h: number; p: number } // one line of text in a box
  | { k: "strip"; cols: string; n: number; h: number; p?: number } // facts side by side in one box
  | { k: "canvas"; h: number } // a graph canvas: the spinner, as the canvas itself shows
  | { k: "form"; cols?: string; fields: number; h: number; p?: number; drop?: boolean; inline?: boolean; plain?: boolean } // plain: no heading over the fields
  | { k: "grid"; cols: string; gap: number; n: number; lines: number; h: number; p?: number }
  | { k: "split"; cols: string; gap: number; columns: Block[][] }
  | { k: "copilot" };

/* Heights are in --u, one px of the type scale. `h` holds from lg up; `p` is for a phone, where text wraps, and
   is given only where the page would otherwise grow under the finger. */
interface Shape {
  title?: string; // left out on a record page, whose title is the record's name
  idTitle?: boolean; // the record's id, already in the address
  back?: string; // the parent page named in the back link
  card?: boolean; // a record's header, in its own white box
  compact?: boolean;
  tabs?: boolean; // the Health / Settings tabs
  noInfo?: boolean;
  actions?: number[]; // widths of the buttons beside the title
  badges?: number;
  blocks: Block[];
}

const kpis = (n = 4): Block => ({ k: "kpis", n });
const pills = (n: number): Block => ({ k: "pills", n });
const filters = (tabs: number[][], search = false): Block => ({ k: "filters", tabs, search });
const table = (cols: number, rows: number, row?: number, bar?: number): Block => ({ k: "table", cols, rows, row, bar });
const chart = (plot: number): Block => ({ k: "chart", plot });
const card = (lines: number, h: number, p?: number): Block => ({ k: "card", lines, h, p });
const panel = (lines: number, h: number, p?: number): Block => ({ k: "card", lines, h, p, head: true });
const note = (h: number, p = 44): Block => ({ k: "note", h, p });
const split = (cols: string, gap: number, ...columns: Block[][]): Block => ({ k: "split", cols, gap, columns });

const EVEN = "lg:grid-cols-2";
const SUMMARY = "sm:grid-cols-2 lg:grid-cols-[minmax(0,1.25fr)_repeat(3,minmax(130px,0.55fr))]";
const ASIDE_300 = "lg:grid-cols-[minmax(0,1fr)_300px]";
const ASIDE_320 = "lg:grid-cols-[minmax(0,1fr)_320px]";
const RECORD = { card: true, compact: true, noInfo: true } as const;

// Most specific first: the first pattern that matches the whole path wins.
export const ROUTES: Array<[RegExp, Shape]> = [
  [/^\/overview$/, { title: "Plant Overview", actions: [142, 142], blocks: [6, kpis(), 4, chart(180), 4, split("lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]", 4, [table(3, 5, 53, 11), 4, panel(4, 162)], [table(1, 8, 53, 11)])] }],
  [/^\/overview\/coverage$/, { title: "Knowledge Coverage", back: "Overview", blocks: [6, card(2, 140, 218), 6, table(6, 10, 53, 13)] }],
  [/^\/overview\/cross-site$/, { title: "Cross-Site Pattern Alerts", back: "Overview", blocks: [6, note(43, 80), 3, { k: "grid", cols: EVEN, gap: 3, n: 6, lines: 4, h: 182, p: 202 }] }],
  [/^\/overview\/plant-state$/, { title: "Plant Operating State", back: "Overview", blocks: [5, split(ASIDE_300, 5, [card(2, 162, 182), 5, card(6, 297, 540)], [card(8, 329, 300)])] }],
  [/^\/briefs(\/saved)?$/, { title: "Briefs", blocks: [6, filters([[72, 151]]), 4, table(6, 3, 86, 13), 4, table(6, 6, 86, 13)] }],
  [/^\/briefs\/[^/]+$/, { ...RECORD, back: "Briefs", badges: 1, blocks: [5, split("lg:grid-cols-[minmax(0,1fr)_340px]", 5, [card(2, 105, 140), 5, card(1, 78), 5, panel(3, 179, 180)], [card(4, 211, 194), 5, panel(6, 324, 334)])] }],
  [/^\/copilot$/, { title: "Copilot", blocks: [{ k: "copilot" }] }],
  [/^\/assets$/, { title: "Assets", actions: [115, 161], blocks: [5, { k: "strip", cols: "sm:grid-cols-[10rem_minmax(0,1fr)]", n: 2, h: 99 }, 4, table(6, 14, 38, 13)] }],
  [/^\/assets\/bootstrap$/, { title: "Asset Identity Confirmation", back: "Assets", blocks: [5, card(1, 94, 114), 6, panel(4, 267, 260), 6, panel(6, 400, 600)] }],
  [/^\/assets\/register$/, { title: "Register Assets", back: "Assets", blocks: [6, { k: "form", cols: "sm:grid-cols-2", fields: 6, h: 356 }, 6, panel(3, 209)] }],
  [/^\/assets\/[^/]+$/, { ...RECORD, back: "Assets", badges: 1, blocks: [{ k: "strip", cols: "sm:grid-cols-3", n: 3, h: 72 }, 6, split(EVEN, 5, [panel(6, 347)], [panel(7, 347)]), 6, split(EVEN, 5, [panel(2, 204)], [panel(3, 204)]), 6, panel(8, 540)] }],
  [/^\/events$/, { title: "Operational Events", actions: [92], blocks: [5, filters([[97, 100, 90, 105, 80], [101]], true), 4, chart(180), 4, table(6, 10, 56)] }],
  [/^\/events\/[^/]+$/, { ...RECORD, back: "Events", badges: 1, blocks: [5, split(EVEN, 5, [card(2, 102), 6, panel(6, 344)], [panel(9, 496)])] }],
  [/^\/field\/voice$/, { title: "Voice Note", blocks: [6, split(ASIDE_300, 5, [{ k: "form", fields: 1, h: 211, p: 260, plain: true }], [card(6, 258)])] }],
  [/^\/field\/voice\/[^/]+$/, { title: "Voice Note", compact: true, blocks: [6, split(ASIDE_300, 5, [card(1, 92, 132)], [card(6, 290)])] }],
  [/^\/field\/deviation$/, { title: "Deviation Flag", blocks: [6, split("xl:grid-cols-[minmax(0,1fr)_300px]", 5, [{ k: "form", fields: 3, h: 477, p: 536, plain: true }], [card(9, 371, 354)])] }],
  [/^\/field\/elicitation\/[^/]+$/, { title: "Knowledge Capture", compact: true, blocks: [6, card(5, 205)] }],
  [/^\/rca$/, { title: "RCA Workspace", blocks: [6, { k: "form", cols: "sm:grid-cols-2 lg:grid-cols-4", fields: 3, inline: true, h: 257, p: 587 }] }],
  [/^\/graph$/, { title: "Temporal Asset Graph", blocks: [6, { k: "strip", cols: "sm:grid-cols-3", n: 3, h: 105, p: 313 }, 4, { k: "strip", cols: "xl:grid-cols-[2fr_3fr_1fr]", n: 3, h: 98, p: 301 }, 4, { k: "canvas", h: 642 }] }],
  [/^\/compliance$/, { title: "Compliance", blocks: [6, kpis(3), 4, split(EVEN, 4, [chart(220)], [chart(220)]), 4, table(6, 10, 61, 12)] }],
  [/^\/compliance\/nonconformance$/, { title: "Non-Conformance Tracking", back: "Compliance", blocks: [5, pills(2), 4, filters([[72, 110, 125, 102]]), 4, table(6, 10, 99)] }],
  [/^\/compliance\/audit-pack$/, { title: "Audit Pack Assembly", back: "Compliance", actions: [138], blocks: [5, pills(3), 4, filters([[76, 85]]), 4, table(5, 10, 120)] }],
  [/^\/governance$/, { title: "Governance", blocks: [6, kpis(), 6, note(72), { k: "grid", cols: "md:grid-cols-2 xl:grid-cols-4", gap: 0, n: 8, lines: 3, h: 203 }] }],
  [/^\/governance\/conflicts$/, { title: "Conflicts", back: "Governance", blocks: [5, pills(3), 4, filters([[72, 120, 103], [80, 112, 95]]), 4, table(7, 10, 53)] }],
  [/^\/governance\/conflicts\/[^/]+$/, { ...RECORD, back: "Conflicts", badges: 3, blocks: [5, split(ASIDE_320, 5, [panel(4, 218, 392), 6, { k: "canvas", h: 500 }], [{ k: "form", fields: 1, h: 285 }])] }],
  [/^\/governance\/moc$/, { title: "Management of Change", back: "Governance", blocks: [5, filters([[65, 98, 108, 102]]), 4, table(6, 6, 53)] }],
  [/^\/governance\/moc\/[^/]+$/, { ...RECORD, idTitle: true, back: "MoC queue", badges: 1, blocks: [5, split(ASIDE_320, 4, [panel(4, 197, 352), 4, panel(2, 121, 164), 4, panel(2, 135, 153), 6, { k: "canvas", h: 441 }], [{ k: "form", fields: 1, h: 206 }, 3, note(36)])] }],
  [/^\/governance\/quarantine$/, { title: "Quarantine", back: "Governance", blocks: [5, pills(3), 4, filters([[72, 104, 110], [128]]), 4, table(7, 14, 38)] }],
  [/^\/governance\/sla$/, { title: "SLA Report", back: "Governance", blocks: [5, kpis(), 6, split(EVEN, 6, [chart(240)], [chart(240)]), 6, chart(200), 6, table(6, 10, 53)] }],
  [/^\/governance\/circuit-breaker$/, { title: "Circuit Breaker", back: "Governance", blocks: [5, kpis(), 4, chart(200), 4, card(4, 207)] }],
  [/^\/governance\/model-gate$/, { title: "Model Gate", back: "Governance", actions: [110], blocks: [5, note(45), 4, kpis(), 5, table(6, 5, 38, 10)] }],
  [/^\/governance\/push-volume-gate$/, { title: "Push-Volume Gate", back: "Governance", actions: [125], blocks: [5, note(45), 4, kpis(), 6, table(5, 4, 53, 10)] }],
  [/^\/governance\/timestamp-drift$/, { title: "Timestamp Drift", back: "Governance", blocks: [5, kpis(), 6, table(6, 6, 57)] }],
  [/^\/audit$/, { title: "Audit Trail", actions: [106], blocks: [4, table(5, 10, 57, 13)] }],
  [/^\/documents$/, { title: "Documents", actions: [85, 133], blocks: [4, filters([[78, 101, 121]]), 3, table(6, 10, 58)] }],
  [/^\/documents\/compare$/, { title: "Compare Versions", back: "Documents", blocks: [6, { k: "form", cols: "sm:grid-cols-3", fields: 2, inline: true, h: 152, p: 282 }, 6, card(2, 153, 153)] }],
  [/^\/documents\/ingest$/, { title: "Ingest a Document", back: "Documents", blocks: [6, split("lg:grid-cols-[minmax(0,1.35fr)_minmax(260px,0.65fr)]", 4, [{ k: "form", cols: "sm:grid-cols-2", fields: 4, drop: true, h: 537 }], [card(7, 283)])] }],
  [/^\/documents\/[^/]+\/topology$/, { ...RECORD, noInfo: false, idTitle: true, back: "Document", blocks: [5, split("lg:grid-cols-[minmax(0,1fr)_280px]", 4, [{ k: "canvas", h: 539 }], [card(5, 200)])] }],
  [/^\/documents\/[^/]+$/, { ...RECORD, idTitle: true, back: "Documents", badges: 2, blocks: [5, { k: "grid", cols: "sm:grid-cols-2 xl:grid-cols-4", gap: 3, n: 4, lines: 1, h: 102 }, 6, split(ASIDE_320, 5, [panel(3, 155, 193), 6, panel(7, 322, 380)], [panel(11, 592, 900)])] }],
  [/^\/projects$/, { title: "Engineering Portfolio", blocks: [6, { k: "strip", cols: SUMMARY, n: 4, h: 100 }, 6, split("lg:grid-cols-[220px_minmax(0,1fr)]", 4, [card(14, 600)], [card(14, 700)])] }],
  [/^\/offboarding$/, { title: "Expert Handovers", blocks: [6, { k: "strip", cols: SUMMARY, n: 4, h: 112, p: 364 }, 6, { k: "grid", cols: "md:grid-cols-2 xl:grid-cols-3", gap: 4, n: 4, lines: 4, h: 177 }] }],
  [/^\/offboarding\/[^/]+$/, { title: "Expert Handover", back: "Expert Handovers", blocks: [5, card(1, 94), 5, split("lg:grid-cols-[260px_minmax(0,1fr)]", 5, [card(6, 264)], [card(2, 137), 4, { k: "form", fields: 1, h: 234 }, 4, { k: "form", fields: 1, h: 213 }])] }],
  [/^\/settings$/, { title: "System Settings", tabs: true, blocks: [8, { k: "card", lines: 4, h: 266, p: 274, className: "max-w-3xl" }] }],
  [/^\/system-health$/, { title: "System Health", tabs: true, actions: [96], blocks: [5, note(53), 6, split("xl:grid-cols-[1.7fr_1fr]", 6, [table(4, 11, 60, 11)], [table(2, 8, 45, 11)])] }],
];

export const GENERIC: Shape = { blocks: [6, card(1, 90), 5, split(EVEN, 5, [card(5, 200)], [card(5, 200)]), 5, card(4, 160)] };

export function shapeFor(pathname: string): Shape {
  return ROUTES.find(([re]) => re.test(pathname))?.[1] ?? GENERIC;
}

const u = (n: number) => `calc(${n} * var(--u))`;
const minH = (h: number, p = 0) => ({ "--h": u(h), "--p": u(p) }) as React.CSSProperties;
const HOLD = "min-h-(--p) lg:min-h-(--h)";
const BOX = `min-w-0 border border-line bg-surface ${HOLD}`;

/** A white box the size of a button or tab, with a bar where its label goes. */
function Chip({ width, className }: { width: number; className?: string }) {
  return (
    <span className={cn("inline-flex shrink-0 items-center border border-line bg-surface", className)} style={{ width: u(width) }}>
      <Skeleton className="h-3 w-full" />
    </span>
  );
}

function BlockView({ block }: { block: Block }) {
  if (typeof block === "number") return <div style={{ height: `calc(${block} * var(--spacing))` }} />;
  switch (block.k) {
    case "kpis":
      return (
        <div className={cn("mesh", block.n === 3 ? "grid-cols-1 sm:grid-cols-3" : "grid-cols-2 lg:grid-cols-4")}>
          {Array.from({ length: block.n }).map((_, i) => (
            <KpiCardSkeleton key={i} />
          ))}
        </div>
      );
    case "pills":
      return <StatPillsSkeleton n={block.n} />;
    case "filters":
      return (
        <div className="flex flex-wrap items-center gap-2">
          {block.tabs.map((group, i) => (
            <div key={i} className="flex max-w-full overflow-hidden pl-px">
              {group.map((width, j) => <Chip key={j} width={width} className="-ml-px h-8 px-3" />)}
            </div>
          ))}
          {block.search && <Chip width={308} className="h-9 max-w-full px-3" />}
        </div>
      );
    case "table":
      return <TableSkeleton cols={block.cols} rows={block.rows} rowHeight={block.row} toolbar={block.bar} />;
    case "chart":
      return (
        <div className="flex min-w-0 flex-col border border-line bg-surface p-4" style={{ height: `calc(${block.plot}px + 85 * var(--u))` }}>
          <Skeleton className="h-3 w-32 shrink-0" />
          <Skeleton className="mt-2.5 h-2.5 w-44 shrink-0" />
          <Skeleton className="mt-4 min-h-0 flex-1" />
        </div>
      );
    case "card":
      return block.head ? (
        <div className={BOX} style={minH(block.h, block.p)}>
          <div className="border-b border-line px-4 py-3.5 sm:px-5"><Skeleton className="my-0.5 h-3 w-36" /></div>
          <div className="px-4 pb-5 pt-1 sm:px-5"><TextLines lines={block.lines} /></div>
        </div>
      ) : (
        <CardSkeleton className={cn(HOLD, block.className)} style={minH(block.h, block.p)} lines={block.lines} />
      );
    case "note":
      return <div className={cn(BOX, "flex items-center px-4 sm:px-5")} style={minH(block.h, block.p)}><Skeleton className="h-3 w-80 max-w-full" /></div>;
    case "strip":
      return (
        <div className={cn("grid", BOX, block.cols)} style={minH(block.h, block.p)}>
          {Array.from({ length: block.n }).map((_, i) => (
            <div key={i} className="flex min-w-0 flex-col justify-center gap-3 border-line px-5 py-4 max-sm:not-first:border-t sm:not-first:border-l">
              <Skeleton className="h-2.5 w-24 max-w-full" />
              <Skeleton className="h-5 w-32 max-w-full" />
            </div>
          ))}
        </div>
      );
    case "canvas":
      return <SpinnerPanel label="Loading" className="h-[340px] lg:h-(--h)" style={minH(block.h)} />;
    case "form":
      return (
        <div className={cn(BOX, "p-5")} style={minH(block.h, block.p)}>
          {!block.plain && <Skeleton className="mb-5 h-3 w-32" />}
          {block.drop && <Skeleton className="mb-5 h-30 w-full" />}
          <div className={cn("grid items-end gap-4", block.cols)}>
            {Array.from({ length: block.fields }).map((_, i) => (
              <div key={i}>
                <Skeleton className="h-3 w-24" />
                <Skeleton className="mt-2 h-9 w-full" />
              </div>
            ))}
            {block.inline && <Skeleton className="h-9 w-32" />}
          </div>
          {!block.inline && <Skeleton className="mt-5 h-9 w-36" />}
        </div>
      );
    case "grid":
      return (
        <div className={cn(block.gap === 0 ? "mesh" : "grid", block.cols)} style={{ gap: `calc(${block.gap} * var(--spacing))` }}>
          {Array.from({ length: block.n }).map((_, i) => (
            <CardSkeleton key={i} className={HOLD} style={minH(block.h, block.p)} lines={block.lines} />
          ))}
        </div>
      );
    case "split":
      return (
        <div className={cn("grid items-start", block.cols)} style={{ gap: `calc(${block.gap} * var(--spacing))` }}>
          {block.columns.map((column, i) => (
            <div key={i} className="min-w-0">
              {column.map((b, j) => <BlockView key={j} block={b} />)}
            </div>
          ))}
        </div>
      );
    case "copilot":
      return null;
  }
}

/** The Copilot fills the window and brings its own padding: a centred title, four prompts, and the
 *  composer in its white foot. */
function CopilotOutline() {
  return (
    <div role="status" aria-busy="true" aria-label="Loading" className="flex h-[calc(100dvh-64px)] w-full flex-col lg:h-dvh">
      <div className="mx-auto flex w-full max-w-3xl flex-1 flex-col justify-center px-4 pb-10 pt-20 sm:px-6">
        <h1 className="display flex items-center gap-3 text-hero text-ink"><PageIcon />Copilot</h1>
        <div className="mesh mt-8 sm:grid-cols-2" aria-hidden="true">
          {Array.from({ length: 4 }).map((_, i) => (
            <div key={i} className="flex min-h-18 flex-col gap-2.5 bg-surface p-4">
              <Skeleton className="h-3 w-5/6" />
              <Skeleton className="h-3 w-1/2" />
            </div>
          ))}
        </div>
      </div>
      <div className="border-t border-line bg-surface pb-4 pt-3" aria-hidden="true">
        <div className="mx-auto max-w-3xl px-4 sm:px-6">
          <div className="flex h-15.5 items-center border border-line px-4"><Skeleton className="h-3 w-40" /></div>
          <div className="mt-2 flex justify-center text-label"><TextBar className="h-2.5 w-72 max-w-full" /></div>
        </div>
      </div>
    </div>
  );
}

/** A placeholder with the height of the text it stands for. */
function TextBar({ className }: { className: string }) {
  return <span className="flex h-[1lh] items-center"><Skeleton className={className} /></span>;
}

function OutlineHeader({ shape, pathname }: { shape: Shape; pathname: string }) {
  const parts = pathname.split("/");
  // A record's id, as its page prints it. The address may hold a stray "%", which would throw.
  let id = parts.at(shape.back === "Document" ? -2 : -1) ?? "";
  try { id = decodeURIComponent(id); } catch { /* shown as typed */ }
  return (
    <>
      {shape.tabs && (
        <div className="mb-5 flex gap-1 border-b border-line text-body text-muted" aria-hidden="true">
          <span className="-mb-px inline-flex min-h-11 items-center border-b-2 border-transparent px-3">Health</span>
          <span className="-mb-px inline-flex min-h-11 items-center border-b-2 border-transparent px-3">Settings</span>
        </div>
      )}
      {shape.back && <BackLink href={parts.slice(0, -1).join("/")}>{shape.back}</BackLink>}
      <PageHeader
        className={shape.back && "mt-4"}
        compact={shape.compact}
        card={shape.card}
        title={shape.title ?? (shape.idTitle ? <span className="tabular">{id}</span> : <TextBar className="h-5 w-64 max-w-full" />)}
        lede={shape.card && shape.noInfo && <TextBar className="h-3 w-80 max-w-full" />}
        info={!shape.noInfo}
        actions={
          shape.actions ? shape.actions.map((w, i) => <Chip key={i} width={w} className="button-size" />)
          : shape.badges ? Array.from({ length: shape.badges }).map((_, i) => <Skeleton key={i} className="h-5 w-18" />)
          : undefined
        }
      />
    </>
  );
}

/** The loading outline of the page at `pathname` (the current path when omitted). `body` leaves out the
 *  header, for a page that has already drawn its own. */
export function RouteSkeleton({ pathname, body = false }: { pathname?: string; body?: boolean }) {
  const current = usePathname();
  const path = pathname ?? current ?? "";
  const shape = shapeFor(path);
  if (path === "/copilot") return <CopilotOutline />;
  return (
    <div role="status" className="mx-auto max-w-[1400px]" aria-busy="true" aria-label="Loading">
      {!body && <OutlineHeader shape={shape} pathname={path} />}
      <div aria-hidden="true">
        {shape.blocks.map((b, i) => <BlockView key={i} block={b} />)}
      </div>
    </div>
  );
}
