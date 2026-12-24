import { cn } from "@/lib/utils";

/** Low-fatigue loading placeholder. Pulses on the hairline tone, which shows on both the page and a
 *  card: surface-2 all but vanished on the off-white page. */
export function Skeleton({ className, style }: { className?: string; style?: React.CSSProperties }) {
  // A span, so it can also stand inside a heading or a paragraph.
  return <span className={cn("block animate-pulse rounded-md bg-line", className)} style={style} aria-hidden="true" />;
}

/** Matches KpiCard geometry exactly (min-h, padding, bars) — zero layout
 *  shift when the real value replaces it. */
export function KpiCardSkeleton() {
  return (
    <div className="flex min-h-[96px] w-full flex-col gap-2 border border-line bg-surface px-5 py-4" aria-hidden="true">
      <Skeleton className="h-3 w-24" />
      {/* Value at the foot with the sub line under it, as KpiCard lays them out. */}
      <Skeleton className="mt-auto h-10.75 w-20" />
      <Skeleton className="h-3 w-28" />
    </div>
  );
}

/** The one in-progress indicator for something that has no row shape to stand in for (a graph
 *  canvas, a recording, a model call): a turning ring, never words or bouncing dots. */
export function Spinner({ label, className }: { label?: string; className?: string }) {
  return (
    <span
      className={cn("inline-block size-6 shrink-0 animate-spin rounded-full border-2 border-line border-t-accent", className)}
      {...(label ? { role: "status", "aria-label": label } : { "aria-hidden": true })}
    />
  );
}

/** A white panel with the spinner in its middle, for a canvas still loading. */
export function SpinnerPanel({ label, className, style }: { label: string; className?: string; style?: React.CSSProperties }) {
  return (
    <div className={cn("flex items-center justify-center border border-line bg-surface", className)} style={style}>
      <Spinner label={label} className="size-8" />
    </div>
  );
}

/** Fixed-height plot placeholder — pair with ChartCard's body height. */
export function ChartSkeleton({ height = 280 }: { height?: number }) {
  return <Skeleton className="w-full" style={{ height }} />;
}

/** Table placeholder: header bar + row bars, sized to the real column count. `rowHeight` and `toolbar`
 *  (its height in spacing units) stand in for a table with taller rows or a filter row above it. */
export function TableSkeleton({ rows = 8, cols = 5, rowHeight = 38, toolbar }: { rows?: number; cols?: number; rowHeight?: number; toolbar?: number }) {
  return (
    <div className="overflow-hidden border border-line bg-surface" aria-hidden="true">
      {toolbar && (
        <div className="flex items-center border-b border-line px-3" style={{ height: `calc(${toolbar} * var(--spacing))` }}>
          <Skeleton className="h-3 w-40" />
        </div>
      )}
      <div className="flex gap-3 border-b border-line bg-surface-2 px-3 py-3">
        {Array.from({ length: cols }).map((_, i) => (
          <Skeleton key={i} className="h-3 flex-1" />
        ))}
      </div>
      {Array.from({ length: rows }).map((_, r) => (
        <div key={r} className="flex gap-3 border-b border-line/60 px-3 pt-3 last:border-0" style={{ height: `calc(${rowHeight} * var(--u))` }}>
          {Array.from({ length: cols }).map((_, c) => (
            <Skeleton key={c} className="h-3.5 flex-1" />
          ))}
        </div>
      ))}
    </div>
  );
}

/** Two-line rows with a rule between them, for a feed. */
export function ListSkeleton({ rows = 6 }: { rows?: number }) {
  return (
    <div className="divide-y divide-line/60" aria-hidden="true">
      {Array.from({ length: rows }).map((_, i) => (
        <div key={i} className="space-y-2.5 px-3 py-3">
          <Skeleton className="h-3 w-1/2" />
          <Skeleton className="h-3 w-24" />
        </div>
      ))}
    </div>
  );
}

/** Bars for lines of text. */
export function TextLines({ lines }: { lines: number }) {
  return Array.from({ length: lines }).map((_, i) => (
    <Skeleton key={i} className={cn("mt-4 h-3", i % 3 === 0 ? "w-full" : i % 3 === 1 ? "w-5/6" : "w-2/3")} />
  ));
}

/** A card outline with text bars inside, the shape every page section takes. A blank pulsing card
 *  read as an empty box on the white surface, so a loading section always shows its bars. */
export function CardSkeleton({ className, style, lines = 3, label }: { className?: string; style?: React.CSSProperties; lines?: number; label?: string }) {
  return (
    <div
      className={cn("border border-line bg-surface p-5", className)}
      style={style}
      {...(label ? { role: "status", "aria-label": label } : { "aria-hidden": true })}
    >
      <Skeleton className="h-3 w-32" />
      <TextLines lines={lines} />
    </div>
  );
}
