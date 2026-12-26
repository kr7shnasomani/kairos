"use client";

import { Suspense, useState } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import type { AuditLogEntry } from "@/lib/types";
import { exportAuditLog, getAuditLog, getAuditSummary } from "@/lib/api";
import { useFetch } from "@/lib/use-fetch";
import { label } from "@/lib/labels";
import { plainError } from "@/lib/utils";
import { Button, DataTable, FilterTabs, PageHeader, Pager, StatusBadge, Timestamp, type TableColumn } from "@/components/ui";
import { RouteSkeleton } from "@/components/route-skeleton";
import { Icon } from "@/components/icon";

/** AuditLogEntry re-mapped so it satisfies DataTable's Record constraint. */
type AuditRow = Pick<AuditLogEntry, keyof AuditLogEntry>;

const PAGE_SIZE = 25;

// Every action the backend writes (grep `"action":` in backend/). Grey is for the routine record;
// colour is for what an auditor scans for: a refusal or escalation, a flag, a sign-off.
const ACTION_TONE: Record<string, "danger" | "caution" | "verified" | "info" | "neutral"> = {
  sla_escalated: "danger",
  quarantine_disputed: "danger",
  asset_alias_rejected: "danger",
  moc_rejected: "danger",
  // Cross-source clock skew (services/timestamp_alignment.py), a real inconsistency.
  timestamp_drift_detected: "caution",
  attribution_flag: "caution",
  deviation_flag_raised: "caution",
  equipment_tag_out: "caution",
  flagged_for_review: "caution",
  plant_state_changed: "caution",
  quarantine_info_requested: "caution",
  document_supersede_requested: "caution",
  brief_acknowledged: "verified",
  brief_countersigned: "verified",
  quarantine_promoted: "verified",
  moc_approved: "verified",
  conflict_resolved: "verified",
  deviation_flag_resolved: "verified",
  asset_alias_confirmed: "verified",
  topology_elements_verified: "verified",
  asset_created: "verified",
  asset_bulk_imported: "verified",
  // Ingest lag: a historical document legitimately arrives long after it was written, so this is
  // an observation, not a warning. Kept distinct from drift above on purpose.
  ingest_lag_recorded: "info",
  document_ingested: "info",
  document_superseded: "info",
  document_restored: "info",
  rca_pack_generated: "info",
  synthesis: "info",
  synthesis_feedback: "info",
  model_gate_result: "info",
  moc_draft_generated: "info",
  moc_webhook_received: "info",
  offboarding_programme_created: "info",
  pii_redacted_export: "info",
  audit_log_exported: "info",
};

function lagText(minutes: number): string {
  if (minutes >= 1440) return `${Math.round(minutes / 1440)} days`;
  if (minutes >= 60) return `${Math.round(minutes / 60)} hours`;
  return `${Math.round(minutes)} minutes`;
}

