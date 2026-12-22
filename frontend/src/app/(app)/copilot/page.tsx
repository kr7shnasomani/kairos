"use client";

import { useEffect, useRef, useState } from "react";
import { SUGGESTIONS, metaAnswer, type CopilotAnswer } from "@/lib/copilot";
import { synthesize } from "@/lib/api";
import { Answer, AnswerError, Thinking, SYNTHESIS_ENABLED } from "./_components/answer-card";
import { Composer } from "./_components/composer";
import { parseLocalDate } from "@/lib/utils";

import { Icon, LinkArrow } from "@/components/icon";
import { Button, InfoButton, KeepTags, PageIcon } from "@/components/ui";
interface Turn {
  id: number;
  query: string;
  asOf?: string;
  answer: CopilotAnswer | null;
  /** Set when retrieval or synthesis failed. The turn shows an error + retry —
   *  never a fabricated answer. */
  error?: string;
  /** Answer text streamed so far. PROVISIONAL — the safety gate can still replace the whole
   *  answer with a refusal, and safety-critical categories never stream at all. Held separately
   *  from `answer` so it is rendered as in-progress text and discarded once `answer` arrives. */
  streaming?: string;
}

// sessionStorage, not localStorage: the conversation should survive navigating away and back
// within a tab (the reported bug), but a closed tab or a fresh login is a clean slate rather
// than the last presenter's questions still sitting there.
const STORAGE_KEY = "kairos:copilot:turns";

