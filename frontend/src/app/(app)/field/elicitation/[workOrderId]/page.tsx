"use client";

// Step-through micro-interview for a work order: answers feed the knowledge quarantine.
import { useEffect, useRef, useState } from "react";
import { useParams } from "next/navigation";
import { errorStatus, getElicitationQuestions, isNotFound, submitElicitationResponses } from "@/lib/api";
import { enqueueWrite } from "@/lib/idb";
import type { ElicitationQuestion } from "@/lib/types";
import { useFetch } from "@/lib/use-fetch";
import { cn, decodeSegment, plainError } from "@/lib/utils";
import { Button, ButtonLink, EmptyState, PageHeader } from "@/components/ui";

import { Icon } from "@/components/icon";
import { CardSkeleton } from "@/components/skeleton";

const INPUT_TEXT = "text-[16px] sm:text-body"; // 16px below sm, or iOS Safari zooms in on focus

function QuestionCard({
  question,
  answer,
  onChange,
}: {
  question: ElicitationQuestion;
  answer: string;
  onChange: (v: string) => void;
}) {
  if (question.question_type === "multiple_choice" && question.options) {
    return (
      <div className="flex flex-col gap-2.5" role="group" aria-label={question.question_text}>
        {question.options.map((opt) => (
          <label
            key={opt}
            className={cn(
              "flex min-h-[56px] cursor-pointer items-center gap-3 rounded-xl border px-4 py-3 transition-colors focus-within:outline-2 focus-within:outline-accent",
              INPUT_TEXT,
              answer === opt
                ? "border-accent bg-[color-mix(in_srgb,var(--accent)_8%,transparent)] font-semibold text-accent"
                : "border-line bg-surface hover:border-[color-mix(in_srgb,var(--accent)_35%,var(--line))]",
            )}
          >
            <input
              type="radio"
              name={`q-${question.question_id}`}
              value={opt}
              checked={answer === opt}
              onChange={() => onChange(opt)}
              className="sr-only"
            />
            <span
              className={cn(
                "grid size-5 shrink-0 place-items-center rounded-full border-2 transition-colors",
                answer === opt ? "border-accent bg-accent" : "border-line bg-surface",
              )}
              aria-hidden="true"
            >
              {answer === opt && <span className="size-2 rounded-full bg-on-accent" />}
            </span>
            {opt}
          </label>
        ))}
      </div>
    );
  }

  return (
    <textarea
      value={answer}
      onChange={(e) => onChange(e.target.value)}
      placeholder="Describe your observation…"
      rows={5}
      aria-label={question.question_text}
      className={cn("w-full resize-none rounded-xl border border-line bg-surface px-4 py-3 leading-relaxed outline-none transition-colors focus-visible:border-accent", INPUT_TEXT)}
    />
  );
}

/** The device has no connection: the browser says so, or fetch never reached the network (`TypeError`).
 *  A slow server is not offline: it may still be saving, so queueing that request replayed it as a
 *  duplicate. A timeout is reported instead, and resubmitting is safe because of the submission id. */
function isOffline(err: unknown): boolean {
  return (typeof navigator !== "undefined" && navigator.onLine === false) || err instanceof TypeError;
}

/** The id on one line: its hyphens are break points, so "WO-DEMO-0040" split as "WO-" and "DEMO-0040". */
function WoId({ id }: { id: string }) {
  return <span className="whitespace-nowrap">{id}</span>;
}

