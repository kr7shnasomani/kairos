"use client";

import type { TooltipContentProps } from "recharts";

// Custom recharts tooltip content — Paper-token surface, so it theme-switches
// with the palette. recharts v3: pass as `content={<ChartTooltip />}` (props
// are injected by cloning) or `content={ChartTooltip}`.

/** Themed tooltip panel: label row + one colour-coded row per series. */
export function ChartTooltip({
  active,
  payload,
  label,
  itemSorter,
  valueFormat,
}: Partial<TooltipContentProps<number | string, string>> & {
  /** Formats numeric row values (e.g. fmtNum, fmtPct). */
  valueFormat?: (v: number) => string;
}) {
  if (!active || !payload || payload.length === 0) return null;
  // Recharts sorts only for its own box. A stack passes its order, so the rows read top down like the bar.
  const rank = typeof itemSorter === "function" ? itemSorter : () => 0;
  const rows = [...payload].sort((a, b) => Number(rank(a)) - Number(rank(b)));
  return (
    <div className="rounded-lg border border-line bg-surface px-3 py-2 shadow-lg">
      {label !== undefined && label !== "" && <p className="text-label font-semibold text-muted">{String(label)}</p>}
      <div className="mt-1 space-y-0.5">
        {rows.map((entry, i) => (
          <p key={`${String(entry.dataKey ?? entry.name)}-${i}`} className="flex items-center gap-1.5 text-caption text-ink">
            <span className="size-2.5 shrink-0" style={{ background: entry.color ?? entry.payload?.fill }} aria-hidden="true" />
            <span className="min-w-0 truncate text-muted">{String(entry.name ?? "")}</span>
            <span className="tabular ml-auto pl-3 font-semibold">
              {typeof entry.value === "number" && valueFormat ? valueFormat(entry.value) : String(entry.value ?? "—")}
            </span>
          </p>
        ))}
      </div>
    </div>
  );
}
