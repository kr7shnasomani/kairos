"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import type { QuarantineItem } from "@/lib/types";
import { capitalize, cn, relativeTime, triggerLabel } from "@/lib/utils";
import { Button, CloseButton, StatusBadge } from "@/components/ui";
import { STATUS_META, SlaChip, formatContent, isRaisedDeviation, kindLabel, submitterLabel } from "./columns";
import type { ActionMode } from "./actions";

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
  const rows: Array<[string, React.ReactNode | null]> = [
    // A note recorded without a signal arrives later, and the reviewer needs to know when it was seen.
    ["Recorded (phone clock)", recorded && <span className="tabular-nums">{relativeTime(recorded)}</span>],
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
              <SlaChip item={item} nowMs={nowMs} />
            </div>
          </header>

          <div className="mt-5 space-y-6">
            <ContentBody item={item} />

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
              <Button className="w-full border border-line" variant="ghost" onClick={() => onAction("request-info")} disabled={busy}>
                Request additional info
              </Button>
              {!raisedDeviation && !canPromote && (
                <p className="text-center text-xs text-muted">Promotion requires the reliability or admin role.</p>
              )}
            </div>
          ) : (
            <p className="py-2 text-center text-sm font-medium text-muted">
              {item.review_status === "promoted" ? "Promoted to the canonical graph" : status.label}
            </p>
          )}
        </footer>
      </aside>
    </div>
  );
}
