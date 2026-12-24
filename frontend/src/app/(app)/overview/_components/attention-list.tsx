"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { Button, DataTable, StatusBadge, type TableColumn } from "@/components/ui";
import { fmtRelTime } from "@/lib/format";
import type { ComplianceDashboard, SlaReport } from "@/lib/types";
import { nowMs } from "@/lib/utils";
import { buildRows } from "../../governance/sla/_components/columns";

const CAP = 5;

type Row = {
  id: string;
  title: string;
  /** The asset and category, whichever the title does not already say. */
  detail: string;
  kind: "Conflict" | "Quarantine" | "Compliance";
  deadline: string | null;
  href: string;
};

/** Overdue conflicts and quarantine items as one queue, most overdue first, then critical gaps. The
 *  overdue rows are the SLA report's own (`buildRows`), so an item reads the same on both pages. */
function rank(sla: SlaReport | null, compliance: ComplianceDashboard | null): Row[] {
  const overdue = sla
    ? buildRows(sla, nowMs()).map((r): Row => ({
        id: r.id,
        title: r.subject ?? r.category,
        detail: [r.asset, r.subject ? r.category : null].filter(Boolean).join(", "),
        kind: r.kind === "conflict" ? "Conflict" : "Quarantine",
        deadline: r.deadline,
        href: r.href,
      }))
    : [];
  const critical = compliance?.total_gaps.critical ?? 0;
  const gaps: Row[] = critical > 0
    ? [{ id: "critical-gaps", title: `${critical} critical compliance gap${critical === 1 ? "" : "s"}`, detail: "", kind: "Compliance", deadline: null, href: "/compliance" }]
    : [];
  return [...overdue, ...gaps].slice(0, CAP);
}

const COLUMNS: TableColumn<Row>[] = [
  {
    key: "title",
    label: "Item",
    render: (r) => (
      <>
        <Link href={r.href} title={r.title} className="line-clamp-2 break-words text-caption font-semibold text-link sm:line-clamp-1">
          {r.title}
        </Link>
        {r.detail && <span className="mt-0.5 block text-label sm:truncate text-muted">{r.detail}</span>}
      </>
    ),
  },
  {
    key: "kind",
    label: "Kind",
    className: "w-28",
    render: (r) => <StatusBadge tone={r.kind === "Conflict" ? "danger" : "caution"}>{r.kind}</StatusBadge>,
  },
  {
    key: "deadline",
    label: "Overdue",
    align: "right",
    className: "w-24",
    render: (r) => r.deadline && (
      <time dateTime={r.deadline} className="whitespace-nowrap font-semibold tabular-nums text-danger">{fmtRelTime(r.deadline).replace(/ ago$/, "")}</time>
    ),
  },
];

/** What needs a decision first, in the same table the SLA report uses. */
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
  const router = useRouter();
  const rows = rank(sla, compliance);
  const slaTotal = (sla?.overdue_conflicts_total ?? 0) + (sla?.overdue_quarantine_total ?? 0);
  return (
    <section data-testid="overview-needs-attention" className="min-w-0 border border-line bg-surface">
      <div className="flex min-h-11 items-center justify-between gap-2 border-b border-line px-3">
        <h2 className="text-xs font-bold uppercase tracking-[0.1em] text-muted">Needs attention</h2>
        {!loading && slaTotal > rows.filter((r) => r.deadline).length && (
          // The count is the SLA report's, which is what the link opens; gaps live on /compliance.
          <Link href="/governance/sla" className="inline-flex min-h-6 items-center text-label font-medium text-link hover:underline">
            View all {slaTotal}
          </Link>
        )}
      </div>
      {failed.length > 0 && (
        <div className="flex flex-wrap items-center gap-3 px-3 py-3">
          <p className="text-body text-ink">Couldn&apos;t load {failed.join(" or ")}.</p>
          {onRetry && <Button onClick={onRetry}>Retry</Button>}
        </div>
      )}
      {(loading || rows.length > 0) ? (
        <div className="[&>div]:border-0">
          <DataTable columns={COLUMNS} rows={rows} keyFn={(r) => r.id} loading={loading} loadingRow={53} loadingRows={5} pageSize={CAP} minWidth={300} onRowClick={(r) => router.push(r.href)} />
        </div>
      ) : (
        failed.length === 0 && <p className="px-3 py-4 text-body text-verified">Nothing needs attention.</p>
      )}
    </section>
  );
}
