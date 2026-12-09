"use client";

// Conflict detail — both sources side by side with their authority, the SLA clock, the blast radius
// of the older source, and the decision: resolve (administrative) or route to MoC (engineering).
import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";
import { BlastRadiusPanel } from "@/components/lazy";
import { Button, ButtonLink, NotFoundState, PageHeader, StatusBadge, statusTone } from "@/components/ui";
import { RESOLVE_ROLES, useRole, visibleTo } from "@/components/use-role";
import { getConflictDetail, getMocList, resolveConflict } from "@/lib/api";
import { useFetch } from "@/lib/use-fetch";
import { capitalize, nowMs, relativeTime, slaCountdown, triggerLabel } from "@/lib/utils";
import { SourceCard } from "../../_components/source-card";
import { SEV_TONE, winningLabel } from "../_components/columns";

import { Icon } from "@/components/icon";
import { CardSkeleton } from "@/components/skeleton";

export default function ConflictDetailPage() {
  const { id } = useParams<{ id: string }>();
  const state = useFetch(() => getConflictDetail(id), [id]);
  const role = useRole();
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [resolved, setResolved] = useState<{ at: string } | null>(null);
  // An engineering conflict opens its own MoC rather than the whole queue.
  const mocs = useFetch(() => getMocList(), []);
  const [error, setError] = useState<string | null>(null);

  const back = (
    <Link href="/governance/conflicts" className="inline-flex items-center gap-1.5 text-body text-muted hover:text-ink">
      <Icon name="caret-left" size={15} />
      Conflicts
    </Link>
  );

  if (state.status === "loading") {
    return <div className="mx-auto max-w-[1400px]">{back}<CardSkeleton className="mt-6" lines={6} label="Loading the conflict" /></div>;
  }
  if (state.status === "error") {
    const missing = /\b404\b|not found/i.test(state.error.message);
    return (
      <div className="mx-auto max-w-[1400px]">
        {back}
        {missing ? (
          <div className="mt-6"><NotFoundState as="h1" what="conflict" id={id} back={{ label: "Back to conflicts", href: "/governance/conflicts" }} /></div>
        ) : (
          <section role="alert" className="mt-6 rounded-xl border border-line bg-surface p-8 text-center">
            <p className="text-body font-medium text-ink">Couldn&apos;t load this conflict.</p>
              <p className="mt-1 text-caption text-muted">{state.error.message}</p>
              <Button className="mt-4" onClick={state.retry}>Retry</Button>
          </section>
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
  const mocId = mocs.status === "live" ? mocs.data.items.find((m) => m.conflict_id === c.conflict_id)?.moc_id : undefined;

  async function resolve() {
    setBusy(true);
    setError(null);
    try {
      await resolveConflict(c.conflict_id, { decision: "accept_higher_authority", note: note.trim() || undefined });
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
      <div className="mt-4 flex flex-wrap items-center gap-2">
        <StatusBadge tone={c.track === "engineering" ? "danger" : "info"}>{capitalize(c.track)} track</StatusBadge>
        <StatusBadge tone={SEV_TONE[c.severity] ?? "neutral"}>{capitalize(c.severity)}</StatusBadge>
        <StatusBadge tone={statusTone(status)}>{status === "pending_moc" ? "Pending MoC" : capitalize(status)}</StatusBadge>
      </div>
      <PageHeader
        compact
        className="mt-1"
        title={triggerLabel(c.parameter)}
        lede={<>
          {c.asset_id ? <Link href={`/assets/${encodeURIComponent(c.asset_id)}`} className="tabular font-semibold text-accent hover:underline">{c.asset_id}</Link> : "No asset"}
          {", raised "}{relativeTime(c.created_at)}
          {sla && <>, <span className={`tabular font-semibold ${sla.tone}`}>{sla.label}</span></>}
        </>}
      />

      <div className="mt-5 grid items-start gap-5 lg:grid-cols-[minmax(0,1fr)_320px]">
        <main className="min-w-0 space-y-6">
          <section>
            <h2 className="text-xs font-bold uppercase tracking-[0.1em] text-muted">Conflicting sources</h2>
            <div className="mt-2.5 grid gap-3 sm:grid-cols-2">
              <SourceCard label="Source A" source={c.source_a ?? {}} authority={c.authority_a} />
              <SourceCard label="Source B" source={c.source_b ?? {}} authority={c.authority_b} />
            </div>
            <p className="mt-2 text-caption text-muted">Lower authority level wins by default; a human decides what becomes canonical.</p>
          </section>
          {c.source_a?.document_id
            ? <BlastRadiusPanel documentId={c.source_a.document_id} />
            : <p className="rounded-xl border border-line bg-surface p-4 text-caption text-muted">No source document recorded, so there is no blast radius to trace.</p>}
        </main>

        <aside className="space-y-3 rounded-xl border border-line bg-surface p-4 shadow-sm lg:sticky lg:top-6">
          <h2 className="text-sm font-semibold text-ink">Decision</h2>
          <p className="tabular break-all text-label text-muted">{c.conflict_id}</p>
          {status === "resolved" ? (
            <div role="status" className="space-y-1 text-caption">
              <p className="font-semibold text-verified">Resolved. {winningLabel(c)} stands.</p>
              {(resolvedBy || resolvedAt) && (
                <p className="text-muted">
                  {resolvedBy ? `By ${resolvedBy}` : "Decision recorded"}{resolvedAt ? `, ${relativeTime(resolvedAt)}` : ""}
                </p>
              )}
            </div>
          ) : c.track === "engineering" ? (
            <>
              <p className="text-caption text-muted">Engineering-track conflicts close only through Management of Change sign-off.</p>
              {mocId
                ? <ButtonLink href={`/governance/moc/${encodeURIComponent(mocId)}`} variant="primary">Open the MoC</ButtonLink>
                : <ButtonLink href="/governance/moc" variant="primary">Open MoC queue</ButtonLink>}
            </>
          ) : visibleTo(RESOLVE_ROLES, role) ? (
            <>
              <label className="flex flex-col gap-1 text-caption">
                <span className="font-semibold text-ink">Resolution note</span>
                <textarea value={note} onChange={(e) => setNote(e.target.value)} rows={3} placeholder="Optional" className="rounded-lg border border-line bg-surface px-2.5 py-2 text-body" />
              </label>
              <Button variant="primary" onClick={resolve} disabled={busy}>{busy ? "Resolving…" : `Keep ${winningLabel(c)}`}</Button>
              <p className="text-label text-muted">The higher-authority source stands; the decision is recorded in the audit trail.</p>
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
