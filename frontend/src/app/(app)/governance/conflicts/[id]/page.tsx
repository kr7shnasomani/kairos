"use client";

// Conflict detail — both sources side by side with their authority, the SLA clock, the blast radius
// of the older source, and the decision: resolve (administrative) or route to MoC (engineering).
import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";
import { BlastRadiusPanel } from "@/components/lazy";
import { Button, ButtonLink, NotFoundState, PageHeader, StatusBadge, statusTone, BackLink, ErrorState } from "@/components/ui";
import { Panel } from "@/components/ui-card";
import { RESOLVE_ROLES, useRole, visibleTo } from "@/components/use-role";
import { getConflictDetail, getMocList, resolveConflict } from "@/lib/api";
import { useFetch } from "@/lib/use-fetch";
import { capitalize, nowMs, relativeTime, slaCountdown, triggerLabel } from "@/lib/utils";
import { SourceCard } from "../../_components/source-card";
import { StillStatedPanel } from "../../_components/still-stated-panel";
import { SEV_TONE, winningLabel } from "../_components/columns";

import { RouteSkeleton } from "@/components/route-skeleton";

export default function ConflictDetailPage() {
  const { id } = useParams<{ id: string }>();
  const state = useFetch(() => getConflictDetail(id), [id], "conflict");
  const role = useRole();
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [resolved, setResolved] = useState<{ at: string } | null>(null);
  // An engineering conflict opens its own MoC rather than the whole queue.
  const mocs = useFetch(() => getMocList(), [], "mocs");
  const [error, setError] = useState<string | null>(null);

  const back = (
    <BackLink href="/governance/conflicts">Conflicts</BackLink>
  );

  if (state.status === "loading") {
    return <RouteSkeleton />;
  }
  if (state.status === "error") {
    const missing = /\b404\b|not found/i.test(state.error.message);
    return (
      <div className="mx-auto max-w-[1400px]">
        {back}
        {missing ? (
          <div className="mt-6"><NotFoundState as="h1" what="conflict" id={id} back={{ label: "Back to conflicts", href: "/governance/conflicts" }} /></div>
        ) : (
          <ErrorState as="h1" className="mt-6" title="Could not load this conflict" error={state.error} onRetry={state.retry} />
        )}
      </div>
    );
  }

  const c = state.data;
  const status = resolved ? "resolved" : c.status;
  const sla = status !== "resolved" && c.sla_due_at
    ? (c.is_overdue ? { label: "SLA overdue", tone: "text-danger" } : slaCountdown(c.sla_due_at, nowMs()))
    : null;

  const resolvedBy = resolved ? "you" : c.resolved_by_name ?? null;
  const resolvedAt = resolved?.at ?? c.resolved_at ?? null;
  const changes = mocs.status === "live" ? mocs.data.items.filter((m) => m.conflict_id === c.conflict_id) : [];
  const mocId = changes[0]?.moc_id;
  // No approval is coming once every change was rejected, so the conflict is closed here (the API agrees).
  const changeRejected = c.track === "engineering" && changes.length > 0 && changes.every((m) => m.status === "rejected");

  const stands = c.both_can_stand ? "both limits stand" : "the old value stands";

  async function resolve() {
    setBusy(true);
    setError(null);
    try {
      await resolveConflict(c.conflict_id, { decision: changeRejected ? "change_rejected" : "accept_higher_authority", note: note.trim() || undefined });
      setResolved({ at: new Date().toISOString() });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Resolution failed.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div data-testid="conflict-detail-workspace" className="mx-auto max-w-[1400px]">
      {back}
      <PageHeader
        compact
        card
        className="mt-4"
        title={triggerLabel(c.parameter)}
        lede={<>
          {c.asset_id ? <Link href={`/assets/${encodeURIComponent(c.asset_id)}`} className="tabular font-semibold text-link hover:underline">{c.asset_id}</Link> : "No asset"}
          {", raised "}{relativeTime(c.created_at)}
          {sla && <>, <span className={`tabular font-semibold ${sla.tone}`}>{sla.label}</span></>}
        </>}
        actions={<>
          <StatusBadge tone={c.track === "engineering" ? "danger" : "info"}>{capitalize(c.track)} track</StatusBadge>
          <StatusBadge tone={SEV_TONE[c.severity] ?? "neutral"}>{capitalize(c.severity)}</StatusBadge>
          <StatusBadge tone={statusTone(status)}>{status === "pending_moc" ? "Pending MoC" : capitalize(status)}</StatusBadge>
        </>}
      />

      <div className="mt-5 grid items-start gap-5 lg:grid-cols-[minmax(0,1fr)_320px]">
        <main className="min-w-0 space-y-6">
          <Panel title="Conflicting sources" sub="Lower authority level wins by default; a human decides what becomes canonical.">
            <div className="@container">
              <div className="grid divide-y divide-line @md:grid-cols-2 @md:divide-x @md:divide-y-0">
                <SourceCard label="Source A" source={c.source_a ?? {}} authority={c.authority_a} />
                <SourceCard label="Source B" source={c.source_b ?? {}} authority={c.authority_b} />
              </div>
            </div>
          </Panel>
          {c.still_stated && <StillStatedPanel stated={c.still_stated} />}
          {c.source_a?.document_id
            ? <BlastRadiusPanel documentId={c.source_a.document_id} />
            : <p className="rounded-xl border border-line bg-surface p-4 text-caption text-muted">No source document recorded, so there is no blast radius to trace.</p>}
        </main>

        <aside className="space-y-3 rounded-xl border border-line bg-surface p-4 shadow-sm lg:sticky lg:top-6">
          <h2 className="text-sm font-semibold text-ink">Decision</h2>
          <p className="tabular break-all text-label text-muted">{c.conflict_id}</p>
          {status === "resolved" ? (
            <div role="status" className="space-y-1 text-caption">
              <p className="font-semibold text-verified">Resolved. {changeRejected ? capitalize(stands) : `${winningLabel(c)} stands`}.</p>
              {(resolvedBy || resolvedAt) && (
                <p className="text-muted">
                  {resolvedBy ? `By ${resolvedBy}` : "Decision recorded"}{resolvedAt ? `, ${relativeTime(resolvedAt)}` : ""}
                </p>
              )}
            </div>
          ) : c.track === "engineering" && !changeRejected ? (
            <>
              <p className="text-caption text-muted">Engineering-track conflicts close only through Management of Change sign-off.</p>
              {mocId
                ? <ButtonLink href={`/governance/moc/${encodeURIComponent(mocId)}`} variant="primary">Open the MoC</ButtonLink>
                : <ButtonLink href="/governance/moc" variant="primary">Open MoC queue</ButtonLink>}
            </>
          ) : visibleTo(RESOLVE_ROLES, role) ? (
            <>
              {changeRejected && (
                <p className="text-caption text-muted">
                  The change in{" "}
                  <Link href={`/governance/moc/${encodeURIComponent(mocId)}`} className="tabular text-link hover:underline">{mocId}</Link>
                  {" "}was rejected. Close the conflict to record that {stands}.
                </p>
              )}
              <label className="flex flex-col gap-1 text-caption">
                <span className="font-semibold text-ink">Resolution note</span>
                <textarea value={note} onChange={(e) => setNote(e.target.value)} rows={3} placeholder="Optional" className="rounded-lg border border-line bg-surface px-2.5 py-2 text-body" />
              </label>
              <Button variant="primary" onClick={resolve} disabled={busy}>{busy ? "Resolving…" : changeRejected ? "Close the conflict" : `Keep ${winningLabel(c)}`}</Button>
              {!changeRejected && <p className="text-label text-muted">The higher-authority source stands; the decision is recorded in the audit trail.</p>}
              {error && <p role="alert" className="text-caption text-danger">{error}</p>}
            </>
          ) : (
            <p className="text-caption text-muted">Resolving conflicts requires the engineer, reliability or admin role.</p>
          )}
        </aside>
      </div>
    </div>
  );
}
