import { cn } from "@/lib/utils";

/** Low-fatigue loading placeholder. Pulses on the hairline tone, which shows on both the page and a
 *  card: surface-2 all but vanished on the off-white page. */
export function Skeleton({ className, style }: { className?: string; style?: React.CSSProperties }) {
  return <div className={cn("animate-pulse rounded-md bg-line", className)} style={style} aria-hidden="true" />;
}

/** Matches MetricCard geometry exactly (min-h, padding, bars) — zero layout
 *  shift when the real value replaces it. */
export function MetricCardSkeleton() {
  return (
    <div className="flex min-h-[96px] w-full flex-col gap-2 border border-line bg-surface px-5 py-4" aria-hidden="true">
      <Skeleton className="h-3 w-24" />
      <Skeleton className="mt-2 h-10 w-20" />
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

/** Table placeholder: header bar + row bars, sized to the real column count. */
export function TableSkeleton({ rows = 8, cols = 5 }: { rows?: number; cols?: number }) {
  return (
    <div className="overflow-hidden rounded-xl border border-line" aria-hidden="true">
      <div className="flex gap-3 border-b border-line bg-surface-2 px-3 py-2.5">
        {Array.from({ length: cols }).map((_, i) => (
          <Skeleton key={i} className="h-3 flex-1" />
        ))}
      </div>
      {Array.from({ length: rows }).map((_, r) => (
        <div key={r} className="flex gap-3 border-b border-line/60 bg-surface px-3 py-3 last:border-0">
          {Array.from({ length: cols }).map((_, c) => (
            <Skeleton key={c} className="h-3.5 flex-1" />
          ))}
        </div>
      ))}
    </div>
  );
}

/** Stacked card rows for list pages. */
export function ListSkeleton({ rows = 6 }: { rows?: number }) {
  return (
    <div className="space-y-3" aria-hidden="true">
      {Array.from({ length: rows }).map((_, i) => (
        <Skeleton key={i} className="h-16 w-full rounded-xl" />
      ))}
    </div>
  );
}

/** Detail-page placeholder: title block + meta row + two content panels. */
export function DetailSkeleton() {
  return (
    <div role="status" aria-busy="true" aria-label="Loading">
      <Skeleton className="h-3 w-24" />
      <Skeleton className="mt-3 h-8 w-64" />
      <div className="mt-3 flex gap-2">
        <Skeleton className="h-5 w-20" />
        <Skeleton className="h-5 w-24" />
      </div>
      <Skeleton className="mt-6 h-40 w-full rounded-xl" />
      <Skeleton className="mt-4 h-64 w-full rounded-xl" />
    </div>
  );
}

/** A card outline with text bars inside, the shape every page section takes. A blank pulsing card
 *  read as an empty box on the white surface, so a loading section always shows its bars. */
export function CardSkeleton({ className, lines = 3, label }: { className?: string; lines?: number; label?: string }) {
  return (
    <div
      className={cn("border border-line bg-surface p-5", className)}
      {...(label ? { role: "status", "aria-label": label } : { "aria-hidden": true })}
    >
      <Skeleton className="h-3 w-32" />
      {Array.from({ length: lines }).map((_, i) => (
        <Skeleton key={i} className={cn("mt-4 h-3", i % 3 === 0 ? "w-full" : i % 3 === 1 ? "w-5/6" : "w-2/3")} />
      ))}
    </div>
  );
}

/** Page-level skeleton in the page's own frame: the same 1400 px left-aligned container, a title
 *  and a two-line description at their real sizes, a stat strip, then cards. It was a narrow
 *  centred column with a placeholder for the eyebrow pages no longer have. */
export function PageSkeleton() {
  return (
    <div role="status" className="mx-auto max-w-[1400px]" aria-busy="true" aria-label="Loading">
      <PageTitleSkeleton />
      <Skeleton className="mt-2 h-4 w-2/3 max-w-[46ch]" />
      <CardSkeleton className="mt-6" lines={1} />
      <div className="mt-6 grid gap-6 lg:grid-cols-2">
        <CardSkeleton lines={5} />
        <CardSkeleton lines={5} />
      </div>
      <CardSkeleton className="mt-6" lines={4} />
    </div>
  );
}

/** PageHeader's title and two-line lede at their real sizes (text-display, text-hero from sm). */
function PageTitleSkeleton() {
  return (
    <>
      <Skeleton className="h-7 w-64 sm:h-10" />
      <Skeleton className="mt-4 h-4 w-full max-w-[34rem]" />
    </>
  );
}

/** A list page that is a table (Documents, Assets): header, a filter row, then the table. */
export function TablePageSkeleton({ cols = 5 }: { cols?: number }) {
  return (
    <div role="status" className="mx-auto max-w-[1400px]" aria-busy="true" aria-label="Loading">
      <PageTitleSkeleton />
      <Skeleton className="mt-2 h-4 w-2/3 max-w-[46ch]" />
      <Skeleton className="mt-6 h-11 w-full max-w-md" />
      <div className="mt-5">
        <TableSkeleton cols={cols} />
      </div>
    </div>
  );
}
