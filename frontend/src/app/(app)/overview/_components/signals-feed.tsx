import Link from "next/link";
import { ListSkeleton } from "@/components/skeleton";
import { Button, Sparkline, StatusBadge } from "@/components/ui";
import { label } from "@/lib/labels";
import { fmtRelTime } from "@/lib/format";
import { staggerDelay } from "@/lib/motion";
import type { EventPriority, OperationalEvent } from "@/lib/types";
import { triggerLabel } from "@/lib/utils";

const SHOWN = 30;
const PHONE_SHOWN = 8;

const PRIORITY_TONE: Record<EventPriority, "danger" | "caution" | "info" | "neutral"> = {
  critical: "danger",
  high: "caution",
  normal: "info",
  low: "neutral",
};

/** Live event feed — priority badge, event label, asset, relative time.
 *  Header carries the events-per-day sparkline (the page's only real series). */
export function SignalsFeed({
  events,
  spark,
  loading = false,
  onRetry,
}: {
  events: OperationalEvent[];
  /** Events-per-day buckets; hidden when absent or <2 points. */
  spark?: number[];
  loading?: boolean;
  /** Set when the feed did not load: shows the failure with a Retry instead of "No recent events". */
  onRetry?: () => void;
}) {
  const rows = events.slice(0, SHOWN);
  return (
    <section data-testid="overview-recent-signals" className="flex h-full min-w-0 flex-col rounded-xl border border-line bg-surface p-5">
      <div className="flex shrink-0 items-center justify-between gap-2">
        <h2 className="whitespace-nowrap text-xs font-bold uppercase tracking-[0.1em] text-muted">Recent signals</h2>
        <span className="flex items-center gap-3">
          {spark && <Sparkline data={spark} className="hidden text-accent opacity-70 xl:block" />}
          <Link href="/events" className="-my-3 inline-flex min-h-11 items-center text-label font-medium text-accent hover:underline">View all</Link>
        </span>
      </div>
      {/* overflow-x-hidden is load-bearing: `overflow-y-auto` sets only the vertical axis, but CSS
          forces the other axis to `auto` whenever one is non-visible. The rows overflow by ~4px,
          which was enough to draw a horizontal scrollbar under this list. */}
      {/* pr-3 clears the scrollbar: an overlay scrollbar (macOS) draws over content, and at pr-1 it
          covered the right-aligned times. */}
      <div className="mt-2 min-h-0 flex-1 overflow-y-auto overflow-x-hidden pr-3">
        {loading ? (
          <div className="mt-1"><ListSkeleton rows={5} /></div>
        ) : onRetry ? (
          <div className="mt-1 flex flex-wrap items-center gap-3">
            <p className="text-body text-ink">Couldn&apos;t load recent events.</p>
            <Button onClick={onRetry}>Retry</Button>
          </div>
        ) : rows.length === 0 ? (
          <p className="mt-1 text-caption text-muted">No recent events.</p>
        ) : (
          <ul className="divide-y divide-line/60">
            {rows.map((e, i) => (
              // Below lg the cards stack and this list cannot scroll inside the page, so it shows the
              // latest PHONE_SHOWN and "View all" carries the rest.
              <li key={e.event_id} className={`animate-[rise-in_250ms_ease-out] ${i >= PHONE_SHOWN ? "max-lg:hidden" : ""}`} style={staggerDelay(i)}>
                <Link
                  href={`/events/${encodeURIComponent(e.event_id)}`}
                  className="group -mx-2 flex min-w-0 flex-col gap-1 px-2 py-2 transition-colors hover:bg-canvas focus-visible:outline-offset-[-2px]"
                >
                  <span className="min-w-0 whitespace-normal break-words text-caption text-ink" title={triggerLabel(e.event_type)}>
                    {triggerLabel(e.event_type)}
                  </span>
                  <span className="flex min-w-0 items-center gap-2">
                    <StatusBadge tone={PRIORITY_TONE[e.priority] ?? "neutral"}>{label(e.priority)}</StatusBadge>
                    {e.asset_id && <span className="tabular truncate text-label text-muted">{e.asset_id}</span>}
                    <time className="tabular ml-auto shrink-0 text-label text-muted">{fmtRelTime(e.occurred_at)}</time>
                  </span>
                </Link>
              </li>
            ))}
          </ul>
        )}
      </div>
    </section>
  );
}
