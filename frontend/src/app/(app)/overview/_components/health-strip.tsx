import { Skeleton } from "@/components/skeleton";
import { Button, StatusBadge } from "@/components/ui";
import type { HealthDetailed, ServiceHealth } from "@/lib/types";
import { capitalize } from "@/lib/utils";

const STATUS_RANK: Record<ServiceHealth["status"], number> = { down: 0, degraded: 1, healthy: 2 };
const OVERALL_TONE = { healthy: "verified", degraded: "caution", down: "danger" } as const;
// The last cell spans what its row leaves, so a short row never shows a hole in the mesh lines.
const SM_FILL = ["", "sm:col-span-2"] as const;
const XL_FILL = ["xl:col-span-1", "xl:col-span-3", "xl:col-span-2"] as const;

/** Per-service health chips from GET /health/detailed — degraded/down first. */
export function HealthStrip({ health, loading = false, onRetry }: { health: HealthDetailed | null; loading?: boolean; onRetry?: () => void }) {
  const services = [...(health?.services ?? [])].sort((a, b) => STATUS_RANK[a.status] - STATUS_RANK[b.status]);
  return (
    <section data-testid="overview-health" className="mt-4 border border-line bg-surface">
      <div className="flex min-h-11 items-center justify-between border-b border-line px-3">
        <h2 className="text-xs font-bold uppercase tracking-[0.1em] text-muted">System health</h2>
        {health?.overall && (
          <StatusBadge dot tone={OVERALL_TONE[health.overall]}>
            {capitalize(health.overall)}
          </StatusBadge>
        )}
      </div>
      {loading ? (
        <div className="flex flex-wrap gap-2 p-3">
          {Array.from({ length: 5 }).map((_, i) => <Skeleton key={i} className="h-9 w-32 rounded-md" />)}
        </div>
      ) : services.length === 0 ? (
        <div className="flex flex-wrap items-center gap-3 p-3">
          <p className="text-caption text-muted">Live service status is unavailable.</p>
          {onRetry && <Button onClick={onRetry}>Retry</Button>}
        </div>
      ) : (
        // Cell mesh, as the landing lays out its system grid: one service per cell.
        <div className="mesh stagger grid-cols-1 border-0! sm:grid-cols-2 xl:grid-cols-3">
          {services.map((s, i) => (
            <div
              key={s.name}
              title={[s.details, s.latency_ms != null ? `${Math.round(s.latency_ms)} ms` : null].filter(Boolean).join(", ") || undefined}
              className={`flex min-w-0 items-center gap-2 bg-surface px-3 py-2.5 text-caption ${i === services.length - 1 ? `${SM_FILL[services.length % 2]} ${XL_FILL[services.length % 3]}` : ""}`}
            >
              <span
                className={`size-1.5 shrink-0 rounded-full ${s.status === "healthy" ? "bg-verified" : s.status === "degraded" ? "bg-caution" : "bg-danger"}`}
                aria-hidden="true"
              />
              <span className="min-w-0 flex-1 truncate text-ink" title={s.name}>{s.name}</span>
              <span className={s.status === "healthy" ? "sr-only" : s.status === "degraded" ? "shrink-0 capitalize text-caution" : "shrink-0 capitalize text-danger"}>{s.status}</span>
            </div>
          ))}
        </div>
      )}
    </section>
  );
}
