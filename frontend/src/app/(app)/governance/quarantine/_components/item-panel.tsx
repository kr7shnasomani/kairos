"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import type { BriefRecheck, InfoRequest, QuarantineItem } from "@/lib/types";
import { capitalize, cn, relativeTime, triggerLabel } from "@/lib/utils";
import { Button, CloseButton, StatusBadge, ErrorState } from "@/components/ui";
import { Skeleton } from "@/components/skeleton";
import { getItemPhoto } from "@/lib/api";
import { useFetch } from "@/lib/use-fetch";
import { STATUS_META, SlaChip, briefRecheck, formatContent, isExtraction, isRaisedDeviation, kindLabel, submitterLabel } from "./columns";
import { LIMITS_KEPT, type ActionMode } from "./actions";

import { Icon } from "@/components/icon";
import { useIsDemo } from "@/components/use-role";
const Meta = ({ label, children }: { label: string; children: React.ReactNode }) => (
  <div className="min-w-0">
    <dt className="text-micro font-medium uppercase tracking-[0.06em] text-muted">{label}</dt>
    <dd className="mt-1 break-words text-sm font-medium text-ink">{children}</dd>
  </div>
);

const text = (v: unknown): string | null => (typeof v === "string" && v.trim() ? v : null);
const ratio = (v: unknown): string | null => (typeof v === "number" && Number.isFinite(v) ? `${Math.round(v * 100)}%` : null);

/** The context fields a reviewer decides on, by name. The raw context dump showed parser internals
 *  (null offsets, `requires_review`) and hid the deviation reason inside a collapsed JSON block. */
function contextDetails(item: QuarantineItem): Array<[label: string, value: React.ReactNode]> {
  const ctx = item.session_context ?? {};
  const entity = (ctx.entity && typeof ctx.entity === "object" ? ctx.entity : {}) as Record<string, unknown>;
  const doc = text(ctx.document_id) ?? text(ctx.source_document_id);
  const recorded = item.input_type === "voice_note" ? text(ctx.recorded_at) : null;
  const flagged = item.input_type === "deviation_flag" ? text(ctx.flagged_at) : null;
  const rows: Array<[string, React.ReactNode | null]> = [
    // A note recorded without a signal arrives later, and the reviewer needs to know when it was seen.
    ["Recorded (phone clock)", recorded && <span className="tabular-nums">{relativeTime(recorded)}</span>],
    ["Flagged (phone clock)", flagged && <span className="tabular-nums">{relativeTime(flagged)}</span>],
    ["Affected path", item.input_type === "deviation_flag" && text(ctx.affected_topology_path)],
    ["Reason", text(ctx.reason) && capitalize(String(ctx.reason))],
    ["Source document", doc && (
      <Link href={`/documents/${encodeURIComponent(doc)}`} className="font-mono text-link hover:underline">{doc}</Link>
    )],
    ["Extracted tag", text(entity.text) && <span className="font-mono">{text(entity.text)}</span>],
    ["Extraction confidence", ratio(entity.confidence)],
    ["Element group", text(ctx.element_group) && triggerLabel(String(ctx.element_group))],
    ["Equipment family", text(ctx.equipment_family) && triggerLabel(String(ctx.equipment_family))],
    ["Transcription confidence", item.input_type === "voice_note" ? ratio(ctx.confidence) : null],
  ];
  return rows.filter((r): r is [string, React.ReactNode] => Boolean(r[1]));
}

/** Elicitation and offboarding answers, paired with their questions when the session kept them. */
function answers(item: QuarantineItem): Array<{ question: string | null; answer: string }> | null {
  if (!item.content.startsWith("[")) return null;
  try {
    const parsed: unknown = JSON.parse(item.content);
    if (!Array.isArray(parsed)) return null;
    const questions = Array.isArray(item.session_context?.questions) ? (item.session_context.questions as unknown[]) : [];
    return parsed.map((a: Record<string, unknown>) => {
      const i = typeof a?.question_index === "number" ? a.question_index : -1;
      const q = text(a?.question) ?? text(questions[i]) ?? (i >= 0 ? `Question ${i + 1}` : null);
      return { question: q, answer: text(a?.answer) ?? "" };
    }).filter((a) => a.answer);
  } catch {
    return null;
  }
}

