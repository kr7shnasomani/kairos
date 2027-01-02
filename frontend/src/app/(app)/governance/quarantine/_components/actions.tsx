"use client";

import { useState } from "react";
import type { AuthorityLevel, BriefRecheck, QuarantineItem } from "@/lib/types";
import { promoteQuarantine, disputeQuarantine, requestQuarantineInfo, resolveDeviationFlag, settleRecheck } from "@/lib/api";
import { Button, Modal } from "@/components/ui";
import { useIsDemo } from "@/components/use-role";
import { briefRecheck } from "./columns";

export type ActionMode = "promote" | "dispute" | "request-info" | "resolve-deviation" | "settle-recheck";

const AUTH_LEVELS: AuthorityLevel[] = [1, 2, 3, 4, 5];

/** The edges a promoted field input may write; free text let a reviewer mint any relationship type. */
const RELATIONSHIPS: Array<[value: string, name: string]> = [
  ["DOCUMENTED_BY", "Documented by"],
  ["INSPECTION_RECORD", "Inspection record"],
];

/** `success` may read the reply: a promotion can hold while its words did not reach search. */
export type Run = <T>(mutate: () => Promise<T>, success: string | ((reply: T) => string), failure: string) => void;

export const NOT_SEARCHABLE = "Promoted, but its words could not be added to search. Open the item and select Add to search.";

export const LIMITS_KEPT = "The limits they set stay in force. To change one, replace the document.";

export const promoted = (reply: { searchable: boolean | null }) =>
  reply.searchable === false ? NOT_SEARCHABLE
  : reply.searchable ? "Promoted to the canonical graph. Search and the Copilot can now find it."
  : "Promoted to the canonical graph.";

/** Hosts the existing Modal flows; assembles the frozen api.ts payloads — byte-identical to pre-redesign. */
export function ActionModals({
  item,
  mode,
  busy,
  canConfirmDeviation = false,
  onClose,
  run,
}: {
  item: QuarantineItem;
  mode: ActionMode;
  busy: boolean;
  /** Confirming a deviation promotes the item: reliability, admin and demo only (the API enforces it). */
  canConfirmDeviation?: boolean;
  onClose: () => void;
  /** Page-owned mutation runner: busy/notice/error/refetch lifecycle. */
  run: Run;
}) {
  const id = item.item_id;
  const rev = item.session_context?.rev as number | undefined;
  if (mode === "promote") {
    return (
      <Modal title="Promote to canonical graph" onClose={onClose}>
        <PromoteForm
          busy={busy}
          isLimit={!!item.session_context?.limit}
          onCancel={onClose}
          onSubmit={(authority_level, relationship_type, notes) =>
            run(
              () =>
                promoteQuarantine(id, {
                  authority_level,
                  relationship_type,
                  // A promoted field input is a verified observation, not a controlled document. This
                  // was "procedure" for every promotion, so a technician's voice note cleared OISD-117
                  // §4.1.1 ("documented maintenance procedures") in the audit pack.
                  document_type: "field_observation",
                  notes: notes || undefined,
                  rev,
                }),
              promoted,
              "Could not promote this input.",
            )
          }
        />
      </Modal>
    );
  }
  if (mode === "dispute") {
    return (
      <Modal title="Dispute input" onClose={onClose}>
        <DisputeForm
          busy={busy}
          onCancel={onClose}
          onSubmit={(reason) =>
            run(() => disputeQuarantine(id, reason), "Dispute recorded.", "Could not record the dispute.")
          }
        />
      </Modal>
    );
  }
  if (mode === "resolve-deviation") {
    return (
      <Modal title="Resolve deviation flag" onClose={onClose}>
        <ResolveDeviationForm
          busy={busy}
          canConfirm={canConfirmDeviation}
          onCancel={onClose}
          onSubmit={(resolution, mocWarranted, notes) =>
            run(
              () => resolveDeviationFlag(id, { resolution, moc_warranted: mocWarranted, notes: notes || undefined }),
              resolution === "promoted"
                ? `Deviation confirmed${mocWarranted ? " and a Management of Change drafted" : ""}. Briefs for ${item.asset_id ?? "the asset"} are released.`
                : `Deviation dismissed. Briefs for ${item.asset_id ?? "the asset"} are released.`,
              "Could not resolve the deviation.",
            )
          }
        />
      </Modal>
    );
  }
  const recheck = briefRecheck(item);
  if (mode === "settle-recheck" && recheck) {
    return (
      <Modal title="Settle recheck" onClose={onClose}>
        <SettleRecheckForm
          sources={recheck.sources}
          busy={busy}
          onCancel={onClose}
          onSubmit={(wrong, note) =>
            run(
              () => settleRecheck(id, wrong, note || undefined, rev),
              (reply) =>
                !wrong.length
                  ? "Recheck settled. The brief was right."
                  : [
                      "Recheck settled.",
                      reply.facts_disputed
                        ? "The facts from the documents you named now show as disputed."
                        : reply.limits_kept ? "" : "The documents you named state no facts about this equipment, so nothing else changed.",
                      reply.limits_kept ? LIMITS_KEPT : "",
                    ].filter(Boolean).join(" "),
              "Could not settle the recheck.",
            )
          }
        />
      </Modal>
    );
  }
  return (
    <Modal title="Request information" onClose={onClose}>
      <RequestInfoForm
        busy={busy}
        onCancel={onClose}
        onSubmit={(note) =>
          run(() => requestQuarantineInfo(id, note), "Question sent. It waits on the sender's Briefs page.", "Could not send the question.")
        }
      />
    </Modal>
  );
}

