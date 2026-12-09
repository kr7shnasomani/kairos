"use client";

import { useEffect, useMemo, useState } from "react";
import { useParams } from "next/navigation";
import Link from "next/link";
import {
  getOffboarding,
  getOffboardingQuestions,
  isNotFound,
  submitOffboardingResponses,
} from "@/lib/api";
import type { OffboardingProgramme, OffboardingSessionItem } from "@/lib/types";
import { cn, decodeSegment, plainError } from "@/lib/utils";
import { useFetch } from "@/lib/use-fetch";
import { Button, ButtonLink, EmptyState, NotFoundState, PageHeader, StatusBadge } from "@/components/ui";
import { CardSkeleton } from "@/components/skeleton";
import { RouteSkeleton } from "@/components/route-skeleton";
import { DemoGate } from "@/components/demo-gate";
import { routeAllowed, useIsDemo, useRole } from "@/components/use-role";
import { familyLabel, retirementTiming, shortDate } from "../_lib/format";
import { breakAfterAt } from "../_lib/break-after-at";

import { Icon } from "@/components/icon";

type Answers = Record<number, string>;

// Session list panel: selects an item in-page (all items belong to one programme).
function SessionList({
  items,
  activeId,
  onSelect,
}: {
  items: OffboardingSessionItem[];
  activeId: string;
  onSelect: (id: string) => void;
}) {
  return (
    <ol className="flex gap-1 overflow-x-auto pb-1 lg:flex-col lg:overflow-visible lg:pb-0">
      {items.map((s) => (
        <li key={s.id} className="shrink-0 lg:w-full">
          <button
            type="button"
            onClick={() => onSelect(s.id)}
            aria-current={s.id === activeId ? "step" : undefined}
            className={cn(
              "flex min-h-11 w-full min-w-48 items-center gap-3 rounded-lg px-3 py-2.5 text-left text-body transition-colors lg:min-w-0",
              s.id === activeId
                ? "bg-accent-soft font-semibold text-accent-on-soft"
                : "text-muted hover:bg-surface-2 hover:text-ink",
            )}
          >
            <span className="tabular text-label">Session {s.session_number}</span>
            <span className="min-w-0 flex-1 truncate">{familyLabel(s.equipment_family)}</span>
            {s.status === "completed" ? (
              <Icon name="check" className="size-3.5 shrink-0 text-verified" />
            ) : (
              <span className={cn("size-1.5 shrink-0 rounded-full", s.status === "questions_ready" ? "bg-accent" : "bg-line")} />
            )}
            {/* The icon and dots are aria-hidden, so the state is read from this text. */}
            <span className="sr-only">
              {s.status === "completed" ? ", completed" : s.status === "questions_ready" ? ", ready to answer" : ", not ready yet"}
            </span>
          </button>
        </li>
      ))}
    </ol>
  );
}

