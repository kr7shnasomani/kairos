"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useMemo, useState } from "react";
import { getAllEvents, getPendingConflicts, getQuarantine } from "@/lib/api";
import { useFetch } from "@/lib/use-fetch";
import { label } from "@/lib/labels";
import { relativeTime } from "@/lib/utils";
import { Button, ButtonLink, DataTable, EmptyState, FilterTabs, PageHeader, StatusBadge, type TableColumn, BackLink } from "@/components/ui";
import { StatPills } from "@/components/stat-pills";
import { routeAllowed, useRole } from "@/components/use-role";
import type { Role } from "@/lib/types";
import { LinkArrow } from "@/components/icon";

type NcSource = "conflict" | "inspection" | "dispute";

interface Nc extends Record<string, unknown> {
  id: string;
  source: NcSource;
  asset_id: string | null;
  /** Only where it says more than the kind badge above it. */
  title?: string;
  detail: string;
  tone: "danger" | "caution";
  when: string;
  origin: { href: string; label: string };
}

const SOURCE_LABEL: Record<NcSource, string> = {
  conflict: "Knowledge conflict",
  inspection: "Failed inspection",
  dispute: "Disputed input",
};

const SOURCE_NAME: Record<NcSource, string> = { conflict: "conflicts", inspection: "inspections", dispute: "disputed inputs" };

/** What a click on the row opens: the record itself, or its asset for a role that cannot open the record. */
const rowHref = (r: Nc, role: Role | null): string | null =>
  role !== null && routeAllowed(r.origin.href, role) ? r.origin.href : r.asset_id ? `/assets/${encodeURIComponent(r.asset_id)}` : null;

function columns(role: Role | null): TableColumn<Nc>[] {
  return [
    {
      // The widest column: the issue and what was found, together. It was a truncated "Conflict on …"
      // beside a narrow Finding column that cut off why the row was urgent.
      key: "title", label: "Issue",
      render: (r) => (
        <span className="block min-w-0">
          <StatusBadge tone={r.tone}>{SOURCE_LABEL[r.source]}</StatusBadge>
          {r.title && <span className="mt-1 block font-semibold text-ink [overflow-wrap:anywhere]">{r.title}</span>}
          <span className="mt-1 line-clamp-2 text-caption text-muted [overflow-wrap:anywhere]" title={r.detail}>{r.detail}</span>
        </span>
      ),
    },
    {
      key: "tone", label: "Priority", className: "w-25", sortValue: (r) => (r.tone === "danger" ? 0 : 1),
      render: (r) => <span className={`text-caption font-semibold ${r.tone === "danger" ? "text-danger" : "text-caution"}`}>{r.tone === "danger" ? "Urgent" : "Attention"}</span>,
    },
    {
      key: "asset_id", label: "Asset", className: "w-32.5",
      render: (r) => r.asset_id
        ? <Link href={`/assets/${encodeURIComponent(r.asset_id)}`} className="tabular text-caption font-semibold text-link [overflow-wrap:anywhere]">{r.asset_id}</Link>
        : <span className="text-muted">None</span>,
    },
    {
      key: "when", label: "Raised", className: "w-25", sortValue: (r) => Date.parse(r.when),
      render: (r) => <span className="tabular text-caption text-muted" title={r.when}>{relativeTime(r.when)}</span>,
    },
    {
      // Plain text for a role that cannot open the record: the auditor's links all bounced to /compliance.
      key: "origin", label: "Source", className: "w-35",
      render: (r) => role !== null && routeAllowed(r.origin.href, role)
        ? <Link href={r.origin.href} className="text-caption text-link">Open {r.origin.label.toLowerCase()}<LinkArrow /></Link>
        : <span className="text-caption text-muted">{r.origin.label}</span>,
    },
  ];
}

/** Opens the RCA workspace on this row's asset. */
const RCA_COLUMN: TableColumn<Nc> = {
  key: "rca", label: "Actions", className: "w-30",
  render: (r) => (
    <ButtonLink
      aria-label={r.asset_id ? `Root-cause analysis for ${r.asset_id}` : "Root-cause analysis"}
      href={r.asset_id ? `/rca?asset_id=${encodeURIComponent(r.asset_id)}` : "/rca"}
      className="h-8 whitespace-nowrap px-3 text-caption"
    >
      Open RCA
    </ButtonLink>
  ),
};

