// Compliance hub — where are compliance gaps concentrated, and how severe?
// KPI strip → framework ranking + severity mix → paginated gap register → workflow links.
"use client";

import Link from "next/link";
import { Suspense, useMemo } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { BarList } from "@/components/charts/bar-list";
import { Donut } from "@/components/charts/donut";
import { ChartSkeleton, Skeleton } from "@/components/skeleton";
import { Button, DataTable, EmptyState, FilterTabs, KpiCard, PageHeader, StatusBadge, type TableColumn } from "@/components/ui";
import { Card } from "@/components/ui-card";
import { getComplianceDashboard, getComplianceGaps, type Fetched } from "@/lib/api";
import { plainError } from "@/lib/utils";
import { fmtRelTime } from "@/lib/format";
import { frameworkLabel, label } from "@/lib/labels";
import type { ComplianceDashboard, ComplianceGap, GapSeverity } from "@/lib/types";
import { useFetch } from "@/lib/use-fetch";
import { LinkArrow } from "@/components/icon";

// Pick-mapped so the interface satisfies DataTable's Record constraint.
type GapRow = Pick<ComplianceGap, keyof ComplianceGap>;

const SEV_TONE: Record<GapSeverity, "danger" | "caution" | "info"> = { critical: "danger", major: "caution", minor: "info" };
const SEV_RANK: Record<GapSeverity, number> = { critical: 0, major: 1, minor: 2 };
const SEVERITIES: GapSeverity[] = ["critical", "major", "minor"];

// What the user needs first comes first: on a phone the table scrolls sideways and only the first
// three columns are in view, which used to be Framework, Clause and Asset.
const COLUMNS: TableColumn<GapRow>[] = [
  { key: "severity", label: "Severity", className: "w-27.5", sortValue: (g) => SEV_RANK[g.severity], render: (g) => <StatusBadge tone={SEV_TONE[g.severity]}>{label(g.severity)}</StatusBadge> },
  {
    key: "status",
    label: "Finding",
    className: "w-38",
    sortValue: (g) => (g.status === "gap" ? 0 : 1),
    // "No evidence at all" and "evidence exists but nobody verified it" are different remediations.
    render: (g) =>
      g.status === "unverified_evidence" ? (
        <StatusBadge tone="caution">Unverified evidence</StatusBadge>
      ) : (
        <StatusBadge tone="danger">No evidence</StatusBadge>
      ),
  },
  {
    key: "asset",
    label: "Asset",
    className: "w-32.5",
    sortValue: (g) => g.tag_number ?? g.asset_id,
    render: (g) => (
      <Link href={`/assets/${encodeURIComponent(g.asset_id)}`} className="tabular -my-3 inline-block py-3 font-semibold text-link sm:my-0 sm:py-0">
        {g.tag_number ?? g.asset_id}
      </Link>
    ),
  },
  {
    key: "framework",
    label: "Clause",
    className: "w-34",
    sortValue: (g) => `${g.framework} ${g.clause_id}`,
    render: (g) => (
      <span className="tabular block text-ink">
        <span className="font-semibold">{frameworkLabel(g.framework)}</span> <span className="text-muted">§{g.clause_id}</span>
      </span>
    ),
  },
  {
    key: "requires_document_type",
    label: "Requires",
    className: "w-36",
    render: (g) =>
      g.requires_document_type?.length ? (
        <span className="block text-caption text-muted">{g.requires_document_type.map(label).join(", ")}</span>
      ) : (
        <span className="text-muted">Any document</span>
      ),
  },
  {
    key: "requirement_text",
    label: "Requirement",
    // The widest column, two lines, the rest on hover. It used to be one of nine equal columns, cut
    // to "Pressure vessels…".
    render: (g) => <span title={g.requirement_text ?? undefined} className="line-clamp-2 text-caption text-ink">{g.requirement_text ?? "Not recorded"}</span>,
  },
];

interface ComplianceData {
  gaps: ComplianceGap[];
  dashboard: ComplianceDashboard | null;
  excluded: number;
}

/** Live-only: gaps are required (a failure shows a retry, never a fixture). The dashboard only
 *  feeds the KPIs and charts, so its failure hides the charts instead of the whole page. */
async function fetchCompliance(): Promise<Fetched<ComplianceData>> {
  const [gr, dashboard] = await Promise.all([
    getComplianceGaps(),
    getComplianceDashboard().then((r) => r.data, () => null),
  ]);
  return {
    data: { gaps: gr.data.items ?? [], dashboard, excluded: gr.data.excluded_test_assets ?? dashboard?.excluded_test_assets ?? 0 },
    source: "live",
  };
}

