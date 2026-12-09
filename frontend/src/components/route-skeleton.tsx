"use client";

import { usePathname } from "next/navigation";
import { cn } from "@/lib/utils";
import { Skeleton, SpinnerPanel, TableSkeleton } from "./skeleton";

/* Each page's own outline while it loads, chosen by path. The shell's sign-in check, the route
   fallback and error recovery all showed one generic outline, so every page loaded as the same
   cards and then jumped into its real shape. A route with no entry keeps the generic outline. */

type Block =
  | { k: "kpis"; n: number } // KpiCard row in a mesh
  | { k: "pills"; n: number } // StatPills
  | { k: "filters"; n: number; search?: boolean } // FilterTabs / selects / search box
  | { k: "table"; cols: number; rows?: number }
  | { k: "chart"; h: number }
  | { k: "card"; lines: number; h?: number }
  | { k: "canvas"; h: number } // a graph canvas: the spinner, as the canvas itself shows
  | { k: "form"; fields: number; cols?: 1 | 2 | 3 } // labelled inputs in a card
  | { k: "grid"; cols: 2 | 3; n: number; lines: number }
  | { k: "split"; main: Block[]; aside: Block[]; wide?: "aside" | "even" }
  | { k: "briefs" } // the inbox's priority tables
  | { k: "copilot" };

interface Shape {
  back?: boolean; // the small "< Parent" link above the title
  compact?: boolean; // a record's own header (title size, one-line lede)
  titleCard?: boolean; // that header sits in a white card (Asset, Event, Handover)
  tabs?: boolean; // the Health / Settings tabs
  actions?: number; // buttons right of the title
  lede?: number; // lede lines, 2 by default
  blocks: Block[];
}

const kpis = (n = 4): Block => ({ k: "kpis", n });
const pills = (n: number): Block => ({ k: "pills", n });
const filters = (n: number, search = false): Block => ({ k: "filters", n, search });
const table = (cols: number, rows?: number): Block => ({ k: "table", cols, rows });
const card = (lines: number): Block => ({ k: "card", lines });
const split = (main: Block[], aside: Block[], wide?: "aside" | "even"): Block => ({ k: "split", main, aside, wide });

const REVIEW_QUEUE = (n: number, cols: number): Shape => ({ back: true, blocks: [pills(n), filters(2), table(cols, 10)] });