function PromoteForm({ busy, isLimit, onCancel, onSubmit }: {
  busy: boolean;
  /** A limit is promoted as that limit, with its value: there is no kind of link to choose. */
  isLimit: boolean;
  onCancel: () => void;
  onSubmit: (authority: AuthorityLevel, relationship: string, notes: string) => void;
}) {
  const [authority, setAuthority] = useState<AuthorityLevel>(4);
  // The API files a demo promotion at L4 or lower, whatever was picked, so only those are offered.
  const levels = useIsDemo() ? AUTH_LEVELS.filter((l) => l >= 4) : AUTH_LEVELS;
  const [relationship, setRelationship] = useState("DOCUMENTED_BY");
  const [notes, setNotes] = useState("");

  return (
    <form
      onSubmit={(e) => { e.preventDefault(); onSubmit(authority, relationship, notes); }}
      className="flex flex-col gap-3"
    >
      <p className="text-caption text-muted">
        Promotion is a one-way gate. This input becomes human-verified canonical knowledge (confidence 1.0).
      </p>
      <div className="flex flex-wrap gap-3">
        <label className="flex flex-col gap-1">
          <span className="text-label font-semibold uppercase tracking-[0.1em] text-muted">Authority level</span>
          <select
            value={authority}
            onChange={(e) => setAuthority(Number(e.target.value) as AuthorityLevel)}
            className="tabular h-8 rounded-lg border border-line bg-surface px-2 text-caption outline-none focus:border-accent"
          >
            {levels.map((l) => <option key={l} value={l}>L{l}</option>)}
          </select>
        </label>
        {!isLimit && <label className="flex flex-1 flex-col gap-1">
          <span className="text-label font-semibold uppercase tracking-[0.1em] text-muted">Relationship type</span>
          <select
            value={relationship}
            onChange={(e) => setRelationship(e.target.value)}
            className="h-8 rounded-lg border border-line bg-surface px-2 text-caption outline-none focus:border-accent"
          >
            {RELATIONSHIPS.map(([value, name]) => <option key={value} value={value}>{name}</option>)}
          </select>
        </label>}
      </div>
      <input
        value={notes}
        onChange={(e) => setNotes(e.target.value)}
        placeholder="Notes (optional)"
        aria-label="Notes"
        className="h-8 rounded-lg border border-line bg-surface px-2 text-caption outline-none focus:border-accent"
      />
      <div className="flex items-center gap-2">
        <Button variant="primary" type="submit" disabled={busy}>
          {busy ? "Promoting…" : "Confirm promote"}
        </Button>
        <Button variant="cancel" type="button" onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </form>
  );
}

function DisputeForm({ busy, onCancel, onSubmit }: {
  busy: boolean;
  onCancel: () => void;
  onSubmit: (reason: string) => void;
}) {
  const [reason, setReason] = useState("");
  return (
    <form
      onSubmit={(e) => { e.preventDefault(); onSubmit(reason); }}
      className="flex flex-col gap-2.5"
    >
      <p className="text-caption text-muted">
        Flags the input as incorrect. It is kept for the record, not deleted.
      </p>
      <input
        value={reason}
        onChange={(e) => setReason(e.target.value)}
        placeholder="Reason for dispute"
        aria-label="Reason for dispute"
        required
        className="h-8 rounded-lg border border-line bg-surface px-2 text-caption outline-none focus:border-accent"
      />
      <div className="flex items-center gap-2">
        <Button variant="danger" type="submit" disabled={busy || !reason.trim()}>
          {busy ? "Submitting…" : "Confirm dispute"}
        </Button>
        <Button variant="cancel" type="button" onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </form>
  );
}