export default function CompliancePage() {
  return (
    <Suspense>
      <ComplianceHub />
    </Suspense>
  );
}

function ComplianceHub() {
  const state = useFetch(fetchCompliance, [], "compliance");
  const loading = state.status === "loading";
  const data = state.status === "live" ? state.data : null;

  // Filters live in the URL, so a deep link, a reload and Back keep them.
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const severity = params.get("severity") ?? "all";
  const framework = params.get("framework") ?? "all";
  function setParam(key: string, value: string) {
    const next = new URLSearchParams(params.toString());
    if (value === "all") next.delete(key);
    else next.set(key, value);
    const qs = next.toString();
    router.replace(qs ? `${pathname}?${qs}` : pathname, { scroll: false });
  }

  const gaps = useMemo(() => data?.gaps ?? [], [data]);

  // KPIs count true gaps (no evidence of the required type), from the dashboard when it loaded.
  const gapTotals = useMemo<Record<GapSeverity, number>>(() => {
    if (data?.dashboard?.total_gaps) return data.dashboard.total_gaps;
    const acc = { critical: 0, major: 0, minor: 0 };
    for (const g of gaps) if (g.status === "gap") acc[g.severity] += 1;
    return acc;
  }, [data, gaps]);
  const unverified = useMemo<Record<GapSeverity, number>>(() => {
    const acc = { critical: 0, major: 0, minor: 0 };
    for (const g of gaps) if (g.status === "unverified_evidence") acc[g.severity] += 1;
    return acc;
  }, [gaps]);

  const frameworks = useMemo(() => [...new Set(gaps.map((g) => g.framework))].sort(), [gaps]);

  // The tabs count the same rows the table shows: every finding, gap or unverified.
  const inFramework = useMemo(() => (framework === "all" ? gaps : gaps.filter((g) => g.framework === framework)), [gaps, framework]);
  const tabCounts = useMemo(() => {
    const acc = { critical: 0, major: 0, minor: 0 };
    for (const g of inFramework) acc[g.severity] += 1;
    return acc;
  }, [inFramework]);
  const rows = useMemo<GapRow[]>(() => (severity === "all" ? inFramework : inFramework.filter((g) => g.severity === severity)), [inFramework, severity]);

  const byFramework = useMemo(
    () =>
      Object.entries(data?.dashboard?.by_framework ?? {})
        .map(([fw, sev]) => ({ label: frameworkLabel(fw), value: Object.values(sev ?? {}).reduce((a, b) => a + (b ?? 0), 0) }))
        .sort((a, b) => b.value - a.value),
    [data],
  );

  const slices = useMemo(
    () =>
      [
        { label: "Critical", value: gapTotals.critical, tone: "danger" as const },
        { label: "Major", value: gapTotals.major, tone: "caution" as const },
        { label: "Minor", value: gapTotals.minor, tone: "info" as const },
      ].filter((d) => d.value > 0),
    [gapTotals],
  );

  const lastScan = data?.dashboard?.last_updated;
  const kpiSub = (sev: GapSeverity, base: string) => (unverified[sev] > 0 ? `${base}, plus ${unverified[sev]} unverified` : base);

  return (
    <div data-testid="compliance-workspace" className="mx-auto max-w-[1400px]">
      <PageHeader
        title="Compliance"
        info="Every asset is checked against the regulatory clauses that apply to it, and a gap is raised wherever no verified document of the required type is linked. Use it to see where evidence is missing before an audit does."
        actions={<>
          {lastScan && lastScan !== "realtime" && <span className="text-caption text-muted">Last scan {fmtRelTime(lastScan)}</span>}
        </>}
      />

      {state.status === "error" ? (
        <section data-testid="compliance-error" className="mt-6 flex flex-col items-center gap-3 rounded-xl border border-line bg-surface p-8 text-center">
          <p className="text-body font-medium text-ink">Couldn&apos;t load compliance posture.</p>
          <p className="text-caption text-muted">{plainError(state.error)}</p>
          <Button variant="primary" onClick={state.retry}>Retry</Button>
        </section>
      ) : (
        <>
          {/* KPI strip: no evidence at all, by severity; unverified evidence is counted alongside. */}
          <div data-testid="compliance-kpis" className="mt-6 mesh grid-cols-1 sm:grid-cols-3">
            <KpiCard label="Critical gaps" value={gapTotals.critical} sub={kpiSub("critical", "No evidence on file")} tone={gapTotals.critical > 0 ? "danger" : "verified"} loading={loading} />
            <KpiCard label="Major gaps" value={gapTotals.major} sub={kpiSub("major", "No evidence on file")} tone={gapTotals.major > 0 ? "caution" : "verified"} loading={loading} />
            <KpiCard label="Minor gaps" value={gapTotals.minor} sub={kpiSub("minor", "No evidence on file")} tone={gapTotals.minor > 0 ? "info" : "verified"} loading={loading} />
          </div>

          {/* Charts: hidden when the dashboard did not load; the register below still works. */}
          {(loading || data?.dashboard) && (
            <div data-testid="compliance-charts" className="mt-4 grid gap-4 lg:grid-cols-2">
              <Card className="p-4">
                <h2 className="text-body font-semibold text-ink">Gaps by framework</h2>
                <p className="mt-0.5 text-caption text-muted">Open gaps per regulation, ranked.</p>
                <div className="mt-3">
                  {loading ? <ChartSkeleton height={220} /> : byFramework.length > 0 ? <BarList data={byFramework} height={220} /> : <EmptyState message="No gaps found" />}
                </div>
              </Card>
              <Card className="p-4">
                <h2 className="text-body font-semibold text-ink">Severity mix</h2>
                {/* Clicking a segment filters the register below; clicking the active one clears. */}
                <p className="mt-0.5 text-caption text-muted">Share of open gaps by severity. Select a segment to filter.</p>
                <div className="mt-3">
                  {loading ? <ChartSkeleton height={220} /> : slices.length > 0 ? <Donut data={slices} centerLabel="total gaps" height={220} activeLabel={severity === "all" ? null : severity} onSliceClick={(d) => setParam("severity", severity === d.label.toLowerCase() ? "all" : d.label.toLowerCase())} /> : <EmptyState message="No gaps found" />}
                </div>
              </Card>
            </div>
          )}

          {/* Gap register: every finding, sortable, paginated past 25 rows. */}
          <div className="mt-4">
            <DataTable<GapRow>
              key={`${severity}-${framework}`}
              columns={COLUMNS}
              rows={rows}
              keyFn={(g) => `${g.framework}-${g.clause_id}-${g.asset_id}`}
              pageSize={25}
              minWidth={800}
              onRowClick={(g) => router.push(`/assets/${encodeURIComponent(g.asset_id)}`)}
              loading={loading} loadingRow={61}
              emptyState={
                gaps.length > 0 ? (
                  <EmptyState message="No findings match these filters." action={{ label: "Clear filters", onClick: () => router.replace(pathname, { scroll: false }) }} />
                ) : (
                  <EmptyState message="No compliance gaps found." />
                )
              }
              toolbar={
                <div className="flex w-full flex-wrap items-center gap-2">
                  {loading && <Skeleton className="h-8 w-72 max-w-full" />}
                  {frameworks.length > 1 && (
                    <FilterTabs
                      tabs={[{ key: "all", label: "All frameworks" }, ...frameworks.map((f) => ({ key: f, label: frameworkLabel(f) }))]}
                      active={framework}
                      onChange={(k) => setParam("framework", k)}
                      label="Framework"
                    />
                  )}
                  <FilterTabs
                    tabs={[
                      { key: "all", label: "All severity", count: loading ? null : inFramework.length },
                      ...SEVERITIES.map((s) => ({ key: s, label: s[0].toUpperCase() + s.slice(1), count: loading ? null : tabCounts[s] })),
                    ]}
                    active={severity}
                    onChange={(k) => setParam("severity", k)}
                    label="Severity"
                  />
                  {(data?.excluded ?? 0) > 0 && (
                    <span className="tabular ml-auto text-caption font-medium text-muted">{data?.excluded} test assets excluded</span>
                  )}
                </div>
              }
            />
          </div>

          {/* Link-card footer: the two compliance workflows */}
          <div className="mt-4 grid gap-4 sm:grid-cols-2">
            <Link href="/compliance/audit-pack" className="block rounded-xl focus-visible:outline-2 focus-visible:outline-accent">
              <Card interactive className="h-full p-5">
                <p className="text-body font-semibold text-ink">Assemble audit pack<LinkArrow /></p>
                <p className="mt-1 text-caption text-muted">Bundle evidence by clause for an auditor handover.</p>
              </Card>
            </Link>
            <Link href="/compliance/nonconformance" className="block rounded-xl focus-visible:outline-2 focus-visible:outline-accent">
              <Card interactive className="h-full p-5">
                <p className="text-body font-semibold text-ink">Non-conformance register<LinkArrow /></p>
                <p className="mt-1 text-caption text-muted">Track raised findings through closure.</p>
              </Card>
            </Link>
          </div>
        </>
      )}
    </div>
  );
}
