"use client";

import { useMemo, useState } from "react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import type { AssetSummary } from "@/lib/types";
import { label } from "@/lib/labels";
import { criticalityMeta } from "@/lib/utils";
import { DataTable, EmptyState, StatusBadge, Truncate, type TableColumn } from "@/components/ui";

import { Icon } from "@/components/icon";
type CriticalityFilter = "all" | "safety" | "critical" | "non-critical";

/** AssetSummary re-mapped so it satisfies DataTable's Record constraint. */
type AssetRow = Pick<AssetSummary, keyof AssetSummary>;

function matchesCriticality(value: string, filter: CriticalityFilter) {
  if (filter === "all") return true;
  if (filter === "safety") return value === "safety_critical" || value === "high";
  if (filter === "critical") return value === "critical" || value === "medium";
  return value === "non_critical" || value === "low";
}

const CRIT_RANK: Record<string, number> = { safety_critical: 0, high: 0, critical: 1, medium: 1, non_critical: 2, low: 2 };

const COLUMNS: TableColumn<AssetRow>[] = [
  // A real link: rows opened only on a mouse click, so no asset could be reached by keyboard, and
  // middle-click or "open in new tab" did nothing. A fixed width keeps DEMO-TT-6104 whole.
  {
    key: "asset_id", label: "Asset", sortable: true, className: "w-38",
    render: (r) => (
      <Link
        href={`/assets/${encodeURIComponent(r.asset_id)}`}
        title={r.asset_id}
        className="tabular block truncate leading-[22px] font-semibold text-link"
      >
        {r.asset_id}
      </Link>
    ),
  },
  // Name takes whatever width is left; every other column is a fixed rem width. Percentages plus a
  // fixed Asset column added up to more than the table, so headers clipped at 1024 px.
  // Every cell is one 22 px line, so text in three sizes still shares a baseline.
  { key: "name", label: "Name", sortable: true, render: (r) => <Truncate text={r.name} className="font-medium leading-[22px] text-ink" /> },
  { key: "equipment_class", label: "Equipment class", sortable: true, className: "w-44", render: (r) => <Truncate text={label(r.equipment_class)} className="text-caption leading-[22px] text-muted" /> },
  {
    key: "criticality", label: "Criticality", className: "w-36", sortValue: (r) => CRIT_RANK[r.criticality] ?? 9,
    render: (r) => {
      const meta = criticalityMeta(r.criticality);
      return <StatusBadge tone={meta.tone}>{meta.label}</StatusBadge>;
    },
  },
  // Issue counts from `GET /assets/`. Zero stays muted so the rows that need attention stand
  // out; a gap is a compliance finding, so it takes the danger tone rather than the accent.
  {
    key: "open_work_orders_count", label: "Open WOs", align: "right", sortable: true, className: "w-28",
    // Unknown (a failed lookup) sorts below every real count, including 0.
    sortValue: (r) => r.open_work_orders_count ?? -1,
    render: (r) => <span className={`tabular leading-[22px] ${r.open_work_orders_count ? "font-semibold text-ink" : "text-muted"}`}>{r.open_work_orders_count ?? "—"}</span>,
  },
  {
    key: "compliance_gap_count", label: "Compliance gaps", align: "right", sortable: true, className: "w-42",
    sortValue: (r) => r.compliance_gap_count ?? -1,
    render: (r) => <span className={`tabular leading-[22px] ${r.compliance_gap_count ? "font-semibold text-danger" : "text-muted"}`}>{r.compliance_gap_count ?? "—"}</span>,
  },
];

/** NFKC so a full-width ｐ－１１０１ matches P-1101. */
const fold = (v: string) => v.normalize("NFKC").toLowerCase();

