"use client";

// MoC detail: the two sources (or the old and new document), the drafted change, engineer sign-off,
// and what relies on the document being changed.
import Link from "next/link";
import { useEffect, useState } from "react";
import { useParams } from "next/navigation";
import type { MocItem } from "@/lib/types";
import { ApiError, getMoc, approveMoc } from "@/lib/api";
import { capitalize, plainError, relativeTime } from "@/lib/utils";
import { Button, ButtonLink, Modal, NotFoundState, PageHeader, StatusBadge, BackLink } from "@/components/ui";
import { Panel } from "@/components/ui-card";
import { useRole, visibleTo } from "@/components/use-role";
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
  const canApprove = visibleTo(["engineer", "admin"], role);
  const [moc, setMoc] = useState<MocItem | null>(null);
  const [loadFailed, setLoadFailed] = useState<"missing" | "error" | null>(null);
  const [reload, setReload] = useState(0);
  const [busy, setBusy] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [note, setNote] = useState("");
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
                      {busy ? "Approving…" : "Approve MoC"}
                    </Button>
                  </div>
                </>
              ) : (
                <p className="mt-2 text-caption text-muted">Approving a change needs the engineer or admin role.</p>
              )}
            </section>
          ) : (
            <div className="rounded-xl border border-line bg-surface px-4 py-4 shadow-sm">
              <StatusBadge tone={status.tone}>{status.label}</StatusBadge>
              <p className="mt-2 text-caption text-muted">
                {moc.status === "approved" ? "The new value is canonical and downstream facts are cleared." : "The change was not made; the old value stands."}
              </p>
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
    </div>
  );
}
