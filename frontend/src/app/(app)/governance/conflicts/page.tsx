"use client";

import { useRouter } from "next/navigation";
import { useEffect, useMemo, useState } from "react";
import { getConflictTotal, getConflicts, getMocList, resolveConflict } from "@/lib/api";
import { useFetch } from "@/lib/use-fetch";
import { plainError } from "@/lib/utils";
import { Button, DataTable, EmptyState, FilterTabs, Modal, PageHeader, BackLink } from "@/components/ui";
import { StatPills } from "@/components/stat-pills";
import { buildColumns, winningLabel, type ConflictRow } from "./_components/columns";


/** The Undecided tab is open plus pending MoC, so it asks for both undecided statuses. */
const STATUS_QUERY: Record<string, string | undefined> = { open: "open,pending_moc", resolved: "resolved", all: undefined };

export default function ConflictsPage() {
  const router = useRouter();
  const [statusFilter, setStatusFilter] = useState("open");
  const [trackFilter, setTrackFilter] = useState("all");
  // The list is filtered by the server, so a status tab is never cut short by a page limit.
  const state = useFetch(() => getConflicts(STATUS_QUERY[statusFilter]), [statusFilter], "conflicts");
  const loading = state.status === "loading";
  const hasData = state.status === "live";

  // Counts are server totals (limit=1), the same queries the governance hub reads.
  const [reloadCounts, setReloadCounts] = useState(0);
  const totals = useFetch(async () => {
    const [open, pendingMoc, resolvedTotal, overdue] = await Promise.all(
      ["status=open", "status=pending_moc", "status=resolved", "overdue=true"].map((f) => getConflictTotal(f)),
    );
    return { data: { open, pendingMoc, resolved: resolvedTotal, overdue }, source: "live" as const };
  }, [reloadCounts], "conflict-counts");
  const counts = totals.status === "live" ? totals.data : null;
  const none = totals.status === "loading" ? null : undefined;

  // Engineering conflicts link straight to their own MoC when one exists.
  const mocs = useFetch(() => getMocList(), [], "mocs");
  const mocByConflict = useMemo(() => {
    const map = new Map<string, string>();
    if (mocs.status === "live") for (const m of mocs.data.items) if (m.conflict_id) map.set(m.conflict_id, m.moc_id);
    return map;
  }, [mocs]);

  const [resolved, setResolved] = useState<ReadonlySet<string>>(new Set());
  const [confirm, setConfirm] = useState<ConflictRow | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [nowMs, setNowMs] = useState(0);

  useEffect(() => {
    const tick = () => setNowMs(Date.now());
    tick();
    const timer = window.setInterval(tick, 60_000);
    return () => window.clearInterval(timer);
  }, []);

  // Fetched items with optimistic resolve overrides applied.
  const items = useMemo<ConflictRow[]>(() => {
    const fetched = hasData ? state.data.items ?? [] : [];
    return fetched.map((c) => (resolved.has(c.conflict_id) ? { ...c, status: "resolved" as const } : c));
  }, [state, hasData, resolved]);

  async function resolve(c: ConflictRow) {
    setConfirm(null);
    setBusy(c.conflict_id);
    setError(null);
    setResolved((s) => new Set(s).add(c.conflict_id));
    try {
      await resolveConflict(c.conflict_id, { decision: "accept_higher_authority" });
      setReloadCounts((n) => n + 1);
    } catch (e) {
      setResolved((s) => { const next = new Set(s); next.delete(c.conflict_id); return next; });
      setError(`Could not resolve the conflict. ${e instanceof Error ? plainError(e) : ""}`.trim());
    } finally {
      setBusy(null);
    }
  }

  const rows = useMemo(() => items.filter((c) => {
    if (statusFilter === "open" && c.status === "resolved") return false;
    if (statusFilter === "resolved" && c.status !== "resolved") return false;
    return trackFilter === "all" || c.track === trackFilter;
  }), [items, statusFilter, trackFilter]);

  const columns = useMemo(
    () => buildColumns(nowMs, busy, setConfirm, (id) => mocByConflict.get(id)),
    [nowMs, busy, mocByConflict],
  );
  const hasFilters = statusFilter !== "all" || trackFilter !== "all";

  return (
    <div data-testid="conflicts-workspace" className="mx-auto max-w-[1400px]">
      <BackLink href="/governance">Governance</BackLink>

      <PageHeader
        className="mt-4"
        title="Conflicts"
        info="Contradictions between sources, split by track. Administrative conflicts resolve here; engineering conflicts are safety-critical and route through Management of Change."
      />

      <section data-testid="conflicts-summary" className="mt-5">
        {(totals.status === "loading" || counts) && (
          <StatPills
            loading={totals.status === "loading"}
            pills={[
              { key: "open", label: "Open", value: counts?.open ?? 0 },
              { key: "pending_moc", label: "Pending MoC", value: counts?.pendingMoc ?? 0 },
              { key: "overdue", label: "SLA overdue", value: counts?.overdue ?? 0, tone: "danger" },
            ]}
          />
        )}
      </section>

      <section data-testid="conflicts-filters" className="mt-4 flex flex-wrap items-center gap-3">
        <FilterTabs
          label="Status"
          tabs={[
            { key: "all", label: "All", count: counts ? counts.open + counts.pendingMoc + counts.resolved : none },
            { key: "open", label: "Undecided", count: counts ? counts.open + counts.pendingMoc : none },
            { key: "resolved", label: "Resolved", count: counts ? counts.resolved : none },
          ]}
          active={statusFilter}
          onChange={setStatusFilter}
        />
        <FilterTabs
          label="Track"
          tabs={[
            { key: "all", label: "All tracks" },
            { key: "administrative", label: "Administrative" },
            { key: "engineering", label: "Engineering" },
          ]}
          active={trackFilter}
          onChange={setTrackFilter}
        />
      </section>

      {error && (
        <p role="alert" className="mt-3 rounded-lg border border-[color-mix(in_srgb,var(--danger)_35%,var(--line))] bg-[color-mix(in_srgb,var(--danger)_8%,var(--surface))] px-3 py-2 text-caption text-danger">
          {error}
        </p>
      )}

      <section data-testid="conflicts-queue" className="mt-4">
        {state.status === "error" ? (
          <div className="flex flex-col items-center gap-3 rounded-xl border border-line bg-surface px-4 py-10 text-center">
            <p className="text-body text-muted">Could not load the conflict queue.</p>
            <Button variant="primary" onClick={state.retry}>Retry</Button>
          </div>
        ) : (
          <DataTable<ConflictRow>
            key={`${statusFilter}:${trackFilter}`}
            columns={columns}
            rows={rows}
            keyFn={(r) => r.conflict_id}
            // The default floor counts the columns a phone hides, so the table still scrolled sideways.
            minWidth={340}
            pageSize={25}
            onRowClick={(r) => router.push(`/governance/conflicts/${encodeURIComponent(r.conflict_id)}`)}
            loading={loading} loadingRow={53}
            emptyState={<EmptyState message={hasFilters && items.length > 0 ? "No conflicts match the current filters." : "No conflicts. Knowledge is consistent."} />}
          />
        )}
      </section>

      {confirm && (
        <Modal title="Resolve conflict" onClose={() => setConfirm(null)}>
          <div className="flex flex-col gap-3">
            <p className="text-caption text-muted">
              The higher-authority source stands: <span className="font-semibold text-ink">{winningLabel(confirm)}</span> becomes
              the accepted value, and the decision is recorded in the audit trail.
            </p>
            <div className="flex items-center gap-2">
              <Button variant="primary" onClick={() => resolve(confirm)}>Keep {winningLabel(confirm)}</Button>
              <Button variant="ghost" onClick={() => setConfirm(null)}>Cancel</Button>
            </div>
          </div>
        </Modal>
      )}
    </div>
  );
}