// Interview panel for a questions_ready session item. Off-boarding questions are positional
// free-text strings; answers are keyed by question index and held by the page, so switching to
// another session and back keeps what was typed.
function Interview({
  programme,
  item,
  questions,
  answers,
  onAnswer,
  onDone,
}: {
  programme: OffboardingProgramme;
  item: OffboardingSessionItem;
  questions: string[];
  answers: Answers;
  onAnswer: (index: number, value: string) => void;
  onDone: () => void;
}) {
  const [submitted, setSubmitted] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // The API fences demo writes to showcase programmes; say so instead of offering a form it refuses.
  const realProgramme = !programme.personnel_id.startsWith("DEMO-");

  const answeredCount = questions.filter((_, i) => (answers[i] ?? "").trim()).length;
  const allAnswered = answeredCount === questions.length;
  const answeredPct = questions.length > 0 ? Math.round((answeredCount / questions.length) * 100) : 0;

  async function submit() {
    setSubmitting(true);
    setError(null);
    const responses = questions.map((_, i) => ({ question_index: i, answer: (answers[i] ?? "").trim() }));
    try {
      await submitOffboardingResponses(programme.id, item.id, responses);
      setSubmitted(true);
    } catch (err) {
      // The server's reason (already answered, the demo fence) is what the expert needs to see.
      setError(`The responses were not saved. ${plainError(err as Error)}`);
    } finally {
      setSubmitting(false);
    }
  }

  if (submitted) {
    return (
      <div className="flex flex-col items-center gap-4 rounded-xl border border-line bg-surface px-5 py-16 text-center shadow-sm">
        <div className="grid size-14 place-items-center rounded-full bg-[color-mix(in_srgb,var(--verified)_12%,transparent)]">
          <Icon name="check" className="size-7 text-verified" />
        </div>
        <h2 className="text-subtitle font-semibold">Session complete</h2>
        <p className="max-w-sm text-body text-muted">
          The answers are in the review queue. An engineer verifies them before they become governed knowledge.
        </p>
        <Button variant="ghost" onClick={onDone}>Back to the programme</Button>
      </div>
    );
  }

  return (
    <div data-testid="offboarding-interview" className="flex flex-col gap-6">
      <div className="rounded-xl border border-line bg-surface p-4 shadow-sm sm:p-5">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div className="min-w-0">
            <p className="text-label font-semibold text-muted">{familyLabel(item.equipment_family)}</p>
            <h2 className="mt-0.5 text-title font-semibold">Session {item.session_number}: Expert Interview</h2>
          </div>
          <span className="text-caption font-medium text-muted">
            <span className="tabular">{answeredCount}</span> of <span className="tabular">{questions.length}</span> answered
          </span>
        </div>
        <div
          className="mt-3 h-1.5 overflow-hidden bg-line"
          role="progressbar"
          aria-label="Questions answered"
          aria-valuemin={0}
          aria-valuemax={questions.length}
          aria-valuenow={answeredCount}
        >
          <div className="h-full bg-accent transition-[width] duration-300 ease-out" style={{ width: `${answeredPct}%` }} />
        </div>
        <p className="mt-3 text-label text-muted">The answers go to the review queue, where an engineer verifies them before promotion.</p>
      </div>

      <DemoGate when={realProgramme}>
        <div className="flex flex-col gap-4">
          {questions.map((q, i) => (
            <div key={i} className="rounded-xl border border-line bg-surface p-4 shadow-sm sm:p-5">
              <p className="text-label font-bold uppercase tracking-[0.1em] text-muted">Question {i + 1} of {questions.length}</p>
              <label htmlFor={`answer-${item.id}-${i}`} className="mt-1 block text-subtitle font-semibold leading-snug">{q}</label>
              <textarea
                id={`answer-${item.id}-${i}`}
                value={answers[i] ?? ""}
                onChange={(e) => onAnswer(i, e.target.value)}
                placeholder="Describe what you know about this"
                rows={3}
                maxLength={4000}
                className="mt-3 min-h-28 w-full resize-y rounded-lg border border-line bg-surface px-3 py-2.5 text-[16px] leading-relaxed outline-none focus-visible:border-accent sm:text-body"
              />
            </div>
          ))}
        </div>

        {error && <p role="alert" className="text-body text-danger">{error}</p>}
        <Button variant="primary" onClick={submit} disabled={!allAnswered || submitting} className="h-[48px] w-full">
          {submitting ? "Submitting…" : "Submit session responses"}
        </Button>
      </DemoGate>
      {realProgramme && <DemoNote />}
    </div>
  );
}

/** Rendered under a fenced form for the demo account; nothing for anyone else. */
function DemoNote() {
  const demo = useIsDemo();
  if (!demo) return null;
  return <p className="text-caption text-muted">The demo account can answer only showcase programmes. This one is a real expert&apos;s.</p>;
}

