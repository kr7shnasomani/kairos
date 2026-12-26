"use client";

// Timestamp drift — clock skew between source systems reporting the SAME compound event.
// The report never writes: with TIMESTAMP_DRIFT_ENFORCE on, conflicts are opened at ingest only.
import Link from "next/link";
import { useRouter } from "next/navigation";
import { Button, DataTable, EmptyState, KpiCard, PageHeader, StatusBadge, type TableColumn, BackLink } from "@/components/ui";
import { getTimestampDrift, type DriftItem } from "@/lib/api";
import { fmtRelTime } from "@/lib/format";
import { useFetch } from "@/lib/use-fetch";
import { plainError, triggerLabel } from "@/lib/utils";

type Row = DriftItem & Record<string, unknown>;

/** Source systems are stored as `scada` or `sap_pm`; the acronyms among their parts read in capitals. */
const ACRONYMS = new Set(["cmms", "dcs", "scada", "sap", "pm", "eam", "ptw", "pi", "api", "dms", "erp"]);
const sourceName = (s: string) =>
  s.split(/[_\s]+/).filter(Boolean).map((p) => (ACRONYMS.has(p.toLowerCase()) ? p.toUpperCase() : p[0].toUpperCase() + p.slice(1))).join(" ");

const COLUMNS: TableColumn<Row>[] = [
  {
    key: "asset_id", label: "Asset",
    render: (r) => r.asset_id
      ? <Link href={`/assets/${encodeURIComponent(r.asset_id)}`} className="tabular whitespace-nowrap font-semibold text-link">{r.asset_id}</Link>
      : <span className="text-muted">None</span>,
  },
  {
    key: "event_types", label: "Event",
    render: (r) => (
      <span className="text-caption text-ink" title={`Compound event ${r.compound_event_id}`}>
        {(r.event_types ?? []).map(triggerLabel).join(", ") || `Event ${r.compound_event_id.slice(0, 8)}`}
      </span>
    ),
  },
  { key: "sources", label: "Source systems", render: (r) => <span className="text-caption">{r.sources.map(sourceName).join(", ")}</span> },
  { key: "drift_minutes", label: "Drift", align: "right", sortable: true, render: (r) => <span className="tabular whitespace-nowrap font-semibold text-caution">{Math.round(r.drift_minutes)} min</span> },
  {
    key: "canonical_timestamp", label: "Canonical time",
    render: (r) => r.canonical_timestamp
      ? <span className="text-caption" title={r.canonical_timestamp}>{fmtRelTime(r.canonical_timestamp)} by {sourceName(r.canonical_source ?? "")}</span>
      : <span className="text-muted">None</span>,
  },
  {
    key: "action", label: "Action",
    render: (r) => r.action === "flagged_at_ingest"
      ? <StatusBadge tone="caution">Sent for review</StatusBadge>
      : <StatusBadge tone="neutral">Reported only</StatusBadge>,
  },
];

export default function TimestampDriftPage() {
  const router = useRouter();
  const state = useFetch(getTimestampDrift, [], "timestamp-drift");
  const report = state.status === "live" ? state.data : null;
  const loading = state.status === "loading";

  return (
    <div data-testid="timestamp-drift-workspace" className="mx-auto max-w-[1400px]">
      <BackLink href="/governance">Governance</BackLink>

      <PageHeader
        className="mt-4"
        title="Timestamp Drift"
        info="Clock disagreement between systems that recorded the same plant event. Use it to find a source system whose clock needs correcting before its times reorder the history."
      />

      {state.status === "error" ? (
        <section className="mt-6 rounded-xl border border-line bg-surface p-8 text-center">
          <p className="text-body font-medium text-ink">Couldn&apos;t load the drift report.</p>
          <p className="mt-1 text-caption text-muted">{plainError(state.error)}</p>
          <Button className="mt-4" onClick={state.retry}>Retry</Button>
        </section>
      ) : (
        <>
          <div className="mt-5 mesh grid-cols-2 lg:grid-cols-4">
            <KpiCard label="Compound events checked" value={report?.compound_events_checked} loading={loading} />
            <KpiCard label="Drift detected" value={report?.drift_detected_count} tone={report?.drift_detected_count ? "caution" : "neutral"} loading={loading} />
            <KpiCard label="Tolerance" value={report ? `${report.tolerance_minutes} min` : null} loading={loading} />
            <KpiCard label="Enforcement" value={report ? (report.enforcement === "enforced" ? "Enforced" : "Advisory") : null} sub={report?.enforcement === "enforced" ? "Conflicts opened at ingest" : "Reported only"} loading={loading} />
          </div>
          <div className="mt-6">
            <DataTable
              columns={COLUMNS}
              rows={(report?.items ?? []) as Row[]}
              keyFn={(r) => r.compound_event_id}
              loading={loading} loadingRow={57} loadingRows={6}
              pageSize={25}
              minWidth={860}
              rowOpens={(r) => Boolean(r.asset_id)}
              onRowClick={(r) => router.push(`/assets/${encodeURIComponent(r.asset_id ?? "")}`)}
              emptyState={
                <EmptyState
                  message={report?.compound_events_checked
                    ? `No drift beyond ${report.tolerance_minutes} minutes across ${report.compound_events_checked} compound events.`
                    : "Nothing to compare yet. Drift is measured when two systems report the same real event, such as a permit issued in the PTW system and confirmed in the DCS. No event on this deployment has been reported by more than one system."}
                  action={{ label: "Open events", href: "/events" }}
                />
              }
            />
          </div>
        </>
      )}
    </div>
  );
}
