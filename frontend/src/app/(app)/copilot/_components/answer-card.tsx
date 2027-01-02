"use client";

import { useState } from "react";
import { submitAnswerFeedback } from "@/lib/api";
import { label } from "@/lib/labels";
import { ViewFileLink } from "@/components/view-file-link";
import { META_MODEL, disputedValues, insteadOf, type CopilotAnswer } from "@/lib/copilot";
import { AuthorityBadge, ConfidenceMeter, RefusalCard, SourceChip, StatusBadge, ErrorState, RetryButton, choiceClass } from "@/components/ui";
import { cn, isFieldNote, providerName } from "@/lib/utils";

import { Icon } from "@/components/icon";
import { Spinner } from "@/components/skeleton";

// Phase 1 = retrieval only (no synthesized prose); 2+ = full synthesis.
const PHASE = process.env.NEXT_PUBLIC_KAIROS_PHASE ?? "3";
export const SYNTHESIS_ENABLED = PHASE !== "1";

const SECTION_MARKERS = ["CONFIDENCE:", "UNCERTAINTY:", "SOURCES_USED:"];

/** Streamed text with the model's section scaffolding removed, for display while synthesis runs.
 *  The provider streams its raw `ANSWER: … CONFIDENCE: … SOURCES_USED: …` contract; the final
 *  answer is parsed server-side, so this only keeps markers — including one still half-arrived at
 *  the end of a chunk — from flashing on screen. Nothing after the first section marker is shown. */
export function provisionalText(raw: string): string {
  if ("ANSWER:".startsWith(raw.trim().toUpperCase())) return "";
  let body = raw.replace(/^\s*ANSWER:\s*/i, "");
  const cut = SECTION_MARKERS.map((m) => body.indexOf(m)).filter((i) => i >= 0);
  if (cut.length) body = body.slice(0, Math.min(...cut));
  const tail = body.match(/\s([A-Z_]{1,13}:?)$/);
  if (tail && SECTION_MARKERS.some((m) => m.startsWith(tail[1]))) body = body.slice(0, tail.index);
  return body.trimEnd();
}

export function Thinking({ reason }: { reason?: string | null } = {}) {
  return (
    <div className="flex items-center gap-2 text-body text-muted">
      <Spinner className="size-4" />
      {reason ?? "Assembling evidence…"}
    </div>
  );
}

/** Retrieval or synthesis failed. Shown instead of an answer — the copilot never
 *  substitutes fixture content for governed evidence. */
/** No `onRetry` while another question is being answered: the button waits, as Send does. */
export function AnswerError({ message, onRetry }: { message: string; onRetry?: () => void }) {
  return (
    <ErrorState data-testid="copilot-answer-error" size="row" title="No governed answer available" error={message}>
      <RetryButton onClick={onRetry} disabled={!onRetry} />
    </ErrorState>
  );
}

const RATING_LABEL = { accurate: "Accurate", missing_context: "Missing context", incorrect: "Incorrect" } as const;

