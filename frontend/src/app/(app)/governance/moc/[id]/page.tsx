"use client";

// MoC detail: the two sources (or the old and new document), the drafted change, engineer sign-off,
// and what relies on the document being changed.
import Link from "next/link";
import { useEffect, useState } from "react";
import { useParams } from "next/navigation";
import type { MocItem } from "@/lib/types";
import { ApiError, getMoc, approveMoc, rejectMoc } from "@/lib/api";
import { capitalize, plainError, relativeTime } from "@/lib/utils";
import { Button, ButtonLink, Modal, NotFoundState, PageHeader, StatusBadge, BackLink } from "@/components/ui";
import { Panel } from "@/components/ui-card";
import { useIsDemo, useRole, visibleTo } from "@/components/use-role";
import { RouteSkeleton } from "@/components/route-skeleton";
import { BlastRadiusPanel } from "@/components/lazy";
import { SourceCard } from "../../_components/source-card";
import { MOC_STATUS } from "../../_components/moc-status";
import { DraftedChange } from "./_components/drafted-change";


const back = (
  <BackLink href="/governance/moc">MoC queue</BackLink>
);

export default function MocDetailPage() {
  const { id } = useParams<{ id: string }>();
  const role = useRole();
  // Mirrors require_role("engineer", "admin") on POST /governance/moc/{id}/approve.
  const canDecide = visibleTo(["engineer", "admin"], role);
  const isDemo = useIsDemo();
  const [moc, setMoc] = useState<MocItem | null>(null);
  const [loadFailed, setLoadFailed] = useState<"missing" | "error" | null>(null);
  const [reload, setReload] = useState(0);
  const [busy, setBusy] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [rejecting, setRejecting] = useState(false);
  const [note, setNote] = useState("");
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    getMoc(id).then(({ data }) => {
      if (!alive) return;
      // Live-only: no fixture stand-in for a real MoC case.
      if (!data) { setLoadFailed("missing"); return; }
      setLoadFailed(null);
      setMoc(data);
    }).catch((e) => { if (alive) setLoadFailed(e instanceof ApiError && e.status === 404 ? "missing" : "error"); });
    return () => { alive = false; };
  }, [id, reload]);

  async function handleApprove() {
    if (!moc) return;
    setConfirming(false);
    setBusy(true);
    setError(null);
    try {
      await approveMoc(moc.moc_id, note || undefined);
      setMoc({ ...moc, status: "approved" });
    } catch (e) {
      setError(`Approval failed. ${e instanceof Error ? plainError(e) : ""}`.trim());
    } finally {
      setBusy(false);
    }
  }

  async function handleReject(e: React.FormEvent) {
    e.preventDefault();
    if (!moc) return;
    setBusy(true);
    setError(null);
    try {
      await rejectMoc(moc.moc_id, reason.trim());
      setMoc({
        ...moc, status: "rejected",
        decision: { by: "you", at: new Date().toISOString(), reason: reason.trim(), withdrawn: Boolean(moc.requested_by_me) },
      });
    } catch (e) {
      setError(`Rejection failed. ${e instanceof Error ? plainError(e) : ""}`.trim());
    } finally {
      setRejecting(false);
      setBusy(false);
    }
  }

  if (loadFailed) {
    return (
      <div className="mx-auto max-w-[1400px]">
        {back}
        {loadFailed === "missing" ? (
          <div className="mt-6"><NotFoundState as="h1" what="MoC case" id={id} back={{ label: "Back to the MoC queue", href: "/governance/moc" }} /></div>
        ) : (
          <div className="mt-6 rounded-xl border border-line bg-surface p-8 text-center">
              <p className="text-body font-medium text-ink">Couldn&apos;t load this MoC case.</p>
              <p className="mt-1 text-caption text-muted">Live data is unavailable.</p>
              <Button className="mt-4" onClick={() => { setLoadFailed(null); setReload((r) => r + 1); }}>Retry</Button>
          </div>
        )}
      </div>
    );
  }

  if (!moc) {
    return (
      <RouteSkeleton />
    );
  }

  // Backend lifecycle is draft → pending_approval → approved | rejected.
  const isPending = moc.status !== "approved" && moc.status !== "rejected";
  // The person who asked for a change may take it back but not approve it; the shared demo login may do both.
  const mine = Boolean(moc.requested_by_me);
  const canApprove = canDecide && (!mine || isDemo);
  const canReject = canDecide || mine;
  const rejectLabel = mine && !isDemo ? "Withdraw" : "Reject";
  const status = MOC_STATUS[moc.status] ?? { tone: "caution" as const, label: capitalize(moc.status) };
  const subject = moc.parameter ? capitalize(moc.parameter.replace(/_/g, " ")) : moc.description;
  const supersession = moc.kind === "supersession";
  const hasSources = Boolean(moc.source_a?.document_id || moc.source_a?.value || moc.source_b?.document_id || moc.source_b?.value);

  return (
    <div data-testid="moc-case-workspace" className="mx-auto max-w-[1400px]">
      {back}

      <PageHeader
        compact
        card
        className="mt-4"
        title={<span className="tabular">{moc.moc_id}</span>}
        lede={
          <>
            {supersession ? "Document supersession" : "Change"} on{" "}
            {moc.asset_id
              ? <Link href={`/assets/${encodeURIComponent(moc.asset_id)}`} className="font-semibold text-link hover:underline">{moc.asset_id}</Link>
              : "no asset"}
            {subject ? <>: <span className="font-medium">{subject}</span></> : null}
            {", raised "}{relativeTime(moc.created_at)}
          </>
        }
        actions={<StatusBadge tone={status.tone}>{status.label}</StatusBadge>}
      />

      <div data-testid="moc-case-layout" className="mt-5 grid items-start gap-4 lg:grid-cols-[minmax(0,1fr)_320px]">
        <div data-testid="moc-evidence" className="min-w-0 space-y-4">
          {hasSources && (
            <Panel title={supersession ? "Documents" : "Conflicting sources"}>
              <div className="grid divide-y divide-line sm:grid-cols-2 sm:divide-x sm:divide-y-0">
                <SourceCard label={supersession ? "Old document" : "Source A"} source={moc.source_a ?? {}} authority={moc.authority_a} />
                <SourceCard label={supersession ? "New document" : "Source B"} source={moc.source_b ?? {}} authority={moc.authority_b} />
              </div>
            </Panel>
          )}

          {/* The case as recorded when the MoC was opened */}
          {moc.draft_content && (
            <Panel title="Case summary">
              <p className="p-4 text-body leading-relaxed text-ink sm:px-5">{moc.draft_content}</p>
            </Panel>
          )}

          <DraftedChange mocId={moc.moc_id} draft={moc.draft} generatedAt={moc.draft_generated_at} canDraft={isPending} />

          {moc.blast_document_id && <BlastRadiusPanel documentId={moc.blast_document_id} />}
        </div>

        <aside data-testid="moc-decision" className="space-y-3 lg:sticky lg:top-6">
          {isPending ? (
            <section className="rounded-xl border border-[color-mix(in_srgb,var(--caution)_30%,var(--line))] bg-[color-mix(in_srgb,var(--caution)_6%,var(--surface))] p-4 shadow-sm">
              <h2 className="text-xs font-bold uppercase tracking-[0.1em] text-muted">Engineer sign-off</h2>
              {canApprove ? (
                <>
                  <p className="mt-2 text-caption text-muted">
                    Approving closes the validity window of the old value and clears the downstream warning banners.
                    It cannot be undone, and it is logged.
                  </p>
                  <div className="mt-3 flex flex-col gap-2.5">
                    <input
                      value={note}
                      onChange={(e) => setNote(e.target.value)}
                      placeholder="Engineer note (optional)"
                      aria-label="Engineer note"
                      className="h-9 rounded-lg border border-line bg-surface px-3 text-caption outline-none focus:border-accent"
                    />
                    {error && <p role="alert" className="text-caption text-danger">{error}</p>}
                    <Button variant="primary" onClick={() => setConfirming(true)} disabled={busy} className="text-caption">
                      {busy ? "Saving…" : "Approve MoC"}
                    </Button>
                    <Button onClick={() => setRejecting(true)} disabled={busy} className="border border-line text-caption">{rejectLabel}</Button>
                  </div>
                </>
              ) : (
                <>
                  <p className="mt-2 text-caption text-muted">
                    {canDecide ? "You asked for this change, so someone else has to approve it." : "Approving a change needs the engineer or admin role."}
                  </p>
                  {error && <p role="alert" className="mt-2 text-caption text-danger">{error}</p>}
                  {canReject && (
                    <Button onClick={() => setRejecting(true)} disabled={busy} className="mt-3 w-full border border-line text-caption">
                      {busy ? "Saving…" : rejectLabel}
                    </Button>
                  )}
                </>
              )}
            </section>
          ) : (
            <div className="rounded-xl border border-line bg-surface px-4 py-4 shadow-sm">
              <StatusBadge tone={status.tone}>{status.label}</StatusBadge>
              <p className="mt-2 text-caption text-muted">
                {moc.status === "approved" ? "The new value is canonical and downstream facts are cleared." : "The change was not made; the old value stands."}
              </p>
              {moc.decision && (
                <dl className="mt-3 space-y-2 border-t border-line pt-3 text-caption">
                  {moc.decision.reason && (
                    <div>
                      <dt className="font-semibold text-ink">{moc.status === "approved" ? "Note" : "Reason"}</dt>
                      <dd className="mt-0.5 whitespace-pre-wrap break-words text-ink">{moc.decision.reason}</dd>
                    </div>
                  )}
                  {moc.decision.at && (
                    <div>
                      <dt className="font-semibold text-ink">{moc.status === "approved" ? "Approved" : moc.decision.withdrawn ? "Withdrawn" : "Rejected"}</dt>
                      <dd className="mt-0.5 text-muted">{moc.decision.by ? `By ${moc.decision.by}, ` : ""}{relativeTime(moc.decision.at)}</dd>
                    </div>
                  )}
                </dl>
              )}
            </div>
          )}
          {moc.conflict_id && (
            <ButtonLink href={`/governance/conflicts/${encodeURIComponent(moc.conflict_id)}`} className="w-full">
              View conflict
            </ButtonLink>
          )}
        </aside>
      </div>

      {confirming && (
        <Modal title="Approve this change?" onClose={() => setConfirming(false)}>
          <div className="flex flex-col gap-3">
            <p className="text-caption text-muted">
              {moc.moc_id} on {moc.asset_id ?? "no asset"}. The old value&apos;s validity window closes and the change is logged. This cannot be undone.
            </p>
            <div className="flex items-center gap-2">
              <Button variant="primary" onClick={handleApprove}>Approve</Button>
              <Button variant="ghost" onClick={() => setConfirming(false)}>Cancel</Button>
            </div>
          </div>
        </Modal>
      )}

      {rejecting && (
        <Modal title={mine && !isDemo ? "Withdraw this change?" : "Reject this change?"} onClose={() => setRejecting(false)}>
          <form onSubmit={handleReject} className="flex flex-col gap-3">
            <p className="text-caption text-muted">
              The old value stands{moc.conflict_id ? " and the conflict goes back to open" : ""}. This cannot be undone, and it is logged with your reason.
            </p>
            <label className="flex flex-col gap-1 text-caption">
              <span className="font-semibold text-ink">Reason</span>
              <textarea
                value={reason}
                onChange={(e) => setReason(e.target.value)}
                required
                rows={3}
                maxLength={2000}
                className="resize-y rounded-lg border border-line bg-surface px-2.5 py-2 text-body outline-none focus:border-accent"
              />
            </label>
            <div className="flex items-center gap-2">
              <Button variant="danger" type="submit" disabled={busy || !reason.trim()}>{busy ? "Saving…" : `${rejectLabel} change`}</Button>
              <Button variant="ghost" type="button" onClick={() => setRejecting(false)}>Cancel</Button>
            </div>
          </form>
        </Modal>
      )}
    </div>
  );
}