function ContentBody({ item }: { item: QuarantineItem }) {
  const [expanded, setExpanded] = useState(false);
  const qa = answers(item);
  if (qa?.length) {
    return (
      <ol className="space-y-4">
        {qa.map((a, i) => (
          <li key={i}>
            {a.question && <p className="text-caption font-medium text-muted">{a.question}</p>}
            <p className="mt-1 whitespace-pre-wrap break-words text-body text-ink">{a.answer}</p>
          </li>
        ))}
      </ol>
    );
  }
  const body = formatContent(item.content);
  const long = body.length > 320;
  return (
    <div>
      <p className={cn("whitespace-pre-wrap break-words text-body leading-relaxed text-ink", long && !expanded && "line-clamp-6")}>{body}</p>
      {long && (
        <button type="button" onClick={() => setExpanded((v) => !v)} className="mt-1 min-h-11 text-caption font-medium text-link hover:underline sm:min-h-0">
          {expanded ? "Show less" : "Show all"}
        </button>
      )}
    </div>
  );
}

/** The photo sent with a deviation flag, through a link that lasts an hour. */
function ItemPhoto({ itemId }: { itemId: string }) {
  const link = useFetch(() => getItemPhoto(itemId).then((data) => ({ data, source: "live" as const })), [itemId]);
  const [broken, setBroken] = useState(false);
  if (link.status === "loading") return <Skeleton className="h-48 w-full" />;
  if (link.status === "error" || broken) {
    return (
      <ErrorState size="row" className="border border-line bg-surface-2 p-3" title="Could not show the photo" error={link.status === "error" ? link.error : undefined} onRetry={link.status === "error" ? link.retry : undefined} />
    );
  }
  return (
    <a href={link.data} target="_blank" rel="noopener noreferrer" className="block focus-visible:outline-2 focus-visible:outline-accent">
      {/* eslint-disable-next-line @next/next/no-img-element -- a private link that lasts an hour, nothing to optimise */}
      <img src={link.data} alt="Photo of the deviation, opens in a new tab" onError={() => setBroken(true)} className="max-h-80 max-w-full border border-line" />
    </a>
  );
}

/** What a reported brief said and rested on, and how the recheck ended. */
function RecheckBody({ recheck }: { recheck: BriefRecheck }) {
  const notes = recheck.reports.filter((r) => r.note);
  const { outcome } = recheck;
  return (
    <div className="space-y-5">
      <div>
        <p className="text-body text-pretty text-ink">{recheck.headline}</p>
        <Link href={`/briefs/${encodeURIComponent(recheck.brief_id)}`} className="mt-1 inline-flex min-h-11 items-center text-caption font-medium text-link hover:underline sm:min-h-0">
          Open the brief
        </Link>
      </div>
      <section aria-label="Reports">
        <h3 className="text-caption font-medium text-muted">
          Reported as incorrect {recheck.reports.length === 1 ? "once" : `${recheck.reports.length} times`}
        </h3>
        {notes.length > 0 ? (
          <ul className="mt-1 space-y-2">
            {notes.map((r, i) => <li key={i} className="whitespace-pre-wrap break-words text-body text-ink">{r.note}</li>)}
          </ul>
        ) : <p className="mt-1 text-body text-ink">No note was left.</p>}
      </section>
      {recheck.sources.length > 0 && (
        <section aria-label="Documents to check">
          <h3 className="text-caption font-medium text-muted">Documents it cited</h3>
          <ul className="mt-1 space-y-1">
            {recheck.sources.map((s) => (
              <li key={s.document_id} className="flex flex-wrap items-baseline gap-x-2 text-body">
                <Link href={`/documents/${encodeURIComponent(s.document_id)}`} className="break-words text-link hover:underline">{s.title}</Link>
                {outcome?.wrong_document_ids.includes(s.document_id) && <StatusBadge tone="danger">Wrong</StatusBadge>}
              </li>
            ))}
          </ul>
        </section>
      )}
      {outcome && (
        <section aria-label="Outcome">
          <h3 className="text-caption font-medium text-muted">Outcome</h3>
          <p className="mt-1 text-body text-pretty text-ink">
            {outcome.wrong_document_ids.length === 0
              ? "No document was found wrong."
              : `${outcome.facts_disputed} fact${outcome.facts_disputed === 1 ? "" : "s"} marked as disputed.${outcome.limits_kept ? ` ${LIMITS_KEPT}` : ""}`}
          </p>
          {outcome.note && <p className="mt-1 whitespace-pre-wrap break-words text-body text-ink">{outcome.note}</p>}
        </section>
      )}
    </div>
  );
}