export default function CopilotPage() {
  const [turns, setTurns] = useState<Turn[]>([]);
  const [hydrated, setHydrated] = useState(false);
  const [input, setInput] = useState("");
  const [asOf, setAsOf] = useState("");
  const endRef = useRef<HTMLDivElement>(null);
  const nextId = useRef(0);

  // Restored client-side only, after mount — reading sessionStorage during the initial
  // render would fight SSR hydration, since the server always renders the empty state.
  useEffect(() => {
    try {
      const raw = sessionStorage.getItem(STORAGE_KEY);
      const parsed: unknown = raw ? JSON.parse(raw) : [];
      // Only turns in the current shape: an older or hand-edited entry (answer without a sources
      // array) crashed the page on every load for the rest of the tab session.
      const restored: Turn[] = (Array.isArray(parsed) ? parsed : []).filter(
        (t): t is Turn =>
          !!t && typeof t === "object" && typeof (t as Turn).id === "number" && typeof (t as Turn).query === "string"
          && ((t as Turn).answer === null || Array.isArray((t as Turn).answer?.sources)),
      );
      if (restored.length > 0) {
        // A turn saved mid-flight restores stuck, and nothing re-triggers `run()` for it — two
        // shapes, both need catching. Retrieval hadn't even returned yet: `answer` is still
        // null. Retrieval returned but synthesis hadn't: `onSources` already replaced `answer`
        // with a partial CopilotAnswer carrying `is_synthesizing: true` (confirmed live — this
        // is the shape that actually gets saved in practice, since retrieval is fast and wins
        // the race almost every time). Either way it would render <Thinking/> forever without
        // this; convert both into a normal retryable error instead of a permanently stuck spinner.
        const settled = restored.map((t) =>
          (t.answer === null || t.answer.is_synthesizing) && !t.error
            ? { ...t, answer: null, error: "Interrupted: the answer was still being written when you left this page.", streaming: undefined }
            : t
        );
        // eslint-disable-next-line react-hooks/set-state-in-effect -- reading external sessionStorage state on mount is what effects are for
        setTurns(settled);
        nextId.current = Math.max(0, ...settled.map((t) => t.id + 1));
      }
    } catch {
      // Corrupt or unavailable storage — start with an empty conversation rather than throw.
    }
    setHydrated(true);
  }, []);

  // Guarded on `hydrated` so this can't fire on mount, before the restore above has applied,
  // and overwrite a saved conversation with the empty initial state.
  useEffect(() => {
    if (!hydrated) return;
    try {
      sessionStorage.setItem(STORAGE_KEY, JSON.stringify(turns));
    } catch {
      // Storage full or unavailable — the conversation still works in-memory, it just won't
      // survive navigation this time.
    }
  }, [turns, hydrated]);

  // One controller per running question, so New chat and leaving the page cancel the paid call
  // instead of letting it finish for nobody.
  const controllers = useRef(new Map<number, AbortController>());
  useEffect(() => {
    const running = controllers.current;
    return () => running.forEach((c) => c.abort());
  }, []);

  function newChat() {
    // nextId is deliberately NOT reset: reusing id 0 would let a late answer land under (and be
    // saved against) the new first question. With ids never reused, late callbacks are dropped.
    controllers.current.forEach((c) => c.abort());
    controllers.current.clear();
    setTurns([]);
  }

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [turns]);

  function run(id: number, q: string, at?: string) {
    setTurns((t) => t.map((turn) => (turn.id === id ? { ...turn, answer: null, error: undefined, streaming: undefined } : turn)));

    // "hello" / "what can you do?" are about the assistant, not the plant. Answering them
    // locally avoids a ~40 s synthesis call that would retrieve nothing relevant and come back
    // with a refusal or an answer stitched from unrelated documents. Plant questions are
    // untouched — metaAnswer returns null for anything it does not explicitly recognise.
    const meta = metaAnswer(q);
    if (meta) {
      setTurns((t) => t.map((turn) => (turn.id === id ? { ...turn, answer: meta } : turn)));
      return;
    }

    const controller = new AbortController();
    controllers.current.set(id, controller);
    synthesize(
      q,
      at,
      (partial) => {
        setTurns((t) => t.map((turn) => (turn.id === id ? { ...turn, answer: partial } : turn)));
      },
      // Progressive render. p95 synthesis is ~65 s against NVIDIA's shared endpoint, so without
      // this the operator watches a spinner for over a minute.
      //
      // `streaming_text` is held on the turn, NOT merged into `answer`: the backend can still
      // convert a finished answer into a refusal (and withholds text entirely for safety-critical
      // categories), so this text is provisional until the promise resolves. Rendering it as the
      // answer would show a claim the safety gate is about to retract.
      (accumulated) => {
        setTurns((t) => t.map((turn) => (turn.id === id ? { ...turn, streaming: accumulated } : turn)));
      },
      controller.signal,
    )
      .then((answer) => {
        setTurns((t) => t.map((turn) => (turn.id === id ? { ...turn, answer } : turn)));
      })
      .finally(() => controllers.current.delete(id))
      .catch((e: unknown) => {
        if (controller.signal.aborted) return; // cancelled on purpose: nothing to report
        // A timeout is a DOMException named TimeoutError whose own text is "signal timed out".
        const message =
          e instanceof DOMException && e.name === "TimeoutError"
            ? "No answer within 90 seconds. Try again."
            : e instanceof Error ? e.message : "Live data is unavailable.";
        setTurns((t) => t.map((turn) => (turn.id === id ? { ...turn, error: message } : turn)));
      });
  }

  // A question is still being answered: Send waits, so two paid calls never run at once.
  const inFlight = turns.some((t) => !t.error && (t.answer === null || t.answer.is_synthesizing));

  // The ref, not `inFlight`: a second click can land before the first one has re-rendered the page.
  function retry(t: Turn) {
    if (controllers.current.size === 0) run(t.id, t.query, t.asOf);
  }

  function ask(query: string) {
    const q = query.trim();
    if (!q || controllers.current.size > 0) return;
    const id = nextId.current++;
    // A date after today is not a point in history; ask about now instead of sending it.
    const today = new Date().toISOString().slice(0, 10);
    const at = asOf && asOf <= today ? asOf : undefined;
    setInput("");
    setTurns((t) => [...t, { id, query: q, asOf: at, answer: null }]);
    run(id, q, at);
  }

  const empty = turns.length === 0;

  return (
    <div data-testid="copilot-workspace" className="relative flex flex-col h-[calc(100dvh-64px)] lg:h-dvh w-full">
      {/* Its own row above the conversation, not floating over it: absolutely positioned, these
          two buttons covered the question and answer text whenever the conversation scrolled. */}
      <div className="page-actions relative flex shrink-0 justify-end gap-2 px-4 pt-3 sm:px-6">
        {/* New chat: only meaningful once there is a conversation to leave behind */}
        {!empty && (
          <Button
            type="button"
            onClick={newChat}
            aria-label="Start a new chat"
            className="gap-1.5 px-3 text-caption font-medium text-muted"
          >
            <Icon name="plus" size={14} />
            New chat
          </Button>
        )}
        <InfoButton label="About Copilot" className="right-4 sm:right-6">
          <p>
            Ask the knowledge base: every answer is built from governed source documents and shows its citations and confidence. On safety-critical parameters it refuses rather than guess.
          </p>
          <dl className="mt-4 space-y-3 border-t border-line pt-4 text-caption">
            <div>
              <dt className="font-semibold text-muted">Query scope</dt>
              <dd className="mt-0.5">{asOf ? `Knowledge valid on ${asOf}` : "Current governed knowledge"}</dd>
            </div>
            <div>
              <dt className="font-semibold text-muted">Conversation</dt>
              <dd className="mt-0.5"><span className="tabular">{turns.length}</span> {turns.length === 1 ? "question" : "questions"} in this session</dd>
            </div>
          </dl>
        </InfoButton>
      </div>

      {/* Conversation scrollable area */}
      <div data-testid="copilot-conversation" className="flex min-h-0 flex-1 flex-col overflow-y-auto">
          {empty ? (
            // The landing's hero voice: display headline with an accent second line,
            // then the suggested questions as a numbered cell mesh.
            <div className="mx-auto flex w-full max-w-3xl flex-1 flex-col justify-center px-4 py-10 sm:px-6">
              <h1 className="display flex items-center gap-3 text-hero text-ink"><PageIcon />Copilot</h1>
              {!SYNTHESIS_ENABLED && (
                <div className="mt-4 inline-flex items-center gap-1.5 self-start border border-[color-mix(in_srgb,var(--caution)_35%,var(--line))] bg-[color-mix(in_srgb,var(--caution)_8%,var(--surface))] px-3 py-1.5 text-caption text-caution">
                  <span className="size-1.5 shrink-0 bg-caution" aria-hidden="true" />
                  Showing source documents only. Written answers are switched off on this deployment.
                </div>
              )}
              <div className="mesh stagger mt-8 sm:grid-cols-2">
                {SUGGESTIONS.map((s, i) => (
                  <button
                    key={s}
                    onClick={() => ask(s)}
                    className="lp-cell flex items-start gap-3 bg-surface p-4 text-left text-body text-ink"
                  >
                    <span className="tabular pt-0.5 text-label text-accent" aria-hidden="true">{String(i + 1).padStart(2, "0")}</span>
                    {/* Asset tags never break at their hyphen ("P-" / "1101A?"). */}
                    <span className="flex-1">
                      <KeepTags text={s} />
                    </span>
                    <span className="text-muted"><LinkArrow /></span>
                  </button>
                ))}
              </div>
            </div>
          ) : (
            <div className="mx-auto w-full max-w-3xl flex-1 space-y-8 px-4 pt-4 pb-8 sm:px-6">
              {turns.map((t) => (
                <div key={t.id} className="flex flex-col gap-4">
                  {/* User bubble — right aligned */}
                  <div className="flex justify-end">
                    <div className="max-w-[80%] space-y-1">
                      <div className="rounded-2xl rounded-br-sm bg-accent px-4 py-3 text-sm leading-relaxed text-on-accent">
                        {t.query}
                      </div>
                      {t.asOf && (
                        <p className="ml-auto w-fit border border-line bg-surface px-2 py-0.5 text-label text-muted">
                          as of {parseLocalDate(t.asOf).toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" })}
                        </p>
                      )}
                    </div>
                  </div>

                  {/* Kairos avatar + answer */}
                  <div className="flex items-start gap-3">
                    {/* mt-2.5: centred on the first line of the reply (card p-4, or Thinking's py-3.5). */}
                    <div className="mt-2.5 grid size-8 shrink-0 place-items-center rounded-full bg-accent-soft">
                      <Icon name="chat-centered-text" className="size-4 text-accent" />
                    </div>
                    <div className="min-w-0 flex-1">
                      {t.error ? (
                        <AnswerError message={t.error} onRetry={inFlight ? undefined : () => retry(t)} />
                      ) : t.answer ? (
                        <Answer data={t.answer} query={t.query} streaming={t.streaming} onRetry={inFlight ? undefined : () => retry(t)} />
                      ) : (
                        <Thinking />
                      )}
                    </div>
                  </div>
                </div>
              ))}
              <div ref={endRef} />
            </div>
          )}
        </div>

        {/* Composer — pinned to bottom */}
        {/* Same structure as the conversation (max-w-3xl with the padding inside it), so the
            composer's edges line up with the messages instead of sitting 24 px wider on each side. */}
        <div className="shrink-0 border-t border-line bg-surface pb-4 pt-3">
          <div className="mx-auto max-w-3xl px-4 sm:px-6">
            <Composer
              value={input}
              onChange={setInput}
              onSubmit={() => ask(input)}
              asOf={asOf}
              onAsOfChange={setAsOf}
              busy={inFlight}
            />
            <p className="mt-2 text-center text-label text-muted" aria-live="polite">
              {/* Send is disabled while an answer is being written; say why where it can be seen. */}
              {inFlight ? "Send waits until the current answer is finished." : "Answers cite sources and refuse on safety-critical parameters."}
            </p>
          </div>
        </div>
      </div>
  );
}