// Most specific first: the first pattern that matches the whole path wins.
const ROUTES: Array<[RegExp, Shape]> = [
  [/^\/overview$/, { actions: 1, lede: 3, blocks: [kpis(), { k: "chart", h: 190 }, split([card(5)], [card(5)], "even")] }],
  [/^\/overview\/coverage$/, { back: true, lede: 3, blocks: [card(2), filters(0, true), table(6, 10)] }],
  [/^\/overview\/cross-site$/, { back: true, lede: 3, blocks: [{ k: "grid", cols: 2, n: 6, lines: 3 }] }],
  [/^\/overview\/plant-state$/, { back: true, blocks: [split([card(2), { k: "grid", cols: 2, n: 4, lines: 2 }], [card(6)])] }],
  [/^\/briefs$/, { lede: 3, blocks: [{ k: "briefs" }] }],
  [/^\/briefs\/[^/]+$/, { back: true, compact: true, blocks: [split([card(2), card(4)], [card(4), card(3), card(3)])] }],
  [/^\/copilot$/, { blocks: [{ k: "copilot" }] }],
  [/^\/assets$/, { actions: 2, lede: 3, blocks: [card(2), filters(2, true), table(7, 12)] }],
  [/^\/assets\/bootstrap$/, { back: true, lede: 3, blocks: [card(1), card(3), card(4)] }],
  [/^\/assets\/register$/, { back: true, lede: 3, blocks: [{ k: "form", fields: 6, cols: 2 }, card(3)] }],
  [/^\/assets\/[^/]+$/, { back: true, compact: true, titleCard: true, blocks: [kpis(3), split([card(8)], [card(5)], "even"), split([card(2)], [card(3)], "even")] }],
  [/^\/events$/, { actions: 1, blocks: [filters(5, true), { k: "chart", h: 150 }, table(6, 8)] }],
  [/^\/events\/[^/]+$/, { back: true, compact: true, titleCard: true, blocks: [split([card(2), card(8)], [card(6)])] }],
  [/^\/field\/voice$/, { lede: 3, blocks: [split([card(5)], [card(5)])] }],
  [/^\/field\/voice\/[^/]+$/, { compact: true, blocks: [split([card(4)], [card(5)])] }],
  [/^\/field\/deviation$/, { blocks: [split([{ k: "form", fields: 3 }], [card(6)])] }],
  [/^\/field\/elicitation\/[^/]+$/, { compact: true, blocks: [card(4), card(4)] }],
  [/^\/rca$/, { lede: 3, blocks: [{ k: "form", fields: 3, cols: 3 }, filters(3)] }],
  [/^\/graph$/, { lede: 3, blocks: [kpis(3), { k: "form", fields: 2, cols: 2 }, { k: "canvas", h: 480 }] }],
  [/^\/compliance$/, { lede: 3, blocks: [kpis(3), split([{ k: "chart", h: 150 }], [{ k: "chart", h: 150 }], "even"), filters(4), table(6, 8)] }],
  [/^\/compliance\/nonconformance$/, { back: true, lede: 3, blocks: [pills(3), filters(4), table(6, 8)] }],
  [/^\/compliance\/audit-pack$/, { back: true, actions: 1, lede: 3, blocks: [pills(3), filters(2), table(6, 6)] }],
  [/^\/governance$/, { lede: 3, blocks: [kpis(), { k: "grid", cols: 3, n: 8, lines: 3 }] }],
  [/^\/governance\/conflicts$/, REVIEW_QUEUE(4, 8)],
  [/^\/governance\/conflicts\/[^/]+$/, { back: true, compact: true, blocks: [split([{ k: "grid", cols: 2, n: 2, lines: 3 }, { k: "canvas", h: 300 }], [{ k: "form", fields: 1 }])] }],
  [/^\/governance\/moc$/, REVIEW_QUEUE(3, 6)],
  [/^\/governance\/moc\/[^/]+$/, { back: true, compact: true, blocks: [split([{ k: "grid", cols: 2, n: 2, lines: 3 }, card(2), card(2)], [{ k: "form", fields: 1 }, card(1)])] }],
  [/^\/governance\/quarantine$/, REVIEW_QUEUE(4, 7)],
  [/^\/governance\/sla$/, { back: true, lede: 3, blocks: [kpis(), split([{ k: "chart", h: 150 }], [{ k: "chart", h: 150 }], "even"), { k: "chart", h: 120 }] }],
  [/^\/governance\/circuit-breaker$/, { back: true, blocks: [kpis(), { k: "chart", h: 120 }, card(3)] }],
  [/^\/governance\/model-gate$/, { back: true, actions: 1, blocks: [kpis(), card(2)] }],
  [/^\/governance\/push-volume-gate$/, { back: true, actions: 1, lede: 3, blocks: [kpis(), table(5, 4)] }],
  [/^\/governance\/timestamp-drift$/, { back: true, lede: 3, blocks: [kpis(), table(6, 4)] }],
  [/^\/audit$/, { actions: 1, blocks: [filters(1, true), table(5, 12)] }],
  [/^\/documents$/, { actions: 2, lede: 3, blocks: [filters(3), table(6, 12)] }],
  [/^\/documents\/compare$/, { back: true, blocks: [{ k: "form", fields: 2, cols: 2 }, card(2)] }],
  [/^\/documents\/ingest$/, { back: true, lede: 3, blocks: [split([{ k: "form", fields: 5, cols: 2 }], [card(5)])] }],
  [/^\/documents\/[^/]+\/topology$/, { back: true, compact: true, blocks: [split([{ k: "canvas", h: 380 }], [card(6)]), table(3, 4)] }],
  [/^\/documents\/[^/]+$/, { back: true, compact: true, blocks: [kpis(), split([card(2), card(6)], [card(2), card(2), card(2)])] }],
  [/^\/projects$/, { lede: 3, blocks: [kpis(), split([card(4), card(6)], [card(12)], "aside")] }],
  [/^\/offboarding$/, { lede: 3, blocks: [kpis(), { k: "grid", cols: 3, n: 4, lines: 3 }] }],
  [/^\/offboarding\/[^/]+$/, { back: true, compact: true, titleCard: true, blocks: [split([card(5)], [card(4), card(4)], "aside")] }],
  [/^\/settings$/, { tabs: true, blocks: [split([card(4)], [], "even")] }],
  [/^\/system-health$/, { tabs: true, actions: 1, lede: 3, blocks: [card(1), split([table(4, 10)], [table(2, 8)], "even")] }],
];

export const GENERIC: Shape = { blocks: [card(1), split([card(5)], [card(5)], "even"), card(4)] };

