// Brief detail — full brief view with provenance, PTW countersignature, ack and feedback flows.
"use client";

import { useState } from "react";
import type { Brief } from "@/lib/types";
import { plainError, priorityMeta, relativeTime, triggerLabel } from "@/lib/utils";
import { label } from "@/lib/labels";
import { ackBrief, countersignBrief, getElicitationQuestions, sendBriefFeedback } from "@/lib/api";
import { useFetch } from "@/lib/use-fetch";
import { useOnline } from "./use-online";
import { PROMOTE_ROLES, routeAllowed, useMe, visibleTo } from "./use-role";
import { AuthorityBadge, BackLink, Button, ButtonLink, choiceClass, EvidenceLineage, PageHeader, SourceChip, StatusBadge } from "./ui";
import { RouteLink } from "./route-link";

import { Icon } from "@/components/icon";
import { BriefBody } from "./brief-body";
import { ViewFileLink } from "./view-file-link";
import { Panel } from "@/components/ui-card";
type FeedbackRating = "accurate" | "missing_context" | "incorrect";
type AckStep = "idle" | "step1_done" | "complete";
const RATING_LABEL: Record<FeedbackRating, string> = { accurate: "Accurate", missing_context: "Missing context", incorrect: "Incorrect" };

export function BriefDetail({ brief, saved = false }: { brief: Brief; /** The copy kept on this device: nothing can be signed on it. */ saved?: boolean }) {
  // A signature is checked and dated by the server, so it is never kept for later like a note.
  const canSign = useOnline() && !saved;
  const p = priorityMeta(brief.priority);
  const isPtw = brief.requires_countersignature;
  const me = useMe();

  // Server truth, not local step state: a PTW brief's two signatures are made by two different
  // people in two different sessions, so step 2 has to be driven by what the backend recorded.
  const ackedBy = brief.acknowledged_by ?? null;
  const counterBy = brief.countersigned_by ?? null;
  const canCountersign =
    isPtw &&
    !!ackedBy &&
    !counterBy &&
    !brief.replaced_by &&
    !!me &&
    // Same rule as the API: reliability or admin, and the demo account on showcase permits
    // (the API fences its write). The UI used to hide the button from demo alone.
    visibleTo(PROMOTE_ROLES, me.role) &&
    me.user_id !== ackedBy;
  // Only the brief's addressee can give the first signature, and the API decides who that is
  // (`can_ack`, from the same recipient list that scopes /ack). Staff may still open someone else's
  // PTW brief to countersign it.
  const isRecipient = !!brief.can_ack;
  const isFrozen = brief.frozen || brief.delivery_frozen;
  // Unverified input the brief rests on: cited quarantine sources, or the engine's own flags
  // (a brief can draw on quarantined items without citing them as a source).
  const quarantineCount = Math.max(brief.sources.filter((s) => s.is_quarantine).length, brief.quarantine_flags?.length ?? 0);
  const hasLowConfidence = quarantineCount > 0;

  const [ackStep, setAckStep] = useState<AckStep>("idle");
  const [engineerSig, setEngineerSig] = useState("");
  const [ackBusy, setAckBusy] = useState(false);
  const [ackError, setAckError] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<FeedbackRating | null>(null);
  const [feedbackSent, setFeedbackSent] = useState(false);
  const [feedbackBusy, setFeedbackBusy] = useState(false);
  const [feedbackError, setFeedbackError] = useState<string | null>(null);

  /** Signature 1 — the issuing authority. Always hits the API, for PTW briefs too: the
   *  engineer's acknowledgment is what the countersignature is later checked against. */
  async function ackStep1() {
    if (engineerSig.trim().length < 2 || ackBusy) return;
    setAckBusy(true);
    setAckError(null);
    try {
      await ackBrief(brief.brief_id, { signature: engineerSig });
      // PTW is not delivered on one signature — it now waits for a second authority.
      setAckStep(isPtw ? "step1_done" : "complete");
    } catch (e) {
      setAckError(`Not acknowledged. ${plainError(e as Error)}`);
    } finally {
      setAckBusy(false);
    }
  }

  /** Signature 2 — a different authenticated person holding reliability/admin. Identity comes
   *  from the session, never a typed name, which is what makes the audit trail meaningful. */
  async function ackStep2() {
    if (ackBusy || !canCountersign) return;
    setAckBusy(true);
    setAckError(null);
    try {
      await countersignBrief(brief.brief_id);
      setAckStep("complete");
    } catch (e) {
      setAckError(`Not countersigned, so the permit is not delivered yet. ${plainError(e as Error)}`);
    } finally {
      setAckBusy(false);
    }
  }

  async function rate(r: FeedbackRating) {
    setFeedback(r);
    setFeedbackError(null);
    setFeedbackBusy(true);
    try {
      await sendBriefFeedback(brief.brief_id, r);
      setFeedbackSent(true);
    } catch {
      setFeedback(null);
      setFeedbackError("Feedback failed to send. Try again.");
    } finally {
      setFeedbackBusy(false);
    }
  }

  // Complete on server truth as well as local state, so reopening a signed brief in a fresh
  // session shows it signed. PTW needs both signatures; everything else needs one.
  const isComplete =
    ackStep === "complete" || (isPtw ? !!counterBy : !!brief.acknowledged_at);
  // PTW awaiting its second signature — the state the old UI could never leave.
  const awaitingCountersign = isPtw && !!ackedBy && !counterBy && !isComplete;

  // Who signed, from the record. The viewer's own identity is used only for a signature they gave
  // in this session, before the record reloads: it used to fill every gap, so a closed permit read
  // "acknowledged by demo@…, countersigned by demo@…" to whoever opened it.
  const myName = me ? me.email || me.user_id : null;
  const ackName = brief.acknowledged_by_name
    ?? ((ackStep === "step1_done" || (ackStep === "complete" && !isPtw)) ? myName : null)
    ?? "the recipient";
  const counterName = brief.countersigned_by_name ?? (ackStep === "complete" && isPtw ? myName : null) ?? "the second authority";

  return (
    <div data-testid="brief-detail-workspace" className="mx-auto max-w-[1400px]">
      <BackLink href="/briefs">Briefs</BackLink>

      <PageHeader
        compact
        card
        className="mt-4"
        title={brief.headline}
        lede={<>{!isPtw && `${triggerLabel(brief.trigger_event_type)}, `}{relativeTime(brief.delivered_at)}</>}
        actions={isFrozen ? (
          <StatusBadge tone="info">Frozen</StatusBadge>
        ) : (
          // One permit badge (it was also the trigger label and a second badge below the title),
          // red only while a signature is still owed.
          <StatusBadge tone={isPtw && !counterBy ? "danger" : p.tone}>
            {isPtw ? (
              <span title="Permit to work: a second person must countersign before the job starts">
                {counterBy ? "Permit to work, signed off" : "Permit to work, two signatures required"}
              </span>
            ) : p.label}
          </StatusBadge>
        )}
      />

      {brief.replaced_by && (
        <div className="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[color-mix(in_srgb,var(--caution)_35%,var(--line))] bg-[color-mix(in_srgb,var(--caution)_8%,var(--surface))] p-4">
          <p className="text-body text-ink">
            <span className="font-semibold text-caution">This permit was changed.</span>{" "}
            {isComplete ? "The signatures below are for the permit as it was." : "This brief can no longer be signed. Read and sign the newer one."}
          </p>
          <ButtonLink href={`/briefs/${brief.replaced_by}`} variant="primary">Open the newer brief</ButtonLink>
        </div>
      )}

      {/* Frozen state explanation */}
      {isFrozen && (
        <div className="mt-4 rounded-xl border border-[color-mix(in_srgb,var(--info)_30%,var(--line))] bg-[color-mix(in_srgb,var(--info)_7%,var(--surface))] p-4">
          <p className="text-body font-semibold text-info">Delivery frozen</p>
          <p className="mt-1 text-caption text-muted">
            {brief.freeze_reason ?? "A physical deviation flag is pending resolution."}
            {" "}Briefs for this asset are held until an engineer resolves the flag.
          </p>
        </div>
      )}

      {/* Unverified field input warning */}
      {hasLowConfidence && (
        <div className="mt-4 rounded-xl border border-[color-mix(in_srgb,var(--caution)_35%,var(--line))] bg-[color-mix(in_srgb,var(--caution)_8%,var(--surface))] p-3">
          <p className="text-caption font-semibold text-caution">
            Draws on unverified field input: {quarantineCount} item{quarantineCount !== 1 ? "s" : ""} not reviewed by engineering authority
          </p>
        </div>
      )}

      <div data-testid="brief-detail-layout" className="mt-5 grid items-start gap-5 lg:grid-cols-[minmax(0,1fr)_340px]">
        <article data-testid="brief-content" className="min-w-0 space-y-5">
      <BriefBody body={brief.body} />

      {brief.warnings.length > 0 && (
        <div className="rounded-xl border border-[color-mix(in_srgb,var(--caution)_35%,var(--line))] bg-[color-mix(in_srgb,var(--caution)_9%,var(--surface))] p-4 sm:px-5">
          <p className="text-label font-bold uppercase tracking-[0.1em] text-caution">Warnings</p>
          <ul className="mt-2 space-y-1.5">
            {/* Repeats are dropped: one parameter used to be listed three times (and broke React keys). */}
            {/* Briefs stored before the engine wrote readable warnings carry bare keys
                ("max_operating_pressure"); those read through label(). */}
            {[...new Set(brief.warnings)].map((w) => (
              <li key={w} className="flex gap-2 text-body text-ink">
                <span className="mt-2 size-1.5 shrink-0 bg-caution" aria-hidden="true" />
                {/^[a-z0-9]+(?:_[a-z0-9]+)+$/.test(w) ? label(w) : w}
              </li>
            ))}
          </ul>
        </div>
      )}

      {brief.action_items.length > 0 && (
        <Panel title={isPtw ? "Isolation sequence" : "What to do"}>
          {/* Numbered, not ticked: a check icon read as "already done" on steps nobody had done. */}
          <ol className="divide-y divide-line">
            {brief.action_items.map((a, i) => (
              <li key={`${i}-${a}`} className="flex items-start gap-2.5 px-4 py-3 text-body sm:px-5">
                <span className="tabular mt-px w-5 shrink-0 text-label font-semibold text-muted" aria-hidden="true">{i + 1}.</span>
                {a}
              </li>
            ))}
          </ol>
        </Panel>
      )}

        </article>

        <aside data-testid="brief-context" className="min-w-0 space-y-5">
      {/* Sign-off first: it sat below every evidence card, several screens down on a phone. */}
      {/* PTW dual sign-off or standard ack */}
      <>
      {/* Not sticky: pinned, it slid over the evidence cards below it as the page scrolled. */}
      <section data-testid="brief-acknowledgment" className="rounded-xl border border-line bg-surface p-5 shadow-sm" aria-label="Acknowledgment">
        {isComplete ? (
          <div className="space-y-2">
            <div className="flex items-start gap-2 text-body font-semibold text-verified">
              <Icon name="check" className="mt-0.5 size-4 shrink-0" />
              <span>
                {isPtw
                  ? `Permit signed off: acknowledged by ${ackName}, countersigned by ${counterName}`
                  : `Acknowledged by ${ackName}`}
              </span>
            </div>
            <p className="text-caption text-muted">
              {isPtw ? "Both identities and times are logged in the audit trail." : "The identity and time are logged in the audit trail."}
            </p>
          </div>
        ) : awaitingCountersign || (isPtw && ackStep === "step1_done") ? (
          /* Signature 2 — a second, distinct authority. Identity comes from their session. */
          <div data-testid="brief-countersign">
            <p className="text-body font-semibold">Step 2 of 2: countersignature</p>
            <p className="mt-1 text-caption text-muted">
              Acknowledged by <span className="font-medium text-ink">{ackName}</span>. A
              second authority must confirm the isolation strategy before this permit is delivered.
            </p>
            {canCountersign ? (
              <>
                <div className="mt-3 flex flex-wrap items-center gap-2">
                  <Button variant="primary" onClick={ackStep2} disabled={ackBusy || !canSign}>
                    {ackBusy ? "Saving…" : canSign ? "Countersign permit" : "Connect to countersign"}
                  </Button>
                  {/* Identity, not a raw uuid in the button label. */}
                  <span className="text-caption text-muted">
                    Signed as <span className="font-medium text-ink">{me!.email || me!.user_id}</span>, your session identity.
                  </span>
                </div>
                {ackError && <p role="alert" className="mt-2 text-caption text-danger">{ackError}</p>}
              </>
            ) : (
              <p className="mt-3 rounded-lg border border-line bg-surface-2 px-3 py-2 text-caption text-muted">
                {brief.replaced_by
                  ? "Nobody can sign this brief any more, because the permit was changed."
                  : me && me.user_id === ackedBy
                  ? "You acknowledged this brief. The countersignature has to come from someone else: that is the point of two signatures."
                  : "Waiting on a reliability engineer or administrator to countersign. No one can give both signatures."}
              </p>
            )}
          </div>
        ) : (
          /* Step 1 (or single-step for non-PTW) */
          <div>
            {isRecipient && (
              <p className="text-caption text-muted">
                {isPtw
                  ? "Step 1 of 2: the recipient acknowledges the brief content and isolation strategy."
                  : "Acknowledge receipt. It is signed with your account and logged with the evidence lineage."}
              </p>
            )}
            {isRecipient ? (
              <input
                value={engineerSig}
                onChange={(e) => setEngineerSig(e.target.value)}
                placeholder={isPtw ? "Issuing engineer: type your name" : "Type your name to sign"}
                className="mt-3 min-h-9 w-full rounded-lg border border-line bg-surface px-3 text-body outline-none focus-visible:border-accent"
                aria-label="Engineer signature"
              />
            ) : (
              // Plain text: in a card holding nothing else, a bordered note was a box inside a box.
              <p className="text-caption text-muted">
                {brief.replaced_by
                  ? "Nobody can sign this brief any more, because the permit was changed."
                  : me?.role === "compliance"
                  ? "Read-only: the compliance role reviews briefs but does not sign them."
                  : "Waiting on the brief's recipient to acknowledge it. The first signature can only come from the person it was issued to."}
              </p>
            )}
            <div className="mt-3 flex flex-wrap items-center gap-3">
              {isRecipient && (
                // Primary, like the countersignature: a red signature button read as a destructive one.
                <Button
                  variant="primary"
                  onClick={ackStep1}
                  disabled={engineerSig.trim().length < 2 || ackBusy || !canSign}
                >
                  {ackBusy ? "Saving…" : !canSign ? "Connect to acknowledge" : isPtw ? "Acknowledge (step 1 of 2)" : "Acknowledge"}
                </Button>
              )}

              {/* Phase 2 feedback chips, on their own row (the 340 px aside wrapped "Missing context").
                  Not for the compliance auditor: read-only, the API refuses it. */}
              {me?.role !== "compliance" && (
              <div className="flex w-full flex-wrap items-center gap-1.5">
                <span className="w-full text-caption text-muted">Was this brief right?</span>
                {(["accurate", "missing_context", "incorrect"] as FeedbackRating[]).map((r) => (
                  <button
                    key={r}
                    onClick={() => { if (!feedbackSent && !feedbackBusy) void rate(r); }}
                    disabled={feedbackSent || feedbackBusy}
                    className={`min-h-11 whitespace-nowrap rounded-md border px-2.5 py-1 text-label font-medium transition-colors disabled:cursor-default sm:min-h-8 ${choiceClass(feedback === r)}`}
                  >
                    {RATING_LABEL[r]}
                  </button>
                ))}
              </div>
              )}
            </div>
            {ackError && <p role="alert" className="mt-2 text-caption text-danger">{ackError}</p>}
            {feedbackSent && (
              <p className="mt-2 text-caption text-muted">
                Thanks, feedback recorded{feedback === "incorrect" ? "; source confidence recheck queued." : "."}
              </p>
            )}
            {feedbackError && <p className="mt-2 text-caption text-danger">{feedbackError}</p>}
          </div>
        )}
      </section>
      </>

      {brief.work_order_id && <FromThisJob workOrderId={brief.work_order_id} />}

      {/* Evidence */}
      <Panel title="Evidence">
        {/* A brief built from plant events cites no document: say so rather than an empty heading. */}
        {brief.sources.length === 0 && <p className="px-4 py-3.5 text-caption text-muted sm:px-5">From plant events, no source document.</p>}
        <div className="divide-y divide-line">
          {/* One document can back several sources (distinct chunks), so the id alone is not a unique key. */}
          {brief.sources.map((s, i) => (
            <article key={`${s.document_id}-${i}`} className="p-4 sm:px-5">
              {/* Title on its own line and the badges below it, so cards line up whatever the title's length. */}
              <p className="text-body font-semibold [overflow-wrap:anywhere]">{s.title}</p>
              <div className="mt-1.5 flex flex-wrap items-center gap-2">
                <AuthorityBadge level={s.authority_level} />
                {s.is_quarantine && (
                  <StatusBadge tone="caution">Unverified field input, not reviewed by engineering</StatusBadge>
                )}
              </div>
              <p className="mt-2 text-body leading-relaxed text-muted">{s.relevant_excerpt}</p>
              <div className="mt-2.5 flex flex-wrap items-center gap-2">
                {/* The chip opens the document for a role that can; for others it stays a label. */}
                <RouteLink
                  href={`/documents/${encodeURIComponent(s.document_id)}`}
                  className="max-w-full"
                  fallback={<SourceChip quarantine={s.is_quarantine}>{s.document_id}</SourceChip>}
                >
                  <SourceChip quarantine={s.is_quarantine}>{s.document_id}</SourceChip>
                </RouteLink>
                {s.vault_url && <ViewFileLink documentId={s.document_id} />}
              </div>
            </article>
          ))}
        </div>
      </Panel>

      {/* Safety refusal — if all sources are quarantine + no verified evidence */}
      {/* Evidence lineage */}
      <div>
        <EvidenceLineage sources={brief.sources} />
      </div>

        </aside>
      </div>
    </div>
  );
}