export function AssetRegistry({ assets }: { assets: AssetSummary[] }) {
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  // Search and filters live in the URL, so Back from an asset returns to the same filtered list.
  const [query, setQueryState] = useState(params.get("q") ?? "");
  const equipmentClass = params.get("class") ?? "all";
  const criticality = (params.get("crit") ?? "all") as CriticalityFilter;

  function setParam(key: string, value: string, fallback = "all") {
    const next = new URLSearchParams(params.toString());
    if (!value || value === fallback) next.delete(key);
    else next.set(key, value);
    const qs = next.toString();
    router.replace(qs ? `${pathname}?${qs}` : pathname, { scroll: false });
  }
  const setQuery = (v: string) => {
    setQueryState(v);
    setParam("q", v, "");
  };

  const equipmentClasses = useMemo(
    () => [...new Set(assets.map((asset) => asset.equipment_class).filter(Boolean))].sort(),
    [assets],
  );
  const rows = useMemo<AssetRow[]>(() => {
    const needle = fold(query.trim());
    return assets.filter((asset) => {
      // The labels users see ("Pressure vessel", "Safety-critical"), not only the stored codes.
      const searchable = fold([
        asset.asset_id, asset.tag_number, asset.name, asset.equipment_class, label(asset.equipment_class),
        criticalityMeta(asset.criticality).label, asset.site_id,
      ].filter(Boolean).join(" "));
      return (!needle || searchable.includes(needle))
        && (equipmentClass === "all" || asset.equipment_class === equipmentClass)
        && matchesCriticality(asset.criticality, criticality);
    });
  }, [assets, criticality, equipmentClass, query]);

  const hasFilters = Boolean(query || equipmentClass !== "all" || criticality !== "all");
  function clearFilters() {
    setQueryState("");
    router.replace(pathname, { scroll: false });
  }

  return (
    <section data-testid="asset-registry" className="mt-4">
      {/* No remount key: it threw the sort away on every keystroke. DataTable clamps its page. */}
      <DataTable<AssetRow>
        columns={COLUMNS}
        rows={rows}
        keyFn={(r) => r.asset_id}
        pageSize={25}
        onRowClick={(r) => router.push(`/assets/${encodeURIComponent(r.asset_id)}`)}
        minWidth={920}
        toolbar={
          <div data-testid="asset-filter-toolbar" className="flex w-full flex-wrap items-center gap-2 py-1">
            {/* Its own row on a phone: beside the two selects it shrank to "Search as". */}
            <label className="relative block min-w-0 flex-1 basis-full sm:max-w-[280px] sm:basis-60">
              <span className="sr-only">Search assets</span>
              <Icon name="magnifying-glass" className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted" />
              <input
                type="search"
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                placeholder="Search asset, tag, class, or site…"
                className="h-9 w-full rounded-lg border border-line bg-surface pl-9 pr-3 text-body outline-none transition-colors placeholder:text-muted focus:border-accent"
              />
            </label>
            <label className="basis-full sm:basis-auto">
              <span className="sr-only">Equipment class</span>
              <select value={equipmentClass} onChange={(event) => setParam("class", event.target.value)} className="h-9 w-full rounded-lg border border-line bg-surface px-3 text-body text-ink outline-none focus:border-accent sm:w-auto">
                <option value="all">All equipment classes</option>
                {equipmentClasses.map((value) => <option key={value} value={value}>{label(value)}</option>)}
              </select>
            </label>
            <label className="basis-full sm:basis-auto">
              <span className="sr-only">Criticality</span>
              <select value={criticality} onChange={(event) => setParam("crit", event.target.value)} className="h-9 w-full rounded-lg border border-line bg-surface px-3 text-body text-ink outline-none focus:border-accent sm:w-auto">
                <option value="all">All criticality</option>
                <option value="safety">Safety-critical</option>
                <option value="critical">Critical</option>
                <option value="non-critical">Non-critical</option>
              </select>
            </label>
            {hasFilters && (
              <button type="button" onClick={clearFilters} className="h-9 rounded-lg px-3 text-caption font-medium text-muted transition-colors hover:bg-surface-2 hover:text-ink">
                Clear
              </button>
            )}
            <p aria-live="polite" className="tabular ml-auto whitespace-nowrap text-caption font-medium text-muted">{rows.length} of {assets.length} assets</p>
          </div>
        }
        emptyState={hasFilters
          ? <EmptyState message="No assets match these filters." action={{ label: "Clear filters", onClick: clearFilters }} />
          : <EmptyState message="No assets registered yet" />}
      />
    </section>
  );
}
