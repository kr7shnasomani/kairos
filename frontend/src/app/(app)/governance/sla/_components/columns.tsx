"use client";

import Link from "next/link";
import { StatusBadge, type TableColumn } from "@/components/ui";
import { fmtNum, fmtRelTime } from "@/lib/format";
import type { SlaReport } from "@/lib/types";
import { triggerLabel } from "@/lib/utils";
import { formatContent, kindLabel } from "../../quarantine/_components/columns";

/** Merged overdue item. Type alias (not interface) so it satisfies
 *  DataTable's `Record<string, unknown>` constraint. */
export type SlaRow = {
  id: string;
  /** What the item is about: the conflicting parameter, or the quarantined text. */
  subject: string | null;
  kind: "conflict" | "quarantine";
  category: string;
  asset: string | null;
  deadline: string;
  days_overdue: number;
  escalated_at: string | null;
  status: string;
  href: string;
};

const DAY_MS = 86_400_000;

/** Merge both overdue queues and compute days overdue against the supplied
 *  clock (callers pass `nowMs()` — never read the clock at module scope).
 *  Pre-sorted worst-first, so the table's unsorted view = days_overdue desc. */
export function buildRows(report: SlaReport, now: number): SlaRow[] {
  const days = (iso: string) => {
    const t = Date.parse(iso);
    return Number.isFinite(t) ? Math.max(0, (now - t) / DAY_MS) : 0;
  };
  const rows: SlaRow[] = [
    ...(report.overdue_conflicts ?? []).map((c) => ({
      id: c.conflict_id,
      subject: c.parameter ? triggerLabel(c.parameter) : null,
      kind: "conflict" as const,
      category: triggerLabel(c.track),
      asset: c.asset_id,
      deadline: c.sla_deadline,
      days_overdue: days(c.sla_deadline),
      escalated_at: c.escalated_at,
      status: c.status,
      href: `/governance/conflicts/${encodeURIComponent(c.conflict_id)}`,
    })),
    ...(report.overdue_quarantine_items ?? []).map((q) => ({
      id: q.item_id,
      subject: q.content ? formatContent(q.content).slice(0, 120) : null,
      kind: "quarantine" as const,
      category: kindLabel({ submitted_by: q.submitted_by ?? "", input_type: q.input_type, content: q.content ?? "" }),
      asset: q.asset_id,
      deadline: q.sla_due_at,
      days_overdue: days(q.sla_due_at),
      escalated_at: q.escalated_at,
      status: "pending review",
      href: "/governance/quarantine",
    })),
  ];
  return rows.sort((a, b) => b.days_overdue - a.days_overdue);
}

// Overdue sits second so it stays on screen at phone width; the deadline is in its tooltip, not a column.
export const COLUMNS: TableColumn<SlaRow>[] = [
  {
    key: "id",
    label: "Item",
    className: "w-[32%]",
    render: (r) => (
      <Link
        href={r.href}
        onClick={(e) => e.stopPropagation()}
        title={r.id}
        className="block truncate text-caption font-semibold text-link hover:underline"
      >
        {r.subject ?? r.id.slice(0, 8)}
      </Link>
    ),
  },
  {
    key: "days_overdue",
    label: "Overdue",
    className: "w-[10%]",
    sortValue: (r) => r.days_overdue,
    render: (r) => (
      <span title={`Due ${fmtRelTime(r.deadline)}`} className={`tabular whitespace-nowrap font-semibold ${r.days_overdue >= 1 ? "text-danger" : "text-caution"}`}>
        {fmtNum(r.days_overdue, 1)}d
      </span>
    ),
  },
  {
    key: "kind",
    label: "Kind",
    className: "w-[13%]",
    sortable: true,
    render: (r) => (
      <StatusBadge tone={r.kind === "conflict" ? "danger" : "caution"}>
        {r.kind === "conflict" ? "Conflict" : "Quarantine"}
      </StatusBadge>
    ),
  },
  { key: "category", label: "Category", sortable: true, className: "w-[16%]" },
  {
    key: "asset",
    label: "Asset",
    className: "w-[16%]",
    sortable: true,
    render: (r) => (r.asset ? <span className="tabular whitespace-nowrap">{r.asset}</span> : <span className="text-muted">None</span>),
  },
  {
    key: "escalated_at",
    label: "Escalated",
    className: "w-[13%]",
    render: (r) =>
      r.escalated_at ? (
        <span className="whitespace-nowrap text-caption text-ink" title={r.escalated_at}>{fmtRelTime(r.escalated_at)}</span>
      ) : (
        <span className="text-caption text-muted">Not yet</span>
      ),
  },
];