export function shapeFor(pathname: string): Shape {
  return ROUTES.find(([re]) => re.test(pathname))?.[1] ?? GENERIC;
}

function Bars({ lines }: { lines: number }) {
  return (
    <>
      <Skeleton className="h-3 w-32" />
      {Array.from({ length: lines }).map((_, i) => (
        <Skeleton key={i} className={cn("mt-4 h-3", i % 3 === 0 ? "w-full" : i % 3 === 1 ? "w-5/6" : "w-2/3")} />
      ))}
    </>
  );
}

function Panel({ lines, className }: { lines: number; className?: string }) {
  return (
    <div className={cn("border border-line bg-surface p-5", className)}>
      <Bars lines={lines} />
    </div>
  );
}

function BlockView({ block }: { block: Block }) {
  switch (block.k) {
    case "kpis":
      return (
        <div className={cn("mesh", block.n === 3 ? "grid-cols-1 sm:grid-cols-3" : "grid-cols-2 lg:grid-cols-4")}>
          {Array.from({ length: block.n }).map((_, i) => (
            <div key={i} className="flex min-h-[96px] flex-col gap-2 border-line bg-surface px-5 py-4">
              <Skeleton className="h-3 w-24" />
              <Skeleton className="mt-auto h-9 w-16" />
            </div>
          ))}
        </div>
      );
    case "pills":
      return (
        <div className="grid grid-cols-2 gap-2 sm:flex sm:flex-wrap">
          {Array.from({ length: block.n }).map((_, i) => (
            <div key={i} className="rounded-md border border-line bg-surface px-3 py-2 sm:w-28">
              <Skeleton className="h-3 w-16" />
              <Skeleton className="mt-2 h-5 w-10" />
            </div>
          ))}
        </div>
      );
    case "filters":
      return (
        <div className="flex flex-wrap items-center gap-3">
          {block.n > 0 && <Skeleton className="h-9 rounded-none" style={{ width: `${Math.min(block.n * 6, 30)}rem` }} />}
          {block.search && <Skeleton className="h-9 w-full max-w-xs rounded-none" />}
        </div>
      );
    case "table":
      return <TableSkeleton cols={block.cols} rows={block.rows ?? 8} />;
    case "chart":
      return (
        <div className="border border-line bg-surface p-5">
          <Skeleton className="h-3 w-32" />
          <Skeleton className="mt-4 w-full" style={{ height: block.h }} />
        </div>
      );
    case "card":
      return <Panel lines={block.lines} />;
    case "canvas":
      return <SpinnerPanel label="Loading" style={{ height: block.h }} />;
    case "form":
      return (
        <div className="border border-line bg-surface p-5">
          <Skeleton className="h-3 w-32" />
          <div className={cn("mt-5 grid gap-4", block.cols === 2 && "sm:grid-cols-2", block.cols === 3 && "sm:grid-cols-3")}>
            {Array.from({ length: block.fields }).map((_, i) => (
              <div key={i}>
                <Skeleton className="h-3 w-24" />
                <Skeleton className="mt-2 h-10 w-full rounded-none" />
              </div>
            ))}
          </div>
          <Skeleton className="mt-5 h-10 w-36 rounded-none" />
        </div>
      );
    case "grid":
      return (
        <div className={cn("grid gap-4", block.cols === 2 ? "md:grid-cols-2" : "md:grid-cols-2 lg:grid-cols-3")}>
          {Array.from({ length: block.n }).map((_, i) => (
            <Panel key={i} lines={block.lines} />
          ))}
        </div>
      );
    case "split":
      return (
        <div
          className={cn(
            "grid gap-6",
            block.wide === "even" ? "lg:grid-cols-2" : block.wide === "aside" ? "lg:grid-cols-[minmax(0,16rem)_minmax(0,1fr)]" : "lg:grid-cols-[minmax(0,1fr)_minmax(0,20rem)]",
          )}
        >
          {/* "aside" puts the narrow column first, as the class list and session list pages do. */}
          {[block.wide === "aside" ? block.aside : block.main, block.wide === "aside" ? block.main : block.aside].map((col, i) => (
            <div key={i} className="flex min-w-0 flex-col gap-6">
              {col.map((b, j) => <BlockView key={j} block={b} />)}
            </div>
          ))}
        </div>
      );
    case "briefs":
      return <BriefsInbox />;
    case "copilot":
      return null;
  }
}