export default function NonConformancePage() {
  // The auditor reads this queue but cannot open /rca (staff only): no dead "Open RCA" for it.
  const role = useRole();
  const router = useRouter();
  const canRca = role !== null && routeAllowed("/rca", role);
  const [filter, setFilter] = useState<"all" | NcSource>("all");

  // Open conflicts only (a cap over all statuses could hide open ones behind resolved ones), every
  // inspection event (the latest 50 events of any type missed most failed inspections), and
  // disputed inputs. One failed source no longer blanks the others: it is named instead.
  const state = useFetch(async () => {
    const [c, q, e] = await Promise.allSettled([getPendingConflicts(), getQuarantine(), getAllEvents("inspection_complete")]);
    if (c.status === "rejected" && q.status === "rejected" && e.status === "rejected") throw c.reason;
    const failed = ([["conflict", c], ["dispute", q], ["inspection", e]] as const)
      .filter(([, r]) => r.status === "rejected").map(([s]) => s as NcSource);
    return {
      data: {
        conflicts: c.status === "fulfilled" ? c.value.data.items ?? [] : [],
        quarantine: q.status === "fulfilled" ? q.value.data.items ?? [] : [],
        events: e.status === "fulfilled" ? e.value.data.items ?? [] : [],
        failed,
      },
      source: "live" as const,
    };
  }, [], "nonconformance");
  const loading = state.status === "loading";
  const failedAll = state.status === "error";
  const hasData = state.status === "live";

  const items = useMemo<Nc[]>(() => {
    if (!hasData) return [];
    const { conflicts, quarantine, events } = state.data;
    const ncs: Nc[] = [];
    for (const cf of conflicts) {
      if (cf.status === "resolved") continue;
      const severity = label(cf.severity).toLowerCase();
      ncs.push({
        id: cf.conflict_id, source: "conflict", asset_id: cf.asset_id,
        title: `Conflict on ${label(cf.parameter).toLowerCase()}`,
        // Says why a minor conflict is Urgent: it is past its review deadline.
        detail: `${label(cf.track)} track, ${severity} severity${cf.is_overdue ? ", overdue" : ""}`,
        tone: cf.severity === "safety_critical" || cf.is_overdue ? "danger" : "caution",
        when: cf.created_at,
        origin: { href: "/governance/conflicts", label: "Conflict" },
      });
    }
    for (const qi of quarantine) {
      if (qi.review_status !== "disputed") continue;
      ncs.push({
        id: qi.item_id, source: "dispute", asset_id: qi.asset_id,
        detail: qi.content,
        tone: "caution", when: qi.submitted_at,
        origin: { href: "/governance/quarantine", label: "Quarantine" },
      });
    }
    for (const ev of events) {
      const payload = (ev.payload ?? {}) as Record<string, unknown>;
      if (ev.event_type !== "inspection_complete" || String(payload.result ?? "") !== "failed") continue;
      ncs.push({
        id: ev.event_id, source: "inspection", asset_id: ev.asset_id ?? null,
        detail: String(payload.findings ?? "No findings recorded"),
        tone: "danger", when: ev.occurred_at,
        origin: { href: `/events/${ev.event_id}`, label: "Event" },
      });
    }
    return ncs.sort((a, b) => (a.when < b.when ? 1 : -1));
  }, [state, hasData]);

  const counts = useMemo(() => ({
    conflict: items.filter((i) => i.source === "conflict").length,
    inspection: items.filter((i) => i.source === "inspection").length,
    dispute: items.filter((i) => i.source === "dispute").length,
    urgent: items.filter((i) => i.tone === "danger").length,
  }), [items]);

  const rows = filter === "all" ? items : items.filter((i) => i.source === filter);
  const partial = hasData ? state.data.failed : [];

  return (
    <div data-testid="nonconformance-workspace" className="mx-auto max-w-[1400px]">
      <BackLink href="/compliance">Compliance</BackLink>

      <PageHeader
        className="mt-4"
        title="Non-Conformance Tracking"
        info="Open non-conformances drawn from unresolved knowledge conflicts, failed inspections and disputed field inputs. Use it to see what is still open, how urgent it is and why."
      />

      {/* Counts only when there is data to count: an error used to show "Open 0" above it. */}
      {!failedAll && (
        <>
          <section data-testid="nonconformance-summary" className="mt-5">
            <StatPills
              loading={loading}
              pills={[
                { key: "urgent", label: "Urgent", value: counts.urgent, tone: "danger" },
                { key: "attention", label: "Attention", value: items.length - counts.urgent },
              ]}
            />
          </section>

          {partial.length > 0 && (
            <p role="alert" className="mt-3 border border-line bg-surface px-4 py-3 text-caption text-caution">
              Could not load {partial.map((s) => SOURCE_NAME[s]).join(" or ")}; the queue below is incomplete.
            </p>
          )}

          <section data-testid="nonconformance-filters" className="mt-4 flex flex-wrap items-center gap-3">
            <FilterTabs
              tabs={[
                { key: "all", label: "All", count: loading ? null : items.length },
                { key: "conflict", label: "Conflicts", count: loading ? null : counts.conflict },
                { key: "inspection", label: "Inspections", count: loading ? null : counts.inspection },
                { key: "dispute", label: "Disputes", count: loading ? null : counts.dispute },
              ]}
              active={filter}
              onChange={(k) => setFilter(k as "all" | NcSource)}
            />
          </section>
        </>
      )}

      <section data-testid="nonconformance-queue" className="mt-4">
        {failedAll ? (
          <div className="flex flex-col items-center gap-3 rounded-xl border border-line bg-surface px-4 py-10 text-center">
            <p className="text-body text-muted">Could not load non-conformances.</p>
            <Button variant="primary" onClick={state.retry}>Retry</Button>
          </div>
        ) : (
          <DataTable<Nc>
            key={filter}
            columns={canRca ? [...columns(role), RCA_COLUMN] : columns(role)}
            rows={rows}
            keyFn={(r) => `${r.source}-${r.id}`}
            pageSize={25}
            minWidth={860}
            rowOpens={(r) => rowHref(r, role) !== null}
            onRowClick={(r) => router.push(rowHref(r, role)!)}
            loading={loading} loadingRow={99}
            emptyState={<EmptyState message="No open non-conformances" />}
          />
        )}
      </section>
    </div>
  );
}
