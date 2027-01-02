import Link from "next/link";
import type { Conflict } from "@/lib/types";
import { label } from "@/lib/labels";
import { capitalize, relativeTime, slaCountdown } from "@/lib/utils";
import { Button, StatusBadge, type TableColumn } from "@/components/ui";
import { LinkArrow } from "@/components/icon";

/** Conflict re-mapped so it satisfies DataTable's Record constraint. */
export type ConflictRow = Pick<Conflict, keyof Conflict>;

/** Minor is neutral: green read as "fine", and an unresolved contradiction is not. */
export const SEV_TONE: Record<string, "danger" | "caution" | "neutral"> = {
  critical: "danger",
  major: "caution",
};

const sourceName = (s: ConflictRow["source_a"] | undefined): string | null => {
  if (!s) return null;
  if (typeof s.file_name === "string") return s.file_name;
  if (typeof s.source === "string") return s.source;
  return s.document_id ?? null;
};

/** "Accept higher authority" keeps the side with the lower authority level (L1 outranks L4). */
function winningSide(c: Pick<ConflictRow, "authority_a" | "authority_b">): "a" | "b" {
  return (c.authority_b ?? 5) < (c.authority_a ?? 5) ? "b" : "a";
}

/** What a resolve keeps, in words: the value when the conflict recorded one, else the source's name. */
export function winningLabel(c: ConflictRow): string {
  const s = winningSide(c) === "a" ? c.source_a : c.source_b;
  if (s?.value != null) return String(s.value);
  return sourceName(s) ?? `Source ${winningSide(c).toUpperCase()}`;
}

/** A conflict between two limits carries both values (`services/conflicts.py`), and so do the seeded ones. Older
 *  rows hold only the two documents: they were filed for sharing a kind of link, before values were compared.
 *  Reading `source.value` on those produced the literal "— vs —".
 *
 *  So: show the disagreement when the data actually holds one, and otherwise name the two
 *  sources — real provenance rather than an em dash. "vs" is reserved for a genuine
 *  contradiction; co-documentation gets a neutral separator, because calling it "vs" asserts a
 *  disagreement nobody detected. */
function contradiction(c: ConflictRow): { text: string; conflicting: boolean } | null {
  const a = c.source_a;
  const b = c.source_b;
  const aVal = a?.value;
  const bVal = b?.value;
  if (aVal != null && bVal != null) {
    return { text: `${String(aVal)} vs ${String(bVal)}`, conflicting: true };
  }

  const label = (s: typeof a): string | null => {
    if (!s) return null;
    const name = sourceName(s);
    if (!name) return null;
    const auth = s.authority_level;
    return typeof auth === "number" ? `${name} (L${auth})` : String(name);
  };
  const parts = [label(a), label(b)].filter((x): x is string => !!x);
  if (parts.length === 0) return null;
  return { text: parts.join(", "), conflicting: false };
}

function SlaChip({ c, nowMs }: { c: ConflictRow; nowMs: number }) {
  if (c.status === "resolved" || !c.sla_due_at) return <span className="text-muted">None</span>;
  if (c.is_overdue) return <span className="tabular whitespace-nowrap text-label font-semibold text-danger">SLA overdue</span>;
  const { label, tone } = slaCountdown(c.sla_due_at, nowMs);
  return <span className={`tabular whitespace-nowrap text-label font-semibold ${tone}`}>{label}</span>;
}

export function buildColumns(
  nowMs: number,
  busy: string | null,
  onResolve: (c: ConflictRow) => void,
  mocFor: (conflictId: string) => string | undefined,
): TableColumn<ConflictRow>[] {
  return [
    {
      key: "conflict_id", label: "Conflict", sortable: true, className: "w-27",
      // The full id is a UUID; eight characters tell rows apart and the title carries the rest.
      render: (r) => (
        <Link href={`/governance/conflicts/${encodeURIComponent(r.conflict_id)}`} title={r.conflict_id} className="tabular whitespace-nowrap font-semibold text-link">
          {r.conflict_id.slice(0, 8)}
        </Link>
      ),
    },
    { key: "track", label: "Track", sortable: true, className: "hidden w-31 @5xl:table-cell", render: (r) => <StatusBadge tone={r.track === "engineering" ? "danger" : "info"}>{capitalize(r.track)}</StatusBadge> },
    { key: "severity", label: "Severity", sortable: true, className: "hidden w-27 @4xl:table-cell", render: (r) => <StatusBadge tone={SEV_TONE[r.severity] ?? "neutral"}>{capitalize(r.severity)}</StatusBadge> },
    {
      key: "parameter", label: "Parameter & sources",
      render: (r) => {
        const detail = contradiction(r);
        return (
          <span className="block min-w-0">
            <span className="block truncate font-medium text-ink">{label(r.parameter)}</span>
            {detail ? (
              <span
                className="tabular block truncate text-label text-muted"
                title={detail.text}
              >
                {detail.text}
              </span>
            ) : (
              <span className="block truncate text-label text-muted">Sources not recorded</span>
            )}
          </span>
        );
      },
    },
    {
      key: "asset_id", label: "Asset", className: "hidden w-31 @xl:table-cell",
      render: (r) => r.asset_id
        ? <Link href={`/assets/${encodeURIComponent(r.asset_id)}`} className="tabular whitespace-nowrap text-caption font-medium text-link">{r.asset_id}</Link>
        : <span className="text-muted">None</span>,
    },
    {
      key: "created_at", label: "Age", className: "hidden w-21 @6xl:table-cell", sortValue: (r) => Date.parse(r.created_at),
      render: (r) => <span className="tabular whitespace-nowrap text-caption text-muted" title={r.created_at}>{relativeTime(r.created_at)}</span>,
    },
    {
      key: "sla", label: "SLA", className: "hidden w-27 @2xl:table-cell",
      sortValue: (r) => (r.status !== "resolved" && r.is_overdue ? 0 : r.sla_due_at ? Date.parse(r.sla_due_at) : Number.MAX_SAFE_INTEGER),
      render: (r) => <SlaChip c={r} nowMs={nowMs} />,
    },
    {
      key: "resolution", label: "Resolution", className: "hidden w-30 @lg:table-cell",
      render: (r) => {
        if (r.status === "resolved") return <span className="whitespace-nowrap text-caption font-semibold text-verified">Resolved</span>;
        if (r.track === "engineering") {
          const moc = mocFor(r.conflict_id);
          return (
            <Link href={moc ? `/governance/moc/${encodeURIComponent(moc)}` : "/governance/moc"} className="whitespace-nowrap text-caption font-semibold text-link">
              MoC required<LinkArrow />
            </Link>
          );
        }
        return (
          <Button variant="primary" onClick={() => onResolve(r)} disabled={busy === r.conflict_id} className="whitespace-nowrap px-3 text-caption h-8">
            {busy === r.conflict_id ? "Resolving…" : "Resolve"}
          </Button>
        );
      },
    },
  ];
}