/** The inbox's own shape: square priority tables, the first two open and the rest collapsed. */
function BriefsInbox() {
  const bar = (
    <div className="flex min-h-[3.25rem] items-center gap-2.5 border-b border-line bg-surface px-3">
      <Skeleton className="h-5 w-20" />
      <Skeleton className="h-3.5 w-16" />
    </div>
  );
  return (
    <>
      <div className="flex items-center justify-between gap-3">
        <Skeleton className="h-8 w-72" />
        <Skeleton className="hidden h-6 w-28 md:block" />
      </div>
      <div className="mt-4 flex flex-col gap-4">
        {[3, 2].map((rows, i) => (
          <div key={i} className="border border-line">
            {bar}
            {Array.from({ length: rows }).map((_, r) => (
              <div key={r} className="flex gap-3 border-b border-line/60 bg-surface px-3 py-3.5 last:border-0">
                <Skeleton className="hidden h-3.5 w-28 md:block" />
                <Skeleton className="h-3.5 flex-1" />
                <Skeleton className="hidden h-3.5 w-40 sm:block" />
                <Skeleton className="h-3.5 w-12" />
              </div>
            ))}
          </div>
        ))}
        {[0, 1].map((i) => (
          <div key={i} className="border border-line [&>div]:border-b-0">{bar}</div>
        ))}
      </div>
    </>
  );
}

/** The Copilot's empty state: a centred title, four prompts, and the composer at the foot. */
function CopilotOutline() {
  return (
    <div className="mx-auto flex min-h-[calc(100dvh-5rem)] max-w-2xl flex-col">
      <div className="flex flex-1 flex-col justify-center">
        <Skeleton className="h-9 w-40" />
        <Skeleton className="mt-4 h-4 w-full" />
        <Skeleton className="mt-2 h-4 w-2/3" />
        <div className="mt-6 grid border border-line bg-surface sm:grid-cols-2">
          {Array.from({ length: 4 }).map((_, i) => (
            <div key={i} className="border-line p-4 [&:nth-child(-n+2)]:border-b sm:odd:border-r">
              <Skeleton className="h-3.5 w-5/6" />
            </div>
          ))}
        </div>
      </div>
      <Skeleton className="h-12 w-full rounded-none" />
    </div>
  );
}

export function ShapeSkeleton({ shape }: { shape: Shape }) {
  const ledeLines = shape.lede ?? 2;
  const header = (
    <>
      {shape.tabs && (
        <div className="mb-5 flex gap-6 border-b border-line pb-2">
          <Skeleton className="h-4 w-12" />
          <Skeleton className="h-4 w-14" />
        </div>
      )}
      {shape.back && <Skeleton className="mb-4 h-4 w-24" />}
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div className="min-w-0 flex-1">
          {shape.compact ? (
            <div className={cn(shape.titleCard && "border border-line bg-surface p-5")}>
              <Skeleton className="h-6 w-72 max-w-full" />
              <Skeleton className="mt-2 h-4 w-full max-w-[34rem]" />
            </div>
          ) : (
            <>
              <Skeleton className="h-8 w-64 max-w-full sm:h-11" />
              {Array.from({ length: ledeLines }).map((_, i) => (
                <Skeleton key={i} className={cn("h-4 max-w-[34rem]", i === 0 ? "mt-4" : "mt-2", i === ledeLines - 1 ? "w-2/3" : "w-full")} />
              ))}
            </>
          )}
        </div>
        {!!shape.actions && (
          <div className="flex shrink-0 gap-2">
            {Array.from({ length: shape.actions }).map((_, i) => (
              <Skeleton key={i} className="h-9 w-32 rounded-none" />
            ))}
          </div>
        )}
      </div>
    </>
  );
  const copilot = shape.blocks.some((b) => b.k === "copilot");
  return (
    <div role="status" className="mx-auto max-w-[1400px]" aria-busy="true" aria-label="Loading">
      {copilot ? (
        <CopilotOutline />
      ) : (
        <>
          {header}
          <div className="mt-6 flex flex-col gap-5" aria-hidden="true">
            {shape.blocks.map((b, i) => <BlockView key={i} block={b} />)}
          </div>
        </>
      )}
    </div>
  );
}

/** The loading outline of the page at `pathname` (the current path when omitted). `back={false}`
 *  for a page that already draws its back link above the outline. */
export function RouteSkeleton({ pathname, back }: { pathname?: string; back?: boolean }) {
  const current = usePathname();
  const shape = shapeFor(pathname ?? current ?? "");
  return <ShapeSkeleton shape={back === false ? { ...shape, back: false } : shape} />;
}