// A compact, human-readable one-liner per audit action: the key facts of each record instead of
// a bare metadata toggle.
function summarizeMeta(action: string, meta: Record<string, unknown> | null): string | null {
  if (!meta) return null;
  const m = meta;
  const parts: string[] = [];
  const push = (v: unknown) => { if (v !== null && v !== undefined && v !== "") parts.push(String(v)); };

  switch (action) {
    case "model_gate_result":
      push(m.model_name);
      if (typeof m.f1 === "number") push(`F1 ${m.f1.toFixed(2)}`);
      if (m.passed !== undefined) push(m.passed ? "passed" : "failed");
      break;
    case "synthesis":
      // Whole query: the cell truncates with an ellipsis and the title holds the full text.
      if (m.query) push(`"${String(m.query)}"`);
      push(m.refused ? "refused, safety gate" : "answered");
      if (m.query_category) push(label(String(m.query_category)).toLowerCase());
      break;
    case "rca_pack_generated":
      push(m.asset_id);
      push(m.failure_code);
      push(m.refused ? "refused" : "generated");
      if (Array.isArray(m.hypotheses)) push(`${m.hypotheses.length} hypotheses`);
      break;
    case "sla_escalated":
      push(m.asset_id);
      if (m.input_type) push(label(String(m.input_type)));
      if (m.escalated_to) push(`escalated to ${label(String(m.escalated_to)).toLowerCase()}`);
      break;
    case "document_ingested":
      push(m.file_name);
      if (m.document_type) push(label(String(m.document_type)));
      if (m.authority_level) push(`L${m.authority_level}`);
      break;
    case "asset_created":
      push(m.tag_number);
      push(m.eam_source);
      break;
    case "offboarding_programme_created":
      push(m.personnel_email);
      if (m.total_sessions) push(`${m.total_sessions} sessions`);
      break;
    case "ingest_lag_recorded":
      // Written days after its source time; `valid_from` keeps the source time (the stored note says so).
      if (typeof m.lag_minutes === "number") push(`ingested ${lagText(m.lag_minutes)} after its source time`);
      break;
    case "deviation_flag_raised":
      push(m.asset_id);
      push(m.affected_topology_path);
      break;
  }

  // Generic fallback: the first few scalar fields, keys in words.
  if (parts.length === 0) {
    for (const [k, v] of Object.entries(m)) {
      if (v === null || typeof v === "object") continue;
      parts.push(`${label(k)} ${v}`);
      if (parts.length >= 3) break;
    }
  }
  return parts.length ? parts.join(", ") : null;
}

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

// Some entities key on a raw UUID (quarantine items, queries, offboarding sessions), which reads
// as noise next to the DOC-/asset-/model ids that are already legible. Derive a human label from
// the metadata so the column is consistent. The full id stays in the title and the filter.
function entityLabel(r: AuditRow): { primary: string; secondary: string } {
  const id = r.entity_id == null ? "" : String(r.entity_id);
  const type = label(r.entity_type);
  const isOpaque = id === "" || UUID_RE.test(id);
  if (!isOpaque) return { primary: id, secondary: type };
  const m = (r.metadata ?? {}) as Record<string, unknown>;
  // Short identifiers only, not free text like a query (that is already in the Details column).
  const friendly =
    (typeof m.asset_id === "string" && m.asset_id) ||
    (typeof m.personnel_email === "string" && m.personnel_email) ||
    (typeof m.tag_number === "string" && m.tag_number) ||
    "";
  return friendly
    ? { primary: String(friendly), secondary: type }
    : { primary: type, secondary: id ? `#${id.slice(0, 8)}` : "" };
}

// A signed-in user reads by name; a service (`extraction_pipeline`, `system`) by its name in words.
// A user id with no profile, or a script path, stays as written.
function actorName(r: AuditRow): string {
  if (r.performed_by_name) return r.performed_by_name;
  const id = String(r.performed_by ?? "");
  return /^[a-z]+(_[a-z]+)*$/.test(id) ? label(id) : id || "Unknown";
}

// Server order (newest first) across the whole log, so no column offers a sort that would only
// reorder the 25 rows on screen.
const COLUMNS: TableColumn<AuditRow>[] = [
  {
    key: "timestamp", label: "Recorded",
    className: "w-51",
    render: (r) => <Timestamp value={r.timestamp} />,
  },
  {
    key: "action", label: "Action",
    className: "w-[17%]",
    render: (r) => <StatusBadge tone={ACTION_TONE[r.action] ?? "neutral"}>{label(r.action)}</StatusBadge>,
  },
  {
    key: "entity_id", label: "Entity",
    className: "w-[17%]",
    render: (r) => {
      const { primary, secondary } = entityLabel(r);
      return (
        <span className="block min-w-0">
          <span className="block truncate font-semibold text-ink" title={r.entity_id ? String(r.entity_id) : primary}>{primary}</span>
          <span className="block text-label text-muted">{secondary}</span>
        </span>
      );
    },
  },
  {
    key: "performed_by", label: "Performed by",
    className: "w-[14%]",
    render: (r) => (
      <span className="block truncate font-medium text-ink" title={String(r.performed_by)}>{actorName(r)}</span>
    ),
  },
  {
    key: "metadata", label: "Details",
    // No explicit width: fills the rest with the readable summary.
    render: (r) => {
      const meta = (r.metadata ?? null) as Record<string, unknown> | null;
      if (!meta || Object.keys(meta).length === 0) return <span className="text-muted">—</span>;
      const summary = summarizeMeta(r.action, meta);
      return (
        <div className="min-w-0">
          {summary && <span className="block truncate text-caption text-ink" title={summary}>{summary}</span>}
          <details onClick={(e) => e.stopPropagation()} className="mt-0.5">
            <summary className="inline-flex min-h-11 cursor-pointer list-none items-center text-label font-medium text-link hover:underline sm:min-h-0">Raw metadata</summary>
            <pre className="mt-1 max-w-full overflow-x-auto rounded-lg border border-line bg-surface-2 px-2 py-1.5 text-label text-muted">{JSON.stringify(meta, null, 2)}</pre>
          </details>
        </div>
      );
    },
  },
];