/** The field worker's way into the job's micro-interview and voice note: those pages were linked only
 *  from the event page, which is staff-only, so the person who did the job could not reach them. */
function FromThisJob({ workOrderId }: { workOrderId: string }) {
  const me = useMe();
  // Gate before the fetch: the compliance auditor cannot open /field, and asking for the job's
  // questions on its behalf was a request the API refuses.
  if (!me || !routeAllowed("/field", me.role)) return null;
  return <JobCapture workOrderId={workOrderId} />;
}

function JobCapture({ workOrderId }: { workOrderId: string }) {
  const interview = useFetch(() => getElicitationQuestions(workOrderId), [workOrderId], "interview");
  const id = encodeURIComponent(workOrderId);
  const open = interview.status === "live" && interview.data?.status !== "completed" && (interview.data?.questions.length ?? 0) > 0;
  return (
    <Panel title="From this job" aria-label="From this job" data-testid="brief-job-capture">
      <div className="p-4 sm:px-5">
      <p className="text-caption text-muted">
        Work order <span className="tabular break-all text-ink">{workOrderId}</span>. Record what you saw so it stays with the plant.
      </p>
      <div className="mt-3 flex flex-wrap gap-2">
        {open && <ButtonLink variant="primary" href={`/field/elicitation/${id}`}>Answer the job questions</ButtonLink>}
        <ButtonLink href={`/field/voice/${id}`}>Record a voice note</ButtonLink>
      </div>
      </div>
    </Panel>
  );
}