function SessionSummary({ item, canReview }: { item: OffboardingSessionItem; canReview: boolean }) {
  const completed = item.status === "completed";
  const when = shortDate(completed ? item.completed_at : item.scheduled_for);
  return (
    <div className="rounded-xl border border-line bg-surface p-6 shadow-sm">
      <p className="text-label font-semibold text-muted">{familyLabel(item.equipment_family)}</p>
      <h2 className="mt-0.5 text-title font-semibold">Session {item.session_number}</h2>
      <div className="mt-3 flex flex-wrap items-center gap-3">
        {completed ? (
          <StatusBadge tone="verified">Completed</StatusBadge>
        ) : (
          <StatusBadge tone="neutral">Questions not generated yet</StatusBadge>
        )}
        {when && <span className="text-body text-muted">{completed ? `Answered ${when}` : `Scheduled for ${when}`}</span>}
      </div>
      {completed && canReview && (
        <ButtonLink variant="ghost" className="mt-4" href="/governance/quarantine?type=offboarding_response">
          Open the review queue
        </ButtonLink>
      )}
    </div>
  );
}

export default function OffboardingSessionPage() {
  // The route folder is [sessionId], but the value is a *programme* id.
  const programmeId = decodeSegment(useParams<{ sessionId: string }>().sessionId);
  const [refreshKey, setRefreshKey] = useState(0);
  const state = useFetch(() => getOffboarding(programmeId), [programmeId, refreshKey]);
  const questionsState = useFetch(() => getOffboardingQuestions(programmeId), [programmeId, refreshKey]);
  const [selectedId, setSelectedId] = useState<string>("");
  const [drafts, setDrafts] = useState<Record<string, Answers>>({});
  const role = useRole();

  const programme = state.status === "live" ? state.data : null;
  const items = useMemo(() => programme?.session_items ?? [], [programme]);
  const unsaved = Object.values(drafts).some((a) => Object.values(a).some((v) => v.trim()));

  // Typed answers live only in this tab; warn before a reload or close throws them away.
  useEffect(() => {
    if (!unsaved) return;
    const warn = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [unsaved]);

  const header = (
    <PageHeader
      compact
      className="mb-5"
      title="Expert Handover"
      lede="Answer this expert's knowledge sessions one at a time. Each submitted session goes to the review queue, where an engineer verifies it before anyone relies on it."
    />
  );
  const backLink = (
    <Link href="/offboarding" className="mb-4 inline-flex min-h-11 items-center gap-1 text-body text-muted hover:text-ink focus-visible:outline-2 focus-visible:outline-accent">
      <Icon name="caret-left" className="size-4" />
      Expert Handovers
    </Link>
  );

  if (state.status === "loading") return <RouteSkeleton />;

  if (state.status === "error" || !programme) {
    const notFound = state.status === "live" || isNotFound(state.status === "error" ? state.error : null);
    return (
      <div className="mx-auto max-w-[1400px]">
        {backLink}
        {header}
        {notFound ? (
          <NotFoundState what="handover programme" id={programmeId} back={{ label: "All handovers", href: "/offboarding" }} />
        ) : (
          <div className="flex flex-col items-center gap-3 rounded-xl border border-line bg-surface px-5 py-10 text-center shadow-sm">
            <p role="alert" className="text-body text-muted">The programme could not be loaded. {plainError(state.error)}</p>
            <Button variant="ghost" onClick={state.retry}>Retry</Button>
          </div>
        )}
      </div>
    );
  }

  // Derive the active session during render: honour an explicit selection, else
  // default to the first ready item, else the first item. (No setState-in-effect.)
  const activeId =
    selectedId && items.some((s) => s.id === selectedId)
      ? selectedId
      : (items.find((s) => s.status === "questions_ready") ?? items[0])?.id ?? "";
  const active = items.find((s) => s.id === activeId);
  const activeQuestions = active && questionsState.status === "live" ? (questionsState.data[active.id] ?? []) : [];
  const completedSessions = items.filter((item) => item.status === "completed").length;
  const programmePct = items.length > 0 ? Math.round((completedSessions / items.length) * 100) : 0;
  const retirement = retirementTiming(programme.retirement_date);

  let panel: React.ReactNode;
  if (!active) {
    panel = <EmptyState message="This programme has no sessions yet." />;
  } else if (active.status !== "questions_ready") {
    panel = <SessionSummary item={active} canReview={role !== null && routeAllowed("/governance", role)} />;
  } else if (questionsState.status === "loading") {
    panel = <CardSkeleton lines={6} label="Loading the questions" />;
  } else if (questionsState.status === "error") {
    panel = (
      <div className="flex flex-col items-center gap-3 rounded-xl border border-line bg-surface px-5 py-10 text-center shadow-sm">
        <p role="alert" className="text-body text-muted">The questions for session {active.session_number} could not be loaded. {plainError(questionsState.error)}</p>
        <Button variant="ghost" onClick={questionsState.retry}>Retry</Button>
      </div>
    );
  } else if (activeQuestions.length === 0) {
    panel = <SessionSummary item={{ ...active, status: "pending" }} canReview={false} />;
  } else {
    panel = (
      <Interview
        key={active.id}
        programme={programme}
        item={active}
        questions={activeQuestions}
        answers={drafts[active.id] ?? {}}
        onAnswer={(i, v) => setDrafts((d) => ({ ...d, [active.id]: { ...d[active.id], [i]: v } }))}
        onDone={() => {
          setDrafts((d) => ({ ...d, [active.id]: {} }));
          setRefreshKey((k) => k + 1);
        }}
      />
    );
  }

  return (
    <div data-testid="offboarding-session-workspace" className="mx-auto max-w-[1400px]">
      {backLink}
      {header}

      <section data-testid="offboarding-profile-header" aria-label="Expert" className="overflow-hidden rounded-xl border border-line bg-surface shadow-sm">
        <div className="flex flex-wrap items-center gap-4 p-4 sm:p-5">
          <span aria-hidden="true" className="tabular grid size-12 shrink-0 place-items-center rounded-full bg-accent-soft text-body font-bold text-accent-on-soft">{emailInitials(programme.personnel_email)}</span>
          <div className="min-w-0 flex-1">
            <h2 className="wrap-anywhere text-title font-semibold text-ink">{breakAfterAt(programme.personnel_email)}</h2>
            <p className="mt-0.5 text-label text-muted">
              {retirement ? `${retirement.label}, ${retirement.relative}` : "Retirement date unavailable"}
            </p>
          </div>
          <div className="basis-full sm:basis-auto sm:min-w-40">
            <p className="text-caption font-semibold text-ink">
              <span className="tabular">{completedSessions}</span> of <span className="tabular">{items.length}</span> sessions
            </p>
            <div
              className="mt-2 h-1.5 overflow-hidden bg-line"
              role="progressbar"
              aria-label="Sessions captured"
              aria-valuemin={0}
              aria-valuemax={items.length}
              aria-valuenow={completedSessions}
            >
              <div className="h-full bg-accent transition-[width] duration-300 ease-out" style={{ width: `${programmePct}%` }} />
            </div>
            <p className="mt-1 text-right text-label text-muted"><span className="tabular">{programmePct}%</span> captured</p>
          </div>
        </div>
      </section>

      {/* A base column template keeps the track at the container width; without it the implicit
          track grew to the session list's min-content width (about 1,200 px) below lg. */}
      <div className="mt-5 grid grid-cols-[minmax(0,1fr)] gap-5 lg:grid-cols-[260px_minmax(0,1fr)] lg:items-start">
        <aside data-testid="offboarding-session-navigation" aria-label="Knowledge sessions" className="min-w-0 rounded-xl border border-line bg-surface p-3 shadow-sm lg:sticky lg:top-6">
          <p className="mb-2 px-2 text-label font-bold uppercase tracking-[0.1em] text-muted">Knowledge sessions</p>
          <SessionList items={items} activeId={activeId} onSelect={setSelectedId} />
        </aside>

        <div className="min-w-0">{panel}</div>
      </div>
    </div>
  );
}

function emailInitials(email: string) {
  const parts = email.split("@")[0].split(/[^a-z0-9]+/i).filter(Boolean);
  return (parts.length > 1 ? parts.map((part) => part[0]).join("") : parts[0]?.slice(0, 2) || "?").slice(0, 2).toUpperCase();
}
