"use client";

import { Skeleton } from "@/components/skeleton";

// Template stat-pill strip (deliberately NOT KpiCard) — compact counts for
// list-page headers. Promoted from quarantine's queue-pills for the wave-3
// list pages; StatPills/QueuePills name both exported for call-site clarity.

export interface StatPillDef {
  key: string;
  label: string;
  value: number;
  /** Danger tints the value when it is non-zero (e.g. overdue count). */
  tone?: "danger";
}

/** The loading shape of a StatPills row, shared with the route outline so one replaces the other in place. */
export function StatPillsSkeleton({ n }: { n: number }) {
  return (
    <div className="grid grid-cols-2 gap-2 sm:flex sm:flex-wrap" aria-hidden="true">
      {Array.from({ length: n }).map((_, i) => (
        <div key={i} className="min-w-0 rounded-md border border-line bg-surface px-3 py-2 last:odd:col-span-2 sm:w-28">
          <Skeleton className="h-3 w-16" />
          <Skeleton className="mt-2 h-5 w-10" />
        </div>
      ))}
    </div>
  );
}

export function StatPills({ pills, loading = false }: { pills: StatPillDef[]; loading?: boolean }) {
  if (loading) return <StatPillsSkeleton n={pills.length} />;

  return (
    // An even grid on phones: wrapped flex left one pill alone on a second row. An odd last one fills its row.
    <div className="grid grid-cols-2 gap-2 sm:flex sm:flex-wrap">
      {pills.map((p) => (
        <div key={p.key} className="min-w-0 rounded-md border border-line bg-surface px-3 py-2 last:odd:col-span-2 sm:min-w-28">
          <p className="text-xs text-muted">{p.label}</p>
          <p className={`text-lg font-mono font-semibold ${p.tone === "danger" && p.value > 0 ? "text-danger" : "text-ink"}`}>
            {p.value}
          </p>
        </div>
      ))}
    </div>
  );
}

export { StatPills as QueuePills };
export type { StatPillDef as QueuePillDef };
