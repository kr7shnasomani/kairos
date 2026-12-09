// Audit-pack assembly — evidence organised by regulatory clause for a chosen framework.
"use client";

import Link from "next/link";
import { Suspense, useState } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import type { AuditPackClause, AuditPackEvidence } from "@/lib/types";
import { getAuditPack } from "@/lib/api";
import { useFetch } from "@/lib/use-fetch";
import { fmtPct } from "@/lib/format";
import { frameworkLabel } from "@/lib/labels";
import { Button, DataTable, EmptyState, FilterTabs, PageHeader, StatusBadge, type TableColumn } from "@/components/ui";
import { StatPills } from "@/components/stat-pills";
import { Icon } from "@/components/icon";

// `key` must match the framework value stored on Neo4j regulation nodes (underscored). Only frameworks
// actually seeded in the graph are listed (GET /compliance/frameworks → configured_frameworks).
const FRAMEWORKS = ["OISD_117", "ISO_45001"];

/** AuditPackClause re-mapped so it satisfies DataTable's Record constraint. */
type ClauseRow = Pick<AuditPackClause, keyof AuditPackClause>;

const SHOWN = 3;

function minConfidence(c: ClauseRow): number | null {
  const values = (c.evidence ?? []).map((e) => e.confidence).filter((v): v is number => v != null);
  return values.length ? Math.min(...values) : null;
}

function EvidenceLink({ e }: { e: AuditPackEvidence }) {
  return (
    <li className="min-w-0">
      <Link href={`/documents/${encodeURIComponent(e.document_id)}`} className="text-label text-link [overflow-wrap:anywhere] hover:underline">
        {e.title ?? e.document_id}
      </Link>
      {e.verification_status === "verified" && <span className="ml-1.5 text-label text-verified-ink">verified</span>}
    </li>
  );
}

/** Every document, one per line. The first few show; the rest open on request and always print.
 *  The cell used to be one nowrap line clipped to part of a single file name, with "+69" hidden. */
function EvidenceList({ row }: { row: ClauseRow }) {
  const [open, setOpen] = useState(false);
  const docs = row.evidence ?? [];
  const applicable = row.applicable_assets ?? 0;
  return (
    <div className="min-w-0">
      <p className="tabular text-caption text-ink">
        {applicable > 0 ? `${row.assets_verified ?? 0} of ${applicable} assets verified` : "No asset in scope"}
      </p>
      <p className="tabular text-label text-muted">{row.verified_evidence_count ?? 0} of {docs.length} documents verified</p>
      {docs.length === 0 ? (
        <p className="mt-1 text-label text-danger">No supporting evidence</p>
      ) : (
        <>
          <ul className="mt-1 space-y-0.5">
            {docs.slice(0, SHOWN).map((e) => <EvidenceLink key={e.document_id} e={e} />)}
          </ul>
          {docs.length > SHOWN && (
            <>
              <ul className={`mt-0.5 space-y-0.5 ${open ? "" : "hidden print:block"}`}>
                {docs.slice(SHOWN).map((e) => <EvidenceLink key={e.document_id} e={e} />)}
              </ul>
              <button
                type="button"
                aria-expanded={open}
                onClick={() => setOpen((o) => !o)}
                className="mt-1 min-h-11 text-label font-semibold text-link hover:underline sm:min-h-0 print:hidden"
              >
                {open ? "Show fewer" : `Show all ${docs.length}`}
              </button>
            </>
          )}
        </>
      )}
    </div>
  );
}

function buildColumns(framework: string): TableColumn<ClauseRow>[] {
  return [
    {
      key: "clause_id", label: "Clause", sortable: true, className: "w-[130px]",
      // Wraps: "OISD-117 §4.1.1" was nowrap and read "OISD-117 §" on a phone and "§4.1." in print.
      render: (r) => <span className="tabular font-semibold text-ink">{framework} §{r.clause_id}</span>,
    },
    {
      key: "requirement_text", label: "Requirement", className: "w-[32%]",
      render: (r) => (
        <span className="block min-w-0">
          <span className="block text-caption text-ink">{r.requirement_text ?? "Not recorded"}</span>
          {r.applies_to && <span className="mt-0.5 block text-label text-muted">Applies to {r.applies_to.replace(/_/g, " ")}</span>}
        </span>
      ),
    },
    {
      key: "evidence", label: "Evidence", sortValue: (r) => (r.applicable_assets ? (r.assets_verified ?? 0) / r.applicable_assets : -1),
      render: (r) => <EvidenceList row={r} />,
    },
    {
      key: "confidence", label: "Lowest confidence", className: "w-[160px]", sortValue: (r) => minConfidence(r) ?? -1,
      render: (r) => {
        const min = minConfidence(r);
        return <span className="tabular text-caption text-muted">{min == null ? "None" : fmtPct(min)}</span>;
      },
    },
    {
      key: "clearance_blocked", label: "Status", className: "w-[190px]", sortValue: (r) => (r.clearance_blocked ? 0 : 1),
      // Never "Cleared": the pack is a draft and clearance is a human attestation.
      render: (r) => (
        <span className="block">
          {r.clearance_blocked
            ? <StatusBadge tone="caution">Requires human review</StatusBadge>
            : <StatusBadge tone="info">Ready for sign-off</StatusBadge>}
          {r.blocked_reason && <span className="mt-1 block text-label text-muted">{r.blocked_reason}</span>}
        </span>
      ),
    },
  ];
}