export default function AuditPage() {
  // `useSearchParams` needs a Suspense boundary.
  return (
    <Suspense fallback={<RouteSkeleton />}>
      <AuditTrail />
    </Suspense>
  );
}

function AuditTrail() {
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  // The filter lives in the URL, so a filtered view can be linked and survives reload and Back.
  const entityId = params.get("entity_id") ?? "";
  const entityType = params.get("type") ?? "all";
  const page = Math.max(0, Number(params.get("page") ?? 1) - 1) || 0;
  const [entityIdInput, setEntityIdInput] = useState(entityId);
  const [exporting, setExporting] = useState(false);
  const [exportNote, setExportNote] = useState<{ tone: "ok" | "error"; text: string } | null>(null);

  const state = useFetch(
    () => getAuditLog({
      entity_id: entityId || undefined,
      entity_type: entityType === "all" ? undefined : entityType,
      limit: PAGE_SIZE,
      offset: page * PAGE_SIZE,
    }),
    [entityId, entityType, page],
    "audit",
  );
  const summary = useFetch(() => getAuditSummary(entityId || undefined), [entityId], "audit-summary");

  function navigate(next: { entity_id?: string; type?: string; page?: number }) {
    const q = new URLSearchParams();
    const id = next.entity_id ?? entityId;
    const type = next.type ?? entityType;
    const pg = next.page ?? 0;
    if (id) q.set("entity_id", id);
    if (type !== "all") q.set("type", type);
    if (pg > 0) q.set("page", String(pg + 1));
    router.replace(q.toString() ? `${pathname}?${q}` : pathname, { scroll: false });
  }

  // A new entity search starts from All: a type tab kept from before could match nothing.
  function search(id: string) {
    setEntityIdInput(id);
    navigate({ entity_id: id, type: "all", page: 0 });
  }

  const byType = summary.status === "live" ? summary.data.by_entity_type : {};
  const types = Object.keys(byType).sort((a, b) => byType[b] - byType[a]);
  if (entityType !== "all" && !types.includes(entityType)) types.push(entityType);
  const allCount = summary.status === "live" ? summary.data.total : undefined;

  const rows = state.status === "live" ? state.data.items : [];
  const total = state.status === "live" ? state.data.total : 0;
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));

  async function runExport() {
    setExporting(true);
    setExportNote(null);
    try {
      const filters = { entity_type: entityType === "all" ? undefined : entityType, entity_id: entityId || undefined };
      const result = await exportAuditLog(filters);
      const blob = new Blob([JSON.stringify(result.items, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      const suffix = [filters.entity_type, filters.entity_id].filter(Boolean).join("-");
      a.href = url;
      a.download = `kairos-audit-log${suffix ? `-${suffix.replace(/[^\w.-]+/g, "_")}` : ""}.json`;
      a.click();
      URL.revokeObjectURL(url);
      setExportNote({
        tone: "ok",
        text: result.truncated
          ? `Exported the newest ${result.exported.toLocaleString()} of ${result.total.toLocaleString()} entries, with personal identifiers masked.`
          : `Exported ${result.exported.toLocaleString()} entries, with personal identifiers masked.`,
      });
    } catch (e) {
      setExportNote({ tone: "error", text: `The export failed. ${plainError(e as Error)}` });
    } finally {
      setExporting(false);
    }
  }

  const toolbar = (
    <div className="flex min-w-0 flex-1 flex-col gap-3 xl:flex-row xl:items-center">
      <div className="min-w-0 flex-1">
        <FilterTabs
          label="Entity type"
          tabs={[
            { key: "all", label: "All entity types", count: allCount },
            ...types.map((t) => ({ key: t, label: label(t), count: byType[t] ?? 0 })),
          ]}
          active={entityType}
          onChange={(type) => navigate({ type, page: 0 })}
        />
      </div>
      <form
        role="search"
        className="flex min-w-0 items-center gap-2"
        onSubmit={(e) => { e.preventDefault(); search(entityIdInput.trim()); }}
      >
        <input
          value={entityIdInput}
          onChange={(e) => setEntityIdInput(e.target.value)}
          placeholder="Filter by entity ID"
          aria-label="Filter by entity ID"
          className="tabular h-9 min-w-0 flex-1 rounded-lg border border-line bg-surface px-3 text-body transition-colors focus:border-accent focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent sm:text-caption xl:w-64 xl:flex-none"
        />
        <Button type="submit">Search</Button>
        {entityId && (
          <Button type="button" aria-label="Clear the entity filter" className="w-11 px-0 sm:w-9" onClick={() => search("")}>
            <Icon name="x" size={14} />
          </Button>
        )}
      </form>
    </div>
  );

  const emptyState = state.status === "error" ? (
    <div className="flex flex-col items-center gap-3 text-center">
      <p role="alert" className="text-body text-muted">The audit trail could not be loaded. {plainError(state.error)}</p>
      <Button variant="primary" onClick={state.retry}>Retry</Button>
    </div>
  ) : entityId ? (
    <p className="text-center text-body text-muted">
      No entries match the entity ID <span className="tabular font-semibold text-ink">{entityId}</span>{entityType !== "all" && <> among {label(entityType)} entries</>}. The match is exact and case-sensitive.
    </p>
  ) : (
    <p className="text-center text-body text-muted">No audit activity{entityType !== "all" && <> for {label(entityType)}</>}.</p>
  );

  return (
    <div data-testid="audit-workspace" className="mx-auto max-w-[1400px]">
      <PageHeader
        title="Audit Trail"
        info="Every governance decision, ingestion and Copilot answer, newest first. Entries are append-only, and an export masks personal identifiers."
        actions={
          <Button onClick={runExport} disabled={exporting || state.status !== "live" || total === 0}>
            {exporting ? "Exporting…" : "Export JSON"}
          </Button>
        }
      />
      {exportNote && (
        <p role={exportNote.tone === "error" ? "alert" : "status"} className={`mt-4 border border-line bg-surface px-4 py-3 text-caption ${exportNote.tone === "error" ? "text-danger" : "text-muted"}`}>
          {exportNote.text}
        </p>
      )}

      <section data-testid="audit-entries" className="mt-4">
        <DataTable<AuditRow>
          columns={COLUMNS}
          rows={rows}
          keyFn={(r) => r.log_id}
          loading={state.status === "loading"} loadingRow={57}
          minWidth={900}
          emptyState={emptyState}
          toolbar={toolbar}
        />
        {state.status === "live" && total > 0 && (
          <Pager
            label="Audit pages"
            start={page * PAGE_SIZE + 1}
            end={Math.min((page + 1) * PAGE_SIZE, total)}
            total={total}
            prev={page === 0 ? null : () => navigate({ page: page - 1 })}
            next={page >= pages - 1 ? null : () => navigate({ page: page + 1 })}
          />
        )}
      </section>
    </div>
  );
}