export default function ElicitationPage() {
  const workOrderId = decodeSegment(useParams<{ workOrderId: string }>().workOrderId);
  const state = useFetch(() => getElicitationQuestions(workOrderId), [workOrderId]);
  const [step, setStep] = useState(0);
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const [submitted, setSubmitted] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [queued, setQueued] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);
  // One id for this interview, so a retry or an offline replay is answered with the first result.
  const [submissionId] = useState(() => crypto.randomUUID());
  const questionRef = useRef<HTMLHeadingElement>(null);
  const moved = useRef(false);

  // Next disables itself on the empty new question, which dropped focus to <body>; move it to the
  // question instead, which also reads it out. Not on first load, where focus stays where it was.
  useEffect(() => {
    if (moved.current) questionRef.current?.focus();
  }, [step]);

  const header = (
    <PageHeader
      compact
      className="mb-6"
      title="Knowledge Capture"
      lede="A few short questions about this job, so what the person who did it knows stays with the plant. Your answers are reviewed by an engineer before anyone relies on them."
    />
  );

  function frame(content: React.ReactNode) {
    return (
      <div data-testid="elicitation-workspace" className="mx-auto max-w-[1400px]">
        {header}
        {content}
      </div>
    );
  }

  if (state.status === "loading") {
    return frame(<CardSkeleton lines={6} label="Loading questions" />);
  }
  if (state.status === "error" && isNotFound(state.error)) {
    return frame(<EmptyState message={<>There are no questions for work order <WoId id={workOrderId} />.</>} action={{ label: "Back to briefs", href: "/briefs" }} />);
  }
  if (state.status === "error") {
    return frame(
      <div className="flex flex-col items-center gap-3 rounded-2xl border border-line bg-surface px-5 py-10 text-center shadow-sm">
        <p role="alert" className="text-body text-muted">The questions could not be loaded. {plainError(state.error)}</p>
        <Button onClick={state.retry}>Retry</Button>
      </div>,
    );
  }

  const session = state.data;
  const questions = session?.questions ?? [];
  if (session?.status === "completed" && !submitted) {
    return frame(<EmptyState message={<>The questions for work order <WoId id={workOrderId} /> have already been answered.</>} action={{ label: "Back to briefs", href: "/briefs" }} />);
  }
  if (!questions.length) {
    return frame(<EmptyState message={<>The questions for work order <WoId id={workOrderId} /> are not ready yet. Check back after the job is closed out.</>} action={{ label: "Back to briefs", href: "/briefs" }} />);
  }

  if (submitted) {
    return frame(
      <section aria-label="Responses" className="mx-auto max-w-xl rounded-2xl border border-line bg-surface px-5 py-8 text-center shadow-sm sm:px-8">
        <div
          className={cn(
            "mx-auto grid size-14 place-items-center rounded-full",
            queued ? "bg-[color-mix(in_srgb,var(--caution)_14%,transparent)]" : "bg-[color-mix(in_srgb,var(--verified)_12%,transparent)]",
          )}
        >
          <Icon name={queued ? "warning-circle" : "check"} className={cn("size-7", queued ? "text-caution" : "text-verified")} />
        </div>
        <h2 className="mt-4 text-title font-semibold">{queued ? "Responses saved on this device" : "Responses submitted"}</h2>
        <p className="mt-2 text-body leading-relaxed text-muted">
          {queued
            ? "You're offline. The answers are stored on this device and will be sent the next time Kairos is open here with a connection. Do not sign out before then."
            : "Your answers are in the review queue. An engineer reviews them before they become governed knowledge."}
        </p>
        <ButtonLink className="mt-5" href="/briefs">Back to briefs</ButtonLink>
      </section>,
    );
  }

  const current = questions[step]!;
  const isLast = step === questions.length - 1;
  const currentAnswer = answers[current.question_id] ?? "";
  const answered = Object.values(answers).filter((a) => a.trim()).length;

  function goTo(next: number) {
    moved.current = true;
    setStep(next);
  }

  async function advance() {
    if (!isLast) {
      goTo(step + 1);
      return;
    }
    setSubmitting(true);
    // Positional + text, the shape the backend stores against the session's question list — also what
    // the offline queue replays, so a queued submission lands identically.
    const responses = questions
      .map((q, question_index) => ({ question_index, question: q.question_text, answer: answers[q.question_id] ?? "" }))
      .filter((r) => r.answer.trim());
    setSubmitError(null);
    try {
      await submitElicitationResponses(workOrderId, responses, submissionId);
      setSubmitted(true);
    } catch (err) {
      if (!isOffline(err)) {
        // `as Error`: a timeout is a DOMException, which plainError reads by `name` like any Error.
        const status = errorStatus(err);
        setSubmitError(
          status === null || status >= 500
            ? `The answers were not confirmed as saved. ${plainError(err as Error)} They are still here: submit again in a moment.`.replace(/\s+/g, " ")
            : `The answers were not saved. ${plainError(err as Error)}`,
        );
        return;
      }
      try {
        await enqueueWrite(`/elicitation/${encodeURIComponent(workOrderId)}/responses`, "POST", { responses, submission_id: submissionId }, `work order ${workOrderId}`);
        setQueued(true);
        setSubmitted(true);
      } catch {
        setSubmitError("You're offline and this device could not store the answers. Keep this screen open and submit again once connected.");
      }
    } finally {
      setSubmitting(false);
    }
  }

  return frame(
    <>
      <div
        className="mb-5 flex items-center gap-2 rounded-xl border border-line bg-surface px-4 py-3 shadow-sm"
        role="progressbar"
        aria-valuenow={step + 1}
        aria-valuemin={1}
        aria-valuemax={questions.length}
        aria-label={`Question ${step + 1} of ${questions.length}`}
      >
        {questions.map((_, i) => (
          <span
            key={i}
            className={cn(
              "rounded-full transition-[width,background-color] duration-300 ease-out",
              i === step ? "size-3 bg-accent" : i < step ? "size-2 bg-verified" : "size-2 bg-line",
            )}
          />
        ))}
        <span className="ml-1 text-caption text-muted">
          {step + 1} of {questions.length}
        </span>
      </div>

      <div data-testid="elicitation-layout" className="grid items-start gap-5 lg:grid-cols-[minmax(0,1fr)_280px]">
        <section data-testid="elicitation-question" aria-label="Question" className="min-w-0 rounded-2xl border border-line bg-surface p-4 shadow-sm sm:p-6">
          <div className="sm:min-h-[320px]">
            {current.context && (
              <div className="mb-4 rounded-lg border border-line bg-surface-2 px-3 py-2.5">
                <p className="text-caption leading-relaxed text-muted">
                  <span className="font-semibold text-ink">Context: </span>
                  {current.context}
                </p>
              </div>
            )}

            <h2 ref={questionRef} tabIndex={-1} className="text-title font-semibold leading-snug outline-none">
              {current.question_text}
            </h2>

            <div className="mt-5">
              <QuestionCard
                question={current}
                answer={currentAnswer}
                onChange={(v) => setAnswers((a) => ({ ...a, [current.question_id]: v }))}
              />
            </div>
          </div>

          {submitError && <p role="alert" className="mt-4 text-caption leading-relaxed text-danger">{submitError}</p>}
          <div className="mt-6 flex items-center gap-3">
            {step > 0 && (
              <Button variant="ghost" onClick={() => goTo(Math.max(0, step - 1))} disabled={submitting} className="min-h-[52px] px-5 text-subtitle">
                Back
              </Button>
            )}
            <Button variant="primary" onClick={advance} disabled={!currentAnswer.trim() || submitting} className="min-h-[52px] flex-1 text-subtitle">
              {isLast ? (submitting ? "Submitting…" : "Submit responses") : "Next"}
            </Button>
          </div>
        </section>

        <aside data-testid="elicitation-context" className="rounded-xl border border-line bg-surface p-4 shadow-sm lg:sticky lg:top-6">
          <p className="text-label font-semibold text-muted">Work order</p>
          <p className="tabular mt-1 break-all text-title font-semibold">{workOrderId}</p>
          <div className="mt-4 border-t border-line pt-4">
            <p className="text-label font-semibold text-ink">Session progress</p>
            <p className="mt-1.5 text-caption text-muted">Question {step + 1} of {questions.length}, {answered} answered</p>
          </div>
          <div className="mt-4 border-t border-line pt-4">
            <p className="text-label font-semibold text-ink">Works offline</p>
            <p className="mt-1.5 text-caption leading-relaxed text-muted">If this device is offline when you submit, the answers are stored on it and sent the next time Kairos is open with a connection.</p>
          </div>
        </aside>
      </div>
    </>,
  );
}
