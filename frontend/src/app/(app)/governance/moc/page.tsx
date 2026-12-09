"use client";

import Link from "next/link";
import { useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import type { MocItem } from "@/lib/types";
import { getMocList } from "@/lib/api";
import { useFetch } from "@/lib/use-fetch";
import { capitalize, relativeTime } from "@/lib/utils";
import { Button, DataTable, EmptyState, FilterTabs, PageHeader, StatusBadge, type TableColumn } from "@/components/ui";
import { StatPills } from "@/components/stat-pills";
import { MOC_STATUS } from "../_components/moc-status";

import { Icon } from "@/components/icon";
/** MocItem re-mapped so it satisfies DataTable's Record constraint. */
type MocRow = Pick<MocItem, keyof MocItem>;

// Backend MoC lifecycle: draft → pending_approval → approved | rejected. Both open states still
// wait on an engineer, so the Pending view groups them together.
const PENDING_STATUSES = new Set(["draft", "pending_approval"]);

const COLUMNS: TableColumn<MocRow>[] = [
  {
    key: "moc_id", label: "Change", sortable: true, className: "w-[15%]",
    render: (r) => (
      <Link href={`/governance/moc/${encodeURIComponent(r.moc_id)}`} onClick={(e) => e.stopPropagation()} className="tabular whitespace-nowrap font-semibold text-accent hover:underline">
        {r.moc_id}
      </Link>
    ),
  },
  {
    key: "parameter", label: "Discrepancy", className: "w-[35%]",
    render: (r) => {
      const a = r.source_a?.value;
      const b = r.source_b?.value;
      return (
        <span className="block min-w-0">
          <span className="block truncate font-medium text-ink" title={r.description ?? undefined}>
            {r.parameter ? capitalize(r.parameter.replace(/_/g, " ")) : (r.description ?? "No description recorded")}
          </span>
          {a != null && b != null && <span className="tabular block truncate text-label text-muted">{String(a)} vs {String(b)}</span>}
        </span>
      );
    },
  },
  {
    key: "asset_id", label: "Asset", className: "w-[13%]",
    render: (r) => r.asset_id
      ? <Link href={`/assets/${encodeURIComponent(r.asset_id)}`} onClick={(e) => e.stopPropagation()} className="tabular whitespace-nowrap text-caption font-medium text-accent hover:underline">{r.asset_id}</Link>
      : <span className="text-muted">None</span>,
  },
  {
    key: "blast_radius_count", label: "Blast radius", className: "w-[11%]", sortValue: (r) => r.blast_radius_count ?? 0,
    render: (r) => <span className={`tabular ${(r.blast_radius_count ?? 0) > 0 ? "font-semibold text-danger" : "text-muted"}`}>{r.blast_radius_count ?? 0}</span>,
  },
  {
    key: "status", label: "Status", sortable: true, className: "w-[15%]",
    render: (r) => <StatusBadge tone={MOC_STATUS[r.status]?.tone ?? "neutral"}>{MOC_STATUS[r.status]?.label ?? capitalize(r.status)}</StatusBadge>,
  },
  {
    key: "created_at", label: "Age", className: "w-[11%]", sortValue: (r) => Date.parse(r.created_at),
    render: (r) => <span className="tabular whitespace-nowrap text-caption text-muted" title={r.created_at}>{relativeTime(r.created_at)}</span>,
  },
];

export default function MocListPage() {
  const router = useRouter();
  const [statusFilter, setStatusFilter] = useState("pending");

  const state = useFetch(() => getMocList(), []);
  const loading = state.status === "loading";
  const hasData = state.status === "live";
  const fetched = hasData ? state.data.items ?? [] : [];
  // An empty live list is a valid state ("No changes under review"). This used to swap in
  // buildFixture() — fabricated MOC-2024-001 rows with invented document IDs — whenever the
  // real list came back empty, i.e. on a *successful* request.
  const items = fetched;

  const counts = useMemo(() => ({
    pending: items.filter((m) => PENDING_STATUSES.has(m.status)).length,
    approved: items.filter((m) => m.status === "approved").length,
    rejected: items.filter((m) => m.status === "rejected").length,
  }), [items]);

  const rows = useMemo<MocRow[]>(
    () =>
      statusFilter === "all"
        ? items
        : statusFilter === "pending"
          ? items.filter((m) => PENDING_STATUSES.has(m.status))
          : items.filter((m) => m.status === statusFilter),
    [items, statusFilter],
  );

  return (
    <div data-testid="moc-workspace" className="mx-auto max-w-[1400px]">
      <Link href="/governance" className="inline-flex items-center gap-1.5 text-body text-muted hover:text-ink">
        <Icon name="caret-left" size={15} />
        Governance
      </Link>

      <PageHeader
        className="mt-4"
        title="Management of Change"
        lede="Changes to engineering values wait here for an engineer's sign-off before the plant's knowledge moves to the new value. Each one shows what it touches downstream, so nothing that relied on the old value is missed."
      />

      <section data-testid="moc-summary" className="mt-5">
        {(loading || hasData) && <StatPills
          loading={loading}
          pills={[
            { key: "pending", label: "Pending", value: counts.pending },
            { key: "approved", label: "Approved", value: counts.approved },
            { key: "rejected", label: "Rejected", value: counts.rejected, tone: "danger" },
          ]}
        />}
      </section>

      <section data-testid="moc-filters" className="mt-4 flex flex-wrap items-center gap-3">
        <FilterTabs
          tabs={[
            { key: "all", label: "All", count: hasData ? items.length : undefined },
            { key: "pending", label: "Pending", count: hasData ? counts.pending : undefined },
            { key: "approved", label: "Approved", count: hasData ? counts.approved : undefined },
            { key: "rejected", label: "Rejected", count: hasData ? counts.rejected : undefined },
          ]}
          label="Status"
          active={statusFilter}
          onChange={setStatusFilter}
        />
      </section>

      <section data-testid="moc-register" className="mt-4">
        {state.status === "error" ? (
          <div className="flex flex-col items-center gap-3 rounded-xl border border-line bg-surface px-4 py-10 text-center">
            <p className="text-body text-muted">Could not load the change register.</p>
            <Button variant="primary" onClick={state.retry}>Retry</Button>
          </div>
        ) : (
          <DataTable<MocRow>
            key={statusFilter}
            columns={COLUMNS}
            rows={rows}
            keyFn={(r) => r.moc_id}
            pageSize={25}
            loading={loading}
            onRowClick={(r) => router.push(`/governance/moc/${encodeURIComponent(r.moc_id)}`)}
            minWidth={860}
            emptyState={<EmptyState message="No changes under review." />}
          />
        )}
      </section>
    </div>
  );
}