/** Leftover Markdown the prompt forbids: headings and bold markers read as stray characters in plain text. */
const plainAnswer = (text: string) => text.replace(/^#{1,6}\s+/gm, "").replace(/\*\*(.+?)\*\*/g, "$1");

const ACTION = "inline-flex min-h-11 items-center gap-1.5 whitespace-nowrap rounded-md border px-2.5 py-1 text-label font-medium transition-colors sm:min-h-8";

/** The answer as text to paste elsewhere, never without its warnings and the documents it rests on. */
export function answerAsText(data: CopilotAnswer): string {
  const low = data.confidence !== null && data.confidence < 0.7;
  return [
    ...(data.pending_moc?.length ? [disputedValues(data.pending_moc, "in this answer")] : []),
    ...(data.old_values ?? []).map((v) => `${v.title} is out of date: ${label(v.parameter)} on ${v.asset_id} ${insteadOf(v)}.`),
    ...(data.sources.some((s) => s.is_quarantine) ? ["Draws on unverified field input."] : []),
    ...(low ? [`Low confidence (${Math.round(data.confidence! * 100)}%). Verify against the sources before acting.`] : []),
    plainAnswer(data.answer ?? ""),
    ...(data.uncertainty ? [`Caveat: ${data.uncertainty}`] : []),
    ["Sources:", ...data.sources.map((s, i) => `${i + 1}. ${s.title && s.title !== s.document_id ? `${s.title} (${s.document_id})` : s.document_id}`)].join("\n"),
  ].join("\n\n");
}

function CopyAnswer({ data }: { data: CopilotAnswer }) {
  const [said, setSaid] = useState<"Copy" | "Copied" | "Not copied">("Copy");
  async function copy() {
    try {
      await navigator.clipboard.writeText(answerAsText(data));
      setSaid("Copied");
    } catch {
      setSaid("Not copied"); // the browser blocks the clipboard on an insecure page or without permission
    }
    setTimeout(() => setSaid("Copy"), 2000);
  }
  return (
    <button type="button" onClick={() => void copy()} className={cn(ACTION, choiceClass(false))}>
      <Icon name={said === "Copied" ? "check" : "copy"} className="size-3.5" />
      <span aria-live="polite">{said}</span>
    </button>
  );
}

export function Answer({ data, query = "", streaming, onRetry }: {
  data: CopilotAnswer;
  query?: string;
  /** Asks the same question again; offered when the answer service was at its limit. */
  onRetry?: () => void;
  /** Provisional text streamed so far. Rendered only while `data.is_synthesizing` — it has
   *  no sources or confidence yet and the safety gate may still refuse the whole answer. */
  streaming?: string;
}) {
  const [feedback, setFeedback] = useState<string | null>(null);
  const [feedbackFailed, setFeedbackFailed] = useState(false);
  // Collapsed by default — a multi-source answer used to dump every source card open,
  // pushing the confidence meter and feedback buttons below the fold.
  // Open for a refusal, whose card says to verify against the sources: hiding them there left
  // nothing to verify against and no AuthorityBadge in view.
  // Null until the reader clicks: a refusal arrives after this card is first drawn, with the stream.
  const [sourcesChoice, setSourcesChoice] = useState<boolean | null>(null);

  // Phase-2 trust loop. These buttons used to set local state only, so the rating the
  // architecture calls "direct input to outcome attribution and Layer 0" went nowhere.
  async function rate(rating: "accurate" | "missing_context" | "incorrect") {
    setFeedback(rating);
    setFeedbackFailed(false);
    const ok = await submitAnswerFeedback({ query, rating, model: data.model });
    if (!ok) {
      // Never claim a save that did not happen — clear the selection and say so.
      setFeedback(null);
      setFeedbackFailed(true);
    }
  }

  const pendingMoc = data.pending_moc ?? [];

  const hasQuarantine = data.sources.some((s) => s.is_quarantine);
  // Non-safety, non-refused, low confidence — show uncertainty block.
  // `null` must NOT count as low: it means the model reported no confidence, and the old
  // `confidence < 0.7` on a null-coerced-to-0 fired this warning on ~23% of perfectly good
  // answers. Unknown gets no badge at all — the footer says it is unreported instead.
  const confidence = data.confidence;
  // The UI's last line under the backend's safety gate, with the same rule: a safety-critical answer
  // needs confidence >= 0.7 or a source at authority 1 to 3. Anything else is a refusal, never hedged.
  const gateRefuses = !data.refused && !data.is_synthesizing && data.safety_critical && !!data.answer
    && !(confidence !== null && confidence >= 0.7) && !data.sources.some((s) => s.authority_level <= 3);
  const refused = data.refused || gateRefuses;
  const sourcesOpen = sourcesChoice ?? (refused || (data.safety_critical && !!data.answer && (confidence ?? 0) < 0.7));
  // No claim without provenance: an answer that came back with no sources is not shown as one.
  const unsourced = !refused && !data.is_synthesizing && !!data.answer && data.sources.length === 0;
  const uncertain = !refused && !unsourced && confidence !== null && confidence < 0.7;
  const confidencePct = confidence !== null ? Math.round(confidence * 100) : null;
  // A locally-answered meta question ("what can you do?"). It has no sources because it is
  // not retrieved knowledge, which would otherwise make it the one answer in the app without
  // provenance. Rendered as a labelled system reply so it cannot be read as a governed claim,
  // and without the feedback control — there is no retrieval quality to rate.
  const isMeta = data.model === META_MODEL;

  if (isMeta) {
    return (
      <div className="space-y-3">
        <div className="flex items-center gap-2">
          <StatusBadge tone="neutral">About Kairos</StatusBadge>
          <span className="text-caption text-muted">Not a knowledge answer, no sources cited</span>
        </div>
        <div className="space-y-2 text-subtitle leading-relaxed text-ink">
          {(data.answer ?? "").split("\n").map((line, i) =>
            line.trim() === "" ? null : (
              <p key={i} className={line.startsWith("**") ? "font-semibold text-ink" : "text-pretty"}>
                {line.replace(/\*\*/g, "")}
              </p>
            ),
          )}
        </div>
      </div>
    );
  }

  return (
    <div className="space-y-4">
      {/* Pending-MoC banner. Architecture Layer 7 / Flow C: while an engineering conflict is in
          the MoC queue the canonical graph is deliberately NOT updated, so this answer may be
          reporting a value that is under formal dispute. Rendered ABOVE the answer — after it,
          a technician has already read and acted on the number. */}
      {pendingMoc.length > 0 && (
        <div
          role="alert"
          data-testid="pending-moc-banner"
          className="rounded-lg border border-[color-mix(in_srgb,var(--caution)_45%,var(--line))] bg-[color-mix(in_srgb,var(--caution)_10%,var(--surface))] px-3 py-2.5 text-caption text-caution"
        >
          <p className="font-semibold">{disputedValues(pendingMoc, "in this answer")}</p>
          <ul className="mt-1.5 space-y-0.5">
            {pendingMoc.map((m) => (
              <li key={m.conflict_id}>
                {m.moc_id ? <span className="tabular">{m.moc_id}</span> : "MoC pending assignment"}: {label(m.parameter)} on <span className="tabular">{m.asset_id}</span>
                {m.moc_status ? ` (${label(m.moc_status)})` : ""}
              </li>
            ))}
          </ul>
        </div>
      )}

      {/* The change is decided, but a paper this answer rests on still prints the old value. Above the answer, like the banner above. */}
      {data.old_values && data.old_values.length > 0 && (
        <div role="alert" data-testid="old-values-banner" className="rounded-lg border border-[color-mix(in_srgb,var(--caution)_45%,var(--line))] bg-[color-mix(in_srgb,var(--caution)_10%,var(--surface))] px-3 py-2.5 text-caption text-caution">
          <p className="font-semibold">A source of this answer still gives a value that has been {data.old_values.some((v) => v.refused) ? "replaced or refused" : "replaced"}.</p>
          <ul className="mt-1.5 space-y-0.5">
            {data.old_values.map((v) => (
              <li key={`${v.document_id}-${v.asset_id}-${v.parameter}-${v.old_value}`} className="[overflow-wrap:anywhere]">
                {v.title}: {label(v.parameter)} on <span className="tabular">{v.asset_id}</span> {insteadOf(v)}
              </li>
            ))}
          </ul>
        </div>
      )}
      {data.old_values === null && (
        <p data-testid="old-values-unchecked" className="text-caption text-muted">
          Could not check whether these sources still give a value that has been replaced.
        </p>
      )}

      {/* Quarantine dependency banner */}
      {hasQuarantine && (
        <div className="flex items-center gap-2 rounded-lg border border-[color-mix(in_srgb,var(--caution)_35%,var(--line))] bg-[color-mix(in_srgb,var(--caution)_8%,var(--surface))] px-3 py-2 text-caption text-caution">
          <Icon name="warning-circle" className="size-3.5 shrink-0" />
          Draws on unverified field input. Treat it with extra caution.
        </div>
      )}

      {/* Safety-critical refusal: the one shared RefusalCard, never a copilot-local variant. The
          backend refuses only safety-critical categories, so its heading always applies. The
          sources render below, open, under "verify directly". */}
      {refused ? (
        <RefusalCard
          reason={data.refused ? data.refusal_reason : "Safety-critical question: the evidence is neither high-confidence nor from a regulation, standard or OEM source, so no answer is shown."}
          escalateTo="the responsible engineer, before acting"
        />
      ) : data.is_synthesizing ? (
        /* Streamed text while synthesis is still running. Deliberately styled as in-progress,
           not as an answer: the safety gate can still replace the whole thing with a refusal,
           and it carries no sources or confidence yet. Safety-critical categories never stream,
           so this branch shows the plain spinner for exactly the queries where a provisional
           claim would be most dangerous. */
        streaming ? (
          <div aria-live="polite" aria-busy="true">
            <p className="whitespace-pre-wrap text-subtitle leading-relaxed text-ink/85">
              {provisionalText(streaming)}
              <span className="ml-0.5 inline-block h-4 w-1.5 translate-y-0.5 animate-pulse rounded-sm bg-accent align-baseline" aria-hidden="true" />
            </p>
            <p className="mt-2 text-caption text-muted">
              Writing the answer. Sources and confidence are attached once it is complete.
            </p>
          </div>
        ) : (
          <Thinking reason={data.status_reason} />
        )
      ) : unsourced ? (
        <div data-testid="copilot-unsourced" className="rounded-lg border border-line bg-surface-2 px-3 py-2.5">
          <p className="text-body font-medium text-ink">No answer is shown.</p>
          <p className="mt-1 text-caption text-muted">
            The answer came back without a single source, and Kairos shows no claim it cannot trace to a document. Ask again, or name the asset or document.
          </p>
        </div>
      ) : uncertain ? (
        /* Low confidence: the answer, with the shortfall said once in words (the meter below gives
           the score in its own colour; a second amber score badge said it twice in two tones). */
        <div className="rounded-lg border border-[color-mix(in_srgb,var(--caution)_35%,var(--line))] bg-[color-mix(in_srgb,var(--caution)_6%,var(--surface))] p-3.5">
          {SYNTHESIS_ENABLED && data.answer && (
            <p className="whitespace-pre-wrap break-words text-subtitle leading-relaxed text-ink text-pretty">{plainAnswer(data.answer)}</p>
          )}
          {data.uncertainty && <p className="mt-2 text-caption leading-relaxed text-muted"><span className="font-semibold text-ink">Caveat:</span> {data.uncertainty}</p>}
          <p className="mt-2 border-t border-[color-mix(in_srgb,var(--caution)_20%,var(--line))] pt-2 text-caption leading-relaxed text-muted">
            <span className="font-semibold text-caution-ink">Low confidence ({confidencePct}%).</span> Evidence is below the 70% threshold. Verify directly against the sources below before acting.
            Escalate to the responsible engineer for any safety-affecting decision.
          </p>
        </div>
      ) : SYNTHESIS_ENABLED && !data.answer ? (
        <div data-testid="copilot-no-answer" className="rounded-lg border border-line bg-surface-2 px-3 py-2.5">
          <p className="text-body font-medium text-ink">No answer was written.</p>
          <p className="mt-1 text-caption text-muted">
            {data.message || "The model returned nothing for this question. The retrieved sources are listed below."}
          </p>
          {data.rate_limited && <RetryButton onClick={onRetry} disabled={!onRetry} className="mt-3" />}
        </div>
      ) : SYNTHESIS_ENABLED ? (
        <div className="space-y-2">
          <p className="whitespace-pre-wrap break-words text-subtitle leading-relaxed text-ink text-pretty">{plainAnswer(data.answer ?? "")}</p>
          {/* The model's caveat sits with the answer it qualifies, not below the sources. */}
          {data.uncertainty && <p className="text-caption leading-relaxed text-muted"><span className="font-semibold text-ink">Caveat:</span> {data.uncertainty}</p>}
        </div>
      ) : (
        /* Retrieval-only deployment (KAIROS_PHASE=1): sources, no written answer */
        <div className="flex items-center gap-2 rounded-lg border border-[color-mix(in_srgb,var(--caution)_30%,var(--line))] bg-[color-mix(in_srgb,var(--caution)_6%,var(--surface))] px-3 py-2.5 text-caption text-caution">
          <span className="size-1.5 shrink-0 bg-caution" aria-hidden="true" />
          Source documents only. Written answers are switched off on this deployment.
        </div>
      )}

      {/* Sources with authority + quarantine badges. Gated on !is_synthesizing like the
          footer below — `onSources` delivers a partial CopilotAnswer with sources already
          populated the moment retrieval finishes, well before the answer text is ready, so
          without this gate the source cards appeared first and the answer visibly caught up
          to them afterward. */}
      {!data.is_synthesizing && data.sources.length > 0 && (
        <div className="border-t border-line pt-1">
          <button
            type="button"
            onClick={() => setSourcesChoice(!sourcesOpen)}
            aria-expanded={sourcesOpen}
            className="flex min-h-11 w-full items-center gap-1.5 text-micro font-bold uppercase tracking-[0.1em] text-muted hover:text-ink"
          >
            <Icon name="caret-right" size={12} className={cn("shrink-0 transition-transform", sourcesOpen && "rotate-90")} />
            {refused ? "Sources to verify directly" : "Sources"}, {data.sources.length}
          </button>
          {sourcesOpen && (
          <div className="mt-2 space-y-2">
            {/* Numbered in the order the backend sent them, which is the `<document index>` order the
                model cites by, so "(Document 4)" in the answer is the fourth card. */}
            {data.sources.map((s, i) => (
              // Title on its own line, then the id chip with its badges as one row, as on /rca. The
              // badges used to share the title's row and wrap alone onto a line of their own.
              <div
                key={`${s.document_id}-${i}`}
                className="flex flex-col gap-1.5 rounded-lg border border-line bg-surface p-3"
              >
                <p className="min-w-0 [overflow-wrap:anywhere]">
                  <span className="tabular mr-2 text-label font-semibold text-muted">Document {i + 1}</span>
                  {/* The backend falls back to the id for a document with no title; the chip shows it. */}
                  {s.title && s.title !== s.document_id && <span className="text-body font-semibold">{s.title}</span>}
                </p>
                {s.excerpt && (
                  <p className="text-caption leading-relaxed text-muted">{s.excerpt}</p>
                )}
                <div className="flex flex-wrap items-center gap-2">
                  <SourceChip quarantine={s.is_quarantine}>{s.document_id}</SourceChip>
                  <AuthorityBadge level={s.authority_level} />
                  {s.is_quarantine && <StatusBadge tone="caution">Unverified</StatusBadge>}
                  {s.superseded && <StatusBadge tone="caution">Superseded</StatusBadge>}
                  {s.occurred_at !== undefined && (
                    <span className="tabular text-label text-muted">{s.occurred_at ? `Dated ${s.occurred_at.slice(0, 10)}` : "Date unknown"}</span>
                  )}
                  {/* Retrieved but not cited: listed so the reader can check it, marked so it is
                      not mistaken for evidence the answer rests on. Meaningless on a refusal. */}
                  {s.cited === false && !refused && <StatusBadge tone="neutral">Not cited</StatusBadge>}
                  {(s.vault_url || isFieldNote(s.document_id)) && <ViewFileLink documentId={s.document_id} />}
                </div>
              </div>
            ))}
          </div>
          )}
        </div>
      )}

      {/* Footer: confidence meter + model + feedback. Not shown when no answer was written:
          there is no confidence to report and nothing to rate. */}
      {!refused && !unsourced && !data.is_synthesizing && !!data.answer && (
        <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
          <div className="flex flex-wrap items-center gap-1.5">
            <CopyAnswer data={data} />
            {(["accurate", "missing_context", "incorrect"] as const).map((r) => (
              <button
                key={r}
                onClick={() => void rate(r)}
                aria-pressed={feedback === r}
                className={cn(ACTION, choiceClass(feedback === r))}
              >
                {RATING_LABEL[r]}
              </button>
            ))}
            {feedbackFailed && (
              <span role="status" className="text-label text-caution">
                Rating not saved
              </span>
            )}
          </div>
          <div className="space-y-1 text-label text-muted sm:w-60">
            <ConfidenceMeter value={data.confidence} />
            {data.model && <p title={`Answered by ${providerName(data.model)}`}>{providerName(data.model)}</p>}
          </div>
        </div>
      )}
    </div>
  );
}