/** What was asked of the sender, and what they said. */
function Questions({ requests }: { requests: InfoRequest[] }) {
  return (
    <section aria-label="Questions to the sender">
      <h3 className="text-caption font-medium text-muted">Questions to the sender</h3>
      <ul className="mt-1 space-y-3">
        {requests.map((r, i) => (
          <li key={i}>
            <p className="whitespace-pre-wrap break-words text-caption text-muted">{r.question}</p>
            <p className={cn("mt-0.5 whitespace-pre-wrap break-words text-body", r.answer ? "text-ink" : "text-muted")}>
              {r.answer ?? "Not answered yet"}
            </p>
          </li>
        ))}
      </ul>
    </section>
  );
}

/** Right slide-in detail panel. Esc + backdrop close, focus returns to the
 *  trigger. Action buttons hand off to the existing Modal flows via onAction. */
export function ItemPanel({
  item,
  nowMs,
  canPromote,
  canResolveDeviation = false,
  busy,
  escDisabled = false,
  onClose,
  onAction,
  onFinishPromotion,
}: {
  item: QuarantineItem;
  nowMs: number;
  canPromote: boolean;
  /** Engineer, reliability, admin (and demo): matches `require_role` on POST /events/deviation-flag/{id}/resolve. */
  canResolveDeviation?: boolean;
  busy: boolean;
  /** Suspends the Esc handler while an action Modal is stacked on top. */
  escDisabled?: boolean;
  onClose: () => void;
  onAction: (mode: ActionMode) => void;
  /** Runs what is missing of a promotion: all of it, or only the indexing. */
  onFinishPromotion: () => void;
}) {
  // A NULL asset means real (`services/tenant.py`).
  const fenced = useIsDemo() && !item.asset_id?.startsWith("DEMO-");
  const panelRef = useRef<HTMLElement>(null);
  const previouslyFocused = useRef<HTMLElement | null>(null);

  useEffect(() => {
    previouslyFocused.current = document.activeElement as HTMLElement | null;
    panelRef.current?.focus();
    return () => previouslyFocused.current?.focus?.();
  }, []);

  useEffect(() => {
    if (escDisabled) return;
    const onKeyDown = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [escDisabled, onClose]);

  const pending = item.review_status === "pending";
  const raisedDeviation = isRaisedDeviation(item);
  const recheck = briefRecheck(item);
  const requests = (item.session_context?.info_requests as InfoRequest[] | undefined) ?? [];
  const promotion = item.session_context?.promotion as { searchable?: boolean | null; recorded?: boolean } | undefined;
  const unfinished = item.review_status === "promoted" && promotion?.recorded === false;
  const notSearchable = item.review_status === "promoted" && promotion?.searchable === false;
  const status = STATUS_META[item.review_status] ?? STATUS_META.pending;

  return (
    <div className="fixed inset-0 z-[100]" role="dialog" aria-modal="true" aria-label={`${kindLabel(item)} details`}>
      <button
        type="button"
        className="absolute inset-0 animate-[overlay-in_150ms_ease-out] bg-[var(--scrim)]"
        aria-label="Close panel"
        onClick={onClose}
      />
      <aside
        ref={panelRef}
        tabIndex={-1}
        data-testid="quarantine-panel"
        className="absolute inset-y-0 right-0 flex w-full max-w-md flex-col animate-[panel-in_250ms_ease-out] border-l border-line bg-surface shadow-2xl outline-none"
      >
        <div className="absolute right-6 top-6 z-10"><CloseButton onClick={onClose} /></div>

        <div className="flex-1 overflow-y-auto overscroll-contain px-6 py-6 pb-24">
          <header className="flex flex-col gap-3 border-b border-line pb-5">
            <h2 className="pr-12 font-display text-title font-medium leading-tight text-ink">{kindLabel(item)}</h2>
            <div className="flex flex-wrap items-center gap-2">
              <StatusBadge tone={status.tone}>{status.label}</StatusBadge>
              {pending && <SlaChip item={item} nowMs={nowMs} />}
            </div>
          </header>

          <div className="mt-5 space-y-6">
            {recheck ? <RecheckBody recheck={recheck} /> : <ContentBody item={item} />}
            {!!item.session_context?.photo && <ItemPhoto itemId={item.item_id} />}
            {requests.length > 0 && <Questions requests={requests} />}

            {raisedDeviation && pending && (
              <div className="flex items-start gap-3 rounded-xl border border-danger/20 bg-danger/5 px-4 py-3">
                <Icon name="warning-circle" size={16} className="mt-0.5 shrink-0 text-danger" />
                <p className="text-sm leading-relaxed text-danger">
                  {canResolveDeviation
                    ? "Briefs for this asset are frozen until reliability or admin confirms the flag, or an engineer dismisses it."
                    : "Briefs for this asset are frozen until an engineer, reliability or admin resolves this flag."}
                </p>
              </div>
            )}

            <div className="rounded-xl border border-line bg-surface-2 p-5">
              <dl className="grid grid-cols-2 gap-x-4 gap-y-5">
                <Meta label="Asset">
                  {item.asset_id ? (
                    <Link href={`/assets/${encodeURIComponent(item.asset_id)}`} className="font-mono text-link hover:underline">
                      {item.asset_id}
                    </Link>
                  ) : "None"}
                </Meta>
                <Meta label="Work order"><span className="font-mono">{item.work_order_id ?? "None"}</span></Meta>
                <Meta label="Submitted by">{submitterLabel(item)}</Meta>
                <Meta label="Submitted"><span className="tabular-nums">{relativeTime(item.submitted_at)}</span></Meta>
                {!pending && <Meta label="Reviewer">{item.reviewer_name ?? item.reviewer_id ?? "None"}</Meta>}
                {contextDetails(item).map(([label, value]) => (
                  <div key={label} className={label === "Reason" || label === "Source document" ? "col-span-2" : undefined}>
                    <Meta label={label}>{value}</Meta>
                  </div>
                ))}
              </dl>
            </div>
          </div>
        </div>

        <footer className="absolute bottom-0 left-0 right-0 border-t border-line bg-surface/90 px-6 py-4 pb-safe backdrop-blur-md">
          {pending && fenced ? (
            // The API fences demo writes to the showcase plant; say so instead of offering actions it refuses.
            <p className="py-2 text-center text-sm text-muted">The demo account can review only showcase items. This one is from a real site.</p>
          ) : pending ? (
            <div className="flex flex-col gap-3">
              {/* A raised deviation is decided with Resolve deviation, which also releases the asset's
                  briefs; the API refuses Promote and Dispute on it (409). */}
              {raisedDeviation ? (
                canResolveDeviation && (
                  <Button className="w-full" variant="primary" onClick={() => onAction("resolve-deviation")} disabled={busy}>
                    Resolve deviation
                  </Button>
                )
              ) : recheck ? (
                canPromote && (
                  <Button className="w-full" variant="primary" onClick={() => onAction("settle-recheck")} disabled={busy}>
                    Settle recheck
                  </Button>
                )
              ) : (
                <div className="flex items-center gap-3">
                  {canPromote && (
                    <Button className="flex-1" variant="primary" onClick={() => onAction("promote")} disabled={busy}>
                      Promote
                    </Button>
                  )}
                  <Button className="flex-1" variant="ghost" onClick={() => onAction("dispute")} disabled={busy}>
                    Dispute
                  </Button>
                </div>
              )}
              {/* A line read from a document has no sender to ask. */}
              {!isExtraction(item) && (
                <Button className="w-full border border-line" variant="ghost" onClick={() => onAction("request-info")} disabled={busy}>
                  Request additional info
                </Button>
              )}
              {!raisedDeviation && !canPromote && (
                <p className="text-center text-xs text-muted">
                  {recheck ? "Settling a recheck" : "Promotion"} requires the reliability or admin role.
                </p>
              )}
            </div>
          ) : (unfinished || notSearchable) && canPromote && !fenced ? (
            <div className="flex flex-col gap-2">
              <p className="text-center text-sm text-muted">
                {unfinished ? "This promotion stopped before it was complete." : "Promoted, but search cannot find its words yet."}
              </p>
              <Button className="w-full" variant="primary" onClick={onFinishPromotion} disabled={busy}>
                {unfinished ? (busy ? "Finishing…" : "Finish the promotion") : busy ? "Adding…" : "Add to search"}
              </Button>
            </div>
          ) : (
            <p className="py-2 text-center text-sm font-medium text-muted">
              {item.review_status === "promoted" ? "Promoted to the canonical graph" : recheck ? "Recheck settled" : status.label}
            </p>
          )}
        </footer>
      </aside>
    </div>
  );
}
