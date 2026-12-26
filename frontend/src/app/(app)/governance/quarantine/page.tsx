"use client";

import { Suspense, useEffect, useMemo, useState } from "react";
import { useSearchParams } from "next/navigation";
import type { QuarantineItem } from "@/lib/types";
import { getQuarantine, promoteQuarantine } from "@/lib/api";
import { useFetch } from "@/lib/use-fetch";
import { Button, DataTable, EmptyState, FilterTabs, PageHeader, BackLink } from "@/components/ui";
import { useRole, PROMOTE_ROLES, visibleTo } from "@/components/use-role";
import { QueuePills } from "@/components/stat-pills";
import { ItemPanel } from "./_components/item-panel";
import { ActionModals, NOT_SEARCHABLE, promoted, type ActionMode, type Run } from "./_components/actions";
import { buildColumns, typeKey, type QuarantineRow } from "./_components/columns";
import { plainError } from "@/lib/utils";

const TYPE_TABS: Array<[key: string, name: string]> = [
  ["field_observation", "Field obs."],
  ["voice_note", "Voice"],
  ["elicitation_response", "Elicitation"],
  ["offboarding_response", "Offboarding"],
  ["deviation_flag", "Deviation"],
  ["extraction", "Extraction"],
];

const inStatus = (it: QuarantineItem, status: string) =>
  status === "all" || (status === "pending" ? it.review_status === "pending" : it.review_status !== "pending");

export default function QuarantinePage() {
  // `useSearchParams` needs a Suspense boundary.
  return (
    <Suspense>
      <QuarantineWorkspace />
    </Suspense>
  );
}

