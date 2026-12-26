"use client";

import Link from "next/link";
import { useState } from "react";
import { answerInfoRequest, getWaitingForMe } from "@/lib/api";
import type { WaitingForMe } from "@/lib/types";
import { useFetch } from "@/lib/use-fetch";
import { plainError } from "@/lib/utils";
import { Button, ButtonLink } from "./ui";
import { Panel } from "./ui-card";
import { routeAllowed, useMe } from "./use-role";

const NOTHING: WaitingForMe = { interviews: [], info_requests: [] };

/** Read by the page, beside its briefs: read after them, the box came late and pushed the list down. */
export function useWaiting() {
  const me = useMe();
  const mine = !!me && routeAllowed("/field", me.role);
  const [answered, setAnswered] = useState(0);
  const state = useFetch<WaitingForMe>(
    () => (mine ? getWaitingForMe() : Promise.resolve({ data: NOTHING, source: "live" })), [mine, answered], "waiting-for-me",
  );
  return { state, onAnswered: () => setAnswered((n) => n + 1) };
}

/** Interviews and reviewer questions only the signed-in person can answer, above their briefs. Nothing
 *  waiting shows nothing: most visits have none. */
export function WaitingForYou({ state, onAnswered }: ReturnType<typeof useWaiting>) {
  if (state.status === "error") {
    return (
      <Panel className="mt-6" title="Waiting for You">
        <div className="flex flex-wrap items-center gap-3 p-4 sm:px-5">
          <p className="text-caption text-muted">Could not load what is waiting for you.</p>
          <Button onClick={state.retry}>Retry</Button>
        </div>
      </Panel>
    );
  }
  const data = state.status === "live" ? state.data : state.last;
  if (!data || data.interviews.length + data.info_requests.length === 0) return null;
  return (
    <Panel className="mt-6" title="Waiting for You">
      <ul className="divide-y divide-line">
        {data.info_requests.map((r) => (
          <Question key={r.item_id} request={r} onAnswered={onAnswered} />
        ))}
        {data.interviews.map((i) => (
          <li key={i.work_order_id} className="flex flex-wrap items-center justify-between gap-3 p-4 sm:px-5">
            <div className="min-w-0">
              <p className="text-body font-semibold text-pretty text-ink">
                {i.question_count} short question{i.question_count === 1 ? "" : "s"} about a finished job
              </p>
              <p className="text-caption break-words text-muted">
                Work order <span className="tabular">{i.work_order_id}</span>{i.asset_id && <>, <span className="tabular">{i.asset_id}</span></>}
              </p>
            </div>
            <ButtonLink href={`/field/elicitation/${encodeURIComponent(i.work_order_id)}`}>Answer the questions</ButtonLink>
          </li>
        ))}
      </ul>
    </Panel>
  );
}

function Question({ request, onAnswered }: { request: WaitingForMe["info_requests"][number]; onAnswered: () => void }) {
  const [answer, setAnswer] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const fieldId = `answer-${request.item_id}`;

  async function send(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await answerInfoRequest(request.item_id, answer.trim());
      onAnswered();
    } catch (err) {
      setError(`Could not send your answer. ${plainError(err as Error)}`);
      setBusy(false);
    }
  }

  return (
    <li className="p-4 sm:px-5">
      <form onSubmit={send} className="flex flex-col gap-2">
        <label htmlFor={fieldId} className="whitespace-pre-wrap break-words text-body font-semibold text-ink">
          {request.questions.join("\n")}
        </label>
        <p className="line-clamp-2 break-words text-caption text-muted">
          About what you sent{request.asset_id && (
            <> on <Link href={`/assets/${encodeURIComponent(request.asset_id)}`} className="tabular text-link">{request.asset_id}</Link></>
          )}: {request.content}
        </p>
        {/* 16px below sm, or iOS Safari zooms in on focus. */}
        <textarea
          id={fieldId}
          value={answer}
          onChange={(e) => setAnswer(e.target.value)}
          rows={2}
          maxLength={4000}
          required
          aria-describedby={error ? `${fieldId}-error` : undefined}
          className="resize-y border border-line bg-surface px-3 py-2 text-[16px] text-ink outline-none focus:border-accent sm:text-body"
        />
        {error && <p id={`${fieldId}-error`} role="alert" className="text-caption text-danger">{error}</p>}
        <div><Button type="submit" disabled={busy || !answer.trim()}>{busy ? "Sending…" : "Send answer"}</Button></div>
      </form>
    </li>
  );
}