export default function AuditPackPage() {
  return (
    <Suspense>
      <AuditPack />
    </Suspense>
  );
}

function AuditPack() {
  // The framework lives in the URL: opening a document and pressing Back used to reset it to OISD-117.
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const requested = params.get("framework");
  const framework = requested && FRAMEWORKS.includes(requested) ? requested : FRAMEWORKS[0];
  const frameworkName = frameworkLabel(framework);
  const state = useFetch(() => getAuditPack(framework), [framework]);
  const loading = state.status === "loading";
  const failed = state.status === "error";
  const pack = state.status === "live" ? state.data : null;

  const clauses: ClauseRow[] = pack?.clauses ?? [];
  const reviewNeeded = clauses.filter((c) => c.clearance_blocked).length;

  return (
    <div data-testid="audit-pack-workspace" className="mx-auto max-w-[1400px] print:max-w-none">
      <div className="print:hidden">
        <Link href="/compliance" className="inline-flex min-h-11 items-center gap-1.5 text-body text-muted hover:text-ink sm:min-h-0">
          <Icon name="caret-left" size={15} />
          Compliance
        </Link>
      </div>

      <PageHeader
        className="mt-4"
        title="Audit Pack Assembly"
        lede="Evidence organised by regulatory clause, to prepare for an audit rather than to clear one. A clause is ready for sign-off only when every asset it applies to has verified evidence."
        actions={
          !failed && pack ? (
            <Button variant="ghost" onClick={() => window.print()} className="print:hidden">
              Print / export PDF
            </Button>
          ) : undefined
        }
      />

      {/* Counts only from a pack that loaded: an error used to show "Clauses 0" above the error. */}
      {!failed && (
        <section data-testid="audit-pack-summary" className="mt-5 print:hidden">
          <StatPills
            loading={loading}
            pills={[
              { key: "clauses", label: "Clauses", value: pack?.total_clauses ?? 0 },
              { key: "evidence", label: "Evidence documents", value: pack?.total_evidence_docs ?? 0 },
              { key: "review", label: "Human review", value: reviewNeeded, tone: "danger" },
            ]}
          />
        </section>
      )}

      <section data-testid="audit-pack-controls" className="mt-4 flex flex-wrap items-center gap-3 print:hidden">
        <FilterTabs
          tabs={FRAMEWORKS.map((f) => ({ key: f, label: frameworkLabel(f) }))}
          active={framework}
          onChange={(k) => router.replace(`${pathname}?framework=${encodeURIComponent(k)}`, { scroll: false })}
        />
        {pack && (
          <span className="text-label text-muted">
            <StatusBadge tone="neutral">{pack.status === "draft" ? "Draft" : pack.status ?? "Draft"}</StatusBadge>{" "}
            {pack.note ?? "Human sign-off required for all clearances."}
            {(pack.excluded_test_assets ?? 0) > 0 && ` ${pack.excluded_test_assets} test assets excluded.`}
          </span>
        )}
      </section>

      <section data-testid="audit-pack-clauses" className="mt-4">
        {failed ? (
          <div className="flex flex-col items-center gap-3 rounded-xl border border-line bg-surface px-4 py-10 text-center">
            <p className="text-body text-muted">Could not assemble the audit pack.</p>
            <Button variant="primary" onClick={state.retry}>Retry</Button>
          </div>
        ) : (
          <DataTable<ClauseRow>
            key={framework}
            columns={buildColumns(frameworkName)}
            rows={clauses}
            keyFn={(r) => r.clause_id}
            pageSize={25}
            loading={loading}
            emptyState={<EmptyState message={`No ${frameworkName} clauses are configured.`} />}
          />
        )}
      </section>

      {/* Printed packs carry the attestation the page says is mandatory; nothing here signs anything. */}
      {pack && (
        <section aria-hidden="true" className="mt-10 hidden break-inside-avoid border-t border-line pt-6 text-body text-ink print:block">
          <p className="font-semibold">{frameworkName} audit pack, draft printed {new Date().toLocaleDateString("en-GB", { day: "2-digit", month: "short", year: "numeric" })}</p>
          <p className="mt-1 text-caption text-muted">{pack.note}</p>
          <div className="mt-8 grid grid-cols-3 gap-8">
            {["Reviewed by (name)", "Role", "Date and signature"].map((l) => (
              <div key={l}><div className="h-10 border-b border-ink" /><p className="mt-1 text-label text-muted">{l}</p></div>
            ))}
          </div>
        </section>
      )}
    </div>
  );
}