function ResolveDeviationForm({ busy, canConfirm, onCancel, onSubmit }: {
  busy: boolean;
  canConfirm: boolean;
  onCancel: () => void;
  onSubmit: (resolution: "promoted" | "disputed", mocWarranted: boolean, notes: string) => void;
}) {
  const [mocWarranted, setMocWarranted] = useState(false);
  const [notes, setNotes] = useState("");
  return (
    <div className="flex flex-col gap-3">
      <p className="text-caption text-muted">
        {canConfirm
          ? "Briefs for this asset are frozen until you decide. Confirm it if the physical condition really differs from the drawing or procedure; dismiss it if it does not."
          : "Briefs for this asset are frozen until it is resolved. You can dismiss it if the condition matches the drawing or procedure. Confirming it promotes the item, so it needs reliability or admin."}
      </p>
      {canConfirm && (
        <label className="flex min-h-11 items-center gap-2 text-caption text-ink sm:min-h-0">
          <input type="checkbox" checked={mocWarranted} onChange={(e) => setMocWarranted(e.target.checked)} className="size-5 sm:size-4" />
          Confirmed change needs a Management of Change
        </label>
      )}
      <input
        value={notes}
        onChange={(e) => setNotes(e.target.value)}
        placeholder="Engineering notes (optional)"
        aria-label="Engineering notes"
        className="h-8 rounded-lg border border-line bg-surface px-2 text-caption outline-none focus:border-accent"
      />
      <div className="flex flex-wrap items-center gap-2">
        {canConfirm && (
          <Button variant="primary" type="button" disabled={busy} onClick={() => onSubmit("promoted", mocWarranted, notes)}>
            {busy ? "Saving…" : "Confirm deviation"}
          </Button>
        )}
        <Button variant="ghost" type="button" disabled={busy} onClick={() => onSubmit("disputed", false, notes)}>
          Not a deviation
        </Button>
        <Button variant="cancel" type="button" onClick={onCancel}>Cancel</Button>
      </div>
    </div>
  );
}

function SettleRecheckForm({ sources, busy, onCancel, onSubmit }: {
  sources: BriefRecheck["sources"];
  busy: boolean;
  onCancel: () => void;
  onSubmit: (wrongDocumentIds: string[], note: string) => void;
}) {
  const [wrong, setWrong] = useState<string[]>([]);
  const [note, setNote] = useState("");
  const toggle = (id: string, on: boolean) => setWrong((w) => (on ? [...w, id] : w.filter((d) => d !== id)));
  return (
    <div className="flex flex-col gap-3">
      <p className="text-caption text-pretty text-muted">
        {sources.length > 0
          ? "Tick each document that is wrong about this asset. The facts it gave are marked as disputed and stop counting as verified. The document stays in the vault."
          : "This brief cited no document, so there are no facts to mark. Record what you found."}
      </p>
      {sources.length > 0 && (
        <fieldset className="flex max-h-60 flex-col overflow-y-auto">
          <legend className="sr-only">Wrong documents</legend>
          {sources.map((s) => (
            <label key={s.document_id} className="flex min-h-11 items-center gap-2 text-caption text-ink sm:min-h-8">
              <input type="checkbox" checked={wrong.includes(s.document_id)} onChange={(e) => toggle(s.document_id, e.target.checked)} className="size-5 shrink-0 sm:size-4" />
              <span className="min-w-0 break-words">{s.title}</span>
            </label>
          ))}
        </fieldset>
      )}
      <textarea
        value={note}
        onChange={(e) => setNote(e.target.value)}
        placeholder="What you found (optional)"
        aria-label="What you found"
        maxLength={2000}
        rows={3}
        className="resize-y rounded-lg border border-line bg-surface px-2 py-1.5 text-caption outline-none focus:border-accent"
      />
      <div className="flex flex-wrap items-center gap-2">
        {sources.length > 0 && (
          <Button variant="danger" type="button" disabled={busy || wrong.length === 0} onClick={() => onSubmit(wrong, note)}>
            {busy ? "Saving…" : "Mark facts as disputed"}
          </Button>
        )}
        <Button variant="ghost" type="button" disabled={busy || wrong.length > 0} onClick={() => onSubmit([], note)}>
          {sources.length > 0 ? "The brief was right" : "Close the recheck"}
        </Button>
        <Button variant="cancel" type="button" onClick={onCancel}>Cancel</Button>
      </div>
    </div>
  );
}

function RequestInfoForm({ busy, onCancel, onSubmit }: {
  busy: boolean;
  onCancel: () => void;
  onSubmit: (note: string) => void;
}) {
  const [note, setNote] = useState("");
  return (
    <form onSubmit={(e) => { e.preventDefault(); onSubmit(note); }} className="flex flex-col gap-2.5">
      <p className="text-caption text-muted">
        The person who sent this sees your question on their Briefs page. The item stays pending, and the answer appears on it.
      </p>
      <textarea
        value={note}
        onChange={(e) => setNote(e.target.value)}
        placeholder="What evidence or clarification is needed?"
        aria-label="Requested information"
        required
        rows={4}
        className="resize-y rounded-lg border border-line bg-surface px-2 py-1.5 text-caption outline-none focus:border-accent"
      />
      <div className="flex items-center gap-2">
        <Button variant="primary" type="submit" disabled={busy || !note.trim()}>
          {busy ? "Saving…" : "Send question"}
        </Button>
        <Button variant="cancel" type="button" onClick={onCancel}>Cancel</Button>
      </div>
    </form>
  );
}
