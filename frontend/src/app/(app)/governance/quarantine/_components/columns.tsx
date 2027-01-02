"use client";

import Link from "next/link";
import { StatusBadge, type TableColumn } from "@/components/ui";
import type { BriefRecheck, QuarantineItem, QuarantineStatus } from "@/lib/types";
import { relativeTime, slaCountdown, triggerLabel } from "@/lib/utils";

/** QuarantineItem re-mapped so it satisfies DataTable's Record constraint
 *  (interfaces have no implicit index signature; this Pick-mapped alias does). */
export type QuarantineRow = Pick<QuarantineItem, keyof QuarantineItem>;

export const STATUS_META: Record<QuarantineStatus, { tone: "caution" | "verified" | "danger" | "neutral"; label: string }> = {
  pending: { tone: "caution", label: "Pending" },
  promoted: { tone: "verified", label: "Promoted" },
  disputed: { tone: "danger", label: "Disputed" },
  archived: { tone: "neutral", label: "Archived" },
};

/** Rows the extraction pipeline files (`input_type` deviation_flag, but no person raised them). */
const PIPELINE_SUBMITTER = "extraction_pipeline";
export const isExtraction = (i: Pick<QuarantineItem, "submitted_by">) => i.submitted_by === PIPELINE_SUBMITTER;

/** A deviation a person raised: it is resolved with Resolve deviation, never promoted or disputed. */
export const isRaisedDeviation = (i: Pick<QuarantineItem, "submitted_by" | "input_type">) =>
  i.input_type === "deviation_flag" && !isExtraction(i);

/** A brief someone reported as incorrect: it is settled with Settle recheck, never promoted or disputed. */
export const briefRecheck = (i: Partial<Pick<QuarantineItem, "session_context">>): BriefRecheck | null =>
  i.session_context?.kind === "brief_recheck" ? (i.session_context as unknown as BriefRecheck) : null;

/** The type filter key: extraction rows are their own type, not deviations. */
export const typeKey = (i: Pick<QuarantineItem, "submitted_by" | "input_type">) =>
  isExtraction(i) ? "extraction" : i.input_type;

const EXTRACTION_KINDS: Array<[prefix: string, label: string]> = [
  ["Unresolved asset tag:", "Unresolved Tag"],
  ["Low-confidence entity:", "Low-Confidence Entity"],
  ["PID element:", "P&ID Element"],
  ["Limit to check:", "Limit to Check"],
];

/** What the row is, in plant terms: the extraction kind for pipeline rows, the input type otherwise. */
export function kindLabel(i: Pick<QuarantineItem, "submitted_by" | "input_type" | "content"> & Partial<Pick<QuarantineItem, "session_context">>): string {
  if (briefRecheck(i)) return "Brief Recheck";
  if (!isExtraction(i)) return triggerLabel(i.input_type);
  return EXTRACTION_KINDS.find(([prefix]) => i.content.startsWith(prefix))?.[1] ?? "Extraction";
}

export function submitterLabel(i: Pick<QuarantineItem, "submitted_by" | "submitted_by_name">): string {
  return isExtraction(i) ? "Document extraction" : i.submitted_by_name ?? i.submitted_by;
}

export function SlaChip({ item, nowMs }: { item: QuarantineRow; nowMs: number }) {
  if (!item.sla_due_at || item.review_status !== "pending") return <span className="text-muted">None</span>;
  if (item.is_overdue) return <span className="tabular whitespace-nowrap text-label font-semibold text-danger">SLA overdue</span>;
  const { label, tone } = slaCountdown(item.sla_due_at, nowMs);
  return <span className={`tabular whitespace-nowrap text-label font-semibold ${tone}`}>{label}</span>;
}

export function formatContent(raw: string): string {
  if (!raw) return "";
  if (raw.startsWith("[")) {
    try {
      // Elicitation and offboarding answers: a list of {question_index, question?, answer}.
      const parsed: unknown = JSON.parse(raw);
      if (Array.isArray(parsed)) {
        const answers = parsed.map((a) => (a && typeof a === "object" ? String((a as { answer?: unknown }).answer ?? "") : "")).filter(Boolean);
        if (answers.length) return answers.join(" ");
      }
    } catch {
      // Not JSON after all: show it as written.
    }
  }
  return raw;
}

export function buildColumns(nowMs: number, onOpen: (row: QuarantineRow) => void): TableColumn<QuarantineRow>[] {
  return [
    {
      key: "content",
      label: "Content",
      render: (r) => {
        const display = formatContent(r.content);
        return (
          // A real control, so the row opens from the keyboard; the row itself only takes a click.
          <button
            type="button"
            onClick={() => onOpen(r)}
            className="block w-full truncate text-left text-ink"
            title={display}
          >
            {display}
          </button>
        );
      },
    },
    {
      key: "asset_id",
      label: "Asset",
      className: "hidden w-33 @lg:table-cell",
      render: (r) =>
        r.asset_id ? (
          <Link
            href={`/assets/${encodeURIComponent(r.asset_id)}`}
            className="tabular whitespace-nowrap text-link"
          >
            {r.asset_id}
          </Link>
        ) : (
          <span className="text-muted">None</span>
        ),
    },
    {
      key: "input_type",
      label: "Type",
      className: "hidden w-38 @4xl:table-cell",
      sortValue: (r) => kindLabel(r),
      render: (r) => <span className="text-muted">{kindLabel(r)}</span>,
    },
    {
      key: "submitted_by",
      label: "Submitted by",
      className: "hidden w-37 @5xl:table-cell",
      render: (r) => <span className="block truncate text-muted" title={submitterLabel(r)}>{submitterLabel(r)}</span>,
    },
    {
      key: "age",
      label: "Age",
      className: "hidden w-21 @2xl:table-cell",
      sortValue: (r) => Date.parse(r.submitted_at),
      render: (r) => <span className="tabular whitespace-nowrap text-muted">{relativeTime(r.submitted_at)}</span>,
    },
    {
      key: "sla",
      label: "SLA",
      className: "hidden w-27 @2xl:table-cell",
      sortValue: (r) =>
        r.sla_due_at && r.review_status === "pending" ? Date.parse(r.sla_due_at) : Number.MAX_SAFE_INTEGER,
      render: (r) => <SlaChip item={r} nowMs={nowMs} />,
    },
    {
      key: "review_status",
      label: "Status",
      className: "w-27",
      sortable: true,
      render: (r) => {
        const meta = STATUS_META[r.review_status] ?? STATUS_META.pending;
        return (
          <StatusBadge tone={meta.tone} dot={r.review_status === "pending" && r.is_overdue} pulse>
            {meta.label}
          </StatusBadge>
        );
      },
    },
  ];
}
