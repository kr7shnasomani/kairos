import Link from "next/link";
import { ListSkeleton } from "@/components/skeleton";
import { Button } from "@/components/ui";
import { fmtRelTime } from "@/lib/format";
import { label } from "@/lib/labels";
import { staggerDelay } from "@/lib/motion";
import type { ComplianceDashboard, SlaReport } from "@/lib/types";

const CAP = 8;

interface Row {
  key: string;
  tone: "danger" | "caution";
  title: string;
  asset: string | null;
  since: string | null;
  href: string;
}

/** Overdue conflicts and quarantine items as one queue, most overdue first, then critical gaps.
 *  Capped at CAP rows; "View all" opens the SLA report when it holds more than the list shows. */
function rank(sla: SlaReport | null, compliance: ComplianceDashboard | null): { rows: Row[]; slaTotal: number } {
  const conflicts = (sla?.overdue_conflicts ?? []).map((c): Row => ({
    key: `conflict-${c.conflict_id}`,
    tone: "danger",
    // The parameter in dispute says what the conflict is about; the track only says who reviews it.
    title: `Overdue conflict, ${label(c.parameter || c.track)}`,
    asset: c.asset_id,
    since: c.sla_deadline,
    href: `/governance/conflicts/${encodeURIComponent(c.conflict_id)}`,
  }));
  const quarantine = (sla?.overdue_quarantine_items ?? []).map((q): Row => ({
    key: `quarantine-${q.item_id}`,
    tone: "danger",
    // The input type, not `content`: an `elicitation_response` row stores a JSON array string,
    // which would render as raw `[{"answer": …}]`.
    title: `Overdue quarantine, ${label(q.input_type)}`,
    asset: q.asset_id,
    since: q.sla_due_at,
    href: "/governance/quarantine",
  }));
  // One queue by deadline: listing every conflict first hid a quarantine item overdue for weeks.
  const overdue = [...conflicts, ...quarantine].sort((a, b) => (a.since ?? "").localeCompare(b.since ?? ""));
  const critical = compliance?.total_gaps.critical ?? 0;
  const gaps: Row[] = critical > 0
    ? [{ key: "critical-gaps", tone: "caution", title: `${critical} critical compliance gap${critical === 1 ? "" : "s"}`, asset: null, since: null, href: "/compliance" }]
    : [];
  const slaTotal = (sla?.overdue_conflicts_total ?? 0) + (sla?.overdue_quarantine_total ?? 0);
  return { rows: [...overdue, ...gaps].slice(0, CAP), slaTotal };
}

/** Ranked triage queue: severity dot, title, asset chip, age, deep link. */
export function AttentionList({
  sla,
  compliance,
  loading = false,
  failed = [],
  onRetry,
}: {
  sla: SlaReport | null;
  compliance: ComplianceDashboard | null;
  loading?: boolean;
  /** The sources that did not load, so the list may be incomplete. Named, because the overdue items
   *  could load while the gaps did not, and "Couldn't load overdue items" sat above a full list. */
  failed?: string[];
  onRetry?: () => void;
}) {
  const { rows, slaTotal } = rank(sla, compliance);
  const shownSla = rows.filter((r) => r.since).length;
  return (
    <section data-testid="overview-needs-attention" className="min-w-0 rounded-xl border border-line bg-surface p-5">
      <div className="flex items-center justify-between gap-2">
        <h2 className="text-xs font-bold uppercase tracking-[0.1em] text-muted">Needs attention</h2>
        {!loading && slaTotal > shownSla && (
          // The count is the SLA report's, which is what the link opens; gaps live on /compliance.
          <Link href="/governance/sla" className="-my-3 inline-flex min-h-11 items-center text-label font-medium text-accent hover:underline">
            View all {slaTotal}
          </Link>
        )}
      </div>
      {loading ? (
        <div className="mt-3"><ListSkeleton rows={4} /></div>
      ) : (
        <>
          {failed.length > 0 && (
            <div className="mt-3 flex flex-wrap items-center gap-3">
              <p className="text-body text-ink">Couldn&apos;t load {failed.join(" or ")}.</p>
              {onRetry && <Button onClick={onRetry}>Retry</Button>}
            </div>
          )}
          {rows.length === 0 ? (
            failed.length === 0 && (
              <p className="mt-3 flex items-center gap-2 text-body text-verified">
                <span className="size-1.5 rounded-full bg-current" aria-hidden="true" />
                Nothing needs attention.
              </p>
            )
          ) : (
            <ul className="mt-2 divide-y divide-line/60">
              {rows.map((r, i) => (
                <li key={r.key} className="animate-[rise-in_250ms_ease-out]" style={staggerDelay(i)}>
                  <Link
                    href={r.href}
                    className="group -mx-2 flex items-start gap-3 rounded-md px-2 py-3 text-body text-ink transition-colors hover:bg-canvas sm:items-center"
                  >
                    <span className={`mt-[0.45em] size-2 shrink-0 rounded-full sm:mt-0 ${r.tone === "danger" ? "bg-danger" : "bg-caution"}`} aria-hidden="true" />
                    {/* A phone stacks the title over its chip and age, as the signals feed does; the
                        one-line row truncated every title to a few words. */}
                    <span className="flex min-w-0 flex-1 flex-col gap-1 sm:flex-row sm:items-center sm:gap-3">
                      <span className="min-w-0 break-words sm:flex-1 sm:truncate" title={r.title}>{r.title}</span>
                      {(r.asset || r.since) && (
                        <span className="flex min-w-0 items-center gap-2 sm:shrink-0">
                          {r.asset && <span className="truncate rounded-md border border-line bg-surface-2 px-1.5 py-0.5 text-label text-muted">{r.asset}</span>}
                          {/* "76d ago" read as the item's age; it is how long the deadline has been missed. */}
                          {r.since && <time dateTime={r.since} className="shrink-0 text-label tabular-nums text-muted">overdue {fmtRelTime(r.since).replace(/ ago$/, "")}</time>}
                        </span>
                      )}
                    </span>
                    <span className="shrink-0 text-label text-muted transition-colors group-hover:text-accent" aria-hidden="true">›</span>
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </>
      )}
    </section>
  );
}