function QuarantineWorkspace() {
  const params = useSearchParams();
  const role = useRole();
  const canPromote = visibleTo(PROMOTE_ROLES, role);
  // Mirrors require_role on POST /events/deviation-flag/{id}/resolve. Confirming promotes the item, so it
  // takes canPromote (reliability, admin, demo); an engineer may only dismiss.
  const canResolveDeviation = role === "engineer" || role === "reliability" || role === "admin" || role === "demo";

  const [reload, setReload] = useState(0);
  const state = useFetch(() => getQuarantine(), [reload], "quarantine");
  const loading = state.status === "loading";

  const [panelId, setPanelId] = useState<string | null>(null);
  const [modal, setModal] = useState<ActionMode | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  // `?type=offboarding_response` (a completed handover session links here) opens on that tab.
  const [typeFilter, setTypeFilter] = useState(() => {
    const wanted = params.get("type");
    return TYPE_TABS.some(([key]) => key === wanted) ? wanted! : "all";
  });
  const [statusFilter, setStatusFilter] = useState("pending");

  const hasData = state.status === "live";
  // Counts only from a live list; a failed or loading list shows the tab names alone.
  const live = (n: number) => (hasData ? n : loading ? null : undefined);

  const [nowMs, setNowMs] = useState(0);
  useEffect(() => {
    const tick = () => setNowMs(Date.now());
    tick();
    const timer = window.setInterval(tick, 60_000);
    return () => window.clearInterval(timer);
  }, []);

  const items = useMemo<QuarantineItem[]>(() => (hasData ? state.data.items ?? [] : []), [state, hasData]);

  const counts = useMemo(() => {
    const pending = items.filter((i) => i.review_status === "pending");
    // Type counts follow the status tab, so each one matches the rows its tab would show.
    const byType: Record<string, number> = {};
    for (const it of items) if (inStatus(it, statusFilter)) byType[typeKey(it)] = (byType[typeKey(it)] ?? 0) + 1;
    return {
      all: items.length,
      pending: pending.length,
      resolved: items.length - pending.length,
      overdue: pending.filter((i) => i.is_overdue).length,
      disputed: items.filter((i) => i.review_status === "disputed").length,
      promoted: items.filter((i) => i.review_status === "promoted").length,
      inStatus: items.filter((i) => inStatus(i, statusFilter)).length,
      byType,
    };
  }, [items, statusFilter]);

  // Filter + default order: overdue first, then oldest.
  const rows = useMemo<QuarantineRow[]>(() => {
    return items
      .filter((it) => (typeFilter === "all" || typeKey(it) === typeFilter) && inStatus(it, statusFilter))
      .sort((a, b) => Number(b.is_overdue) - Number(a.is_overdue) || Date.parse(a.submitted_at) - Date.parse(b.submitted_at));
  }, [items, typeFilter, statusFilter]);

  const columns = useMemo(() => buildColumns(nowMs, (r) => setPanelId(r.item_id)), [nowMs]);
  const panelItem = panelId ? items.find((i) => i.item_id === panelId) ?? null : null;

  const run: Run = async (mutate, success, failure) => {
    if (!panelItem) return;
    setBusy(panelItem.item_id);
    setError(null);
    setNotice(null);
    try {
      const reply = await mutate();
      const said = typeof success === "function" ? success(reply) : success;
      if (said === NOT_SEARCHABLE) setError(said);
      else setNotice(said);
    } catch (e) {
      // The server's own reason (a 409 on a raised deviation, a role refusal) beats a generic line.
      setError(e instanceof Error ? `${failure} ${plainError(e)}` : failure);
    } finally {
      setModal(null);
      setPanelId(null);
      setBusy(null);
      setReload((r) => r + 1); // after a refusal too: the item may have changed since it was opened
    }
  };

  return (
    <div data-testid="quarantine-workspace" className="mx-auto max-w-[1400px]">
      <BackLink href="/governance">Governance</BackLink>

      <PageHeader
        className="mt-4"
        title="Quarantine"
        info="Unverified field inputs awaiting human review. Promotion to the canonical graph is a one-way gate: nothing is auto-promoted, ever."
      />

      <section data-testid="quarantine-summary" className="mt-5">
        {(loading || hasData) && <QueuePills
          loading={loading}
          pills={[
            { key: "overdue", label: "Overdue", value: counts.overdue, tone: "danger" },
            { key: "disputed", label: "Disputed", value: counts.disputed },
            { key: "promoted", label: "Promoted", value: counts.promoted },
          ]}
        />}
      </section>

      <section data-testid="quarantine-filters" className="mt-4 flex flex-wrap items-center gap-3">
        <FilterTabs
          tabs={[
            { key: "all", label: "All", count: live(counts.all) },
            { key: "pending", label: "Pending", count: live(counts.pending) },
            { key: "resolved", label: "Resolved", count: live(counts.resolved) },
          ]}
          active={statusFilter}
          onChange={setStatusFilter}
          label="Review status"
        />
        <FilterTabs
          tabs={[
            { key: "all", label: "All types", count: live(counts.inStatus) },
            ...TYPE_TABS.map(([key, name]) => ({ key, label: name, count: live(counts.byType[key] ?? 0) })),
          ]}
          active={typeFilter}
          onChange={setTypeFilter}
          label="Input type"
        />
        {!canPromote && <span className="text-label text-muted">Read-only {role}</span>}
      </section>

      {error && (
        <p className="mt-3 rounded-lg border border-[color-mix(in_srgb,var(--danger)_35%,var(--line))] bg-[color-mix(in_srgb,var(--danger)_8%,var(--surface))] px-3 py-2 text-caption text-danger">
          {error}
        </p>
      )}
      {notice && (
        <p className="mt-3 rounded-lg border border-[color-mix(in_srgb,var(--verified)_35%,var(--line))] bg-[color-mix(in_srgb,var(--verified)_8%,var(--surface))] px-3 py-2 text-caption text-verified">
          {notice}
        </p>
      )}

      <section data-testid="quarantine-queue" className="mt-4">
        {state.status === "error" ? (
          <div className="flex flex-col items-center gap-3 rounded-xl border border-line bg-surface px-4 py-10 text-center">
            <p className="text-body text-muted">Could not load the quarantine queue.</p>
            <Button variant="primary" onClick={state.retry}>Retry</Button>
          </div>
        ) : !loading && items.length === 0 ? (
          <EmptyState message="Quarantine is clear." />
        ) : (
          <DataTable<QuarantineRow>
            key={`${statusFilter}:${typeFilter}`}
            columns={columns}
            rows={rows}
            keyFn={(r) => r.item_id}
            // The default floor counts the columns a phone hides, so the table still scrolled sideways.
            minWidth={340}
            pageSize={25}
            loading={loading} loadingRows={14}
            onRowClick={(r) => setPanelId(r.item_id)}
            emptyState={<EmptyState message="No items match the current filters." />}
          />
        )}
      </section>

      {panelItem && (
        <ItemPanel
          item={panelItem}
          nowMs={nowMs}
          canPromote={canPromote}
          canResolveDeviation={canResolveDeviation}
          busy={busy === panelItem.item_id}
          escDisabled={modal !== null}
          onClose={() => setPanelId(null)}
          onAction={setModal}
          onFinishPromotion={() => run(
            // The server finishes it as it was approved, whatever this says, and runs only what is missing.
            () => promoteQuarantine(panelItem.item_id, { authority_level: 5, relationship_type: "DOCUMENTED_BY" }),
            promoted,
            "Could not finish this promotion.",
          )}
        />
      )}
      {panelItem && modal && (
        <ActionModals
          canConfirmDeviation={canPromote}
          item={panelItem}
          mode={modal}
          busy={busy === panelItem.item_id}
          onClose={() => setModal(null)}
          run={run}
        />
      )}
    </div>
  );
}
