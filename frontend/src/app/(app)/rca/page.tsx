"use client";

import { Suspense, useRef, useState } from "react";
import { useSearchParams } from "next/navigation";
import { Button, PageHeader, RefusalCard } from "@/components/ui";
import { errorStatus, getRcaPack } from "@/lib/api";
import { useScrollReveal } from "@/lib/motion";
import { nowMs } from "@/lib/utils";
import { RCA_PRESETS } from "@/lib/rca";
import type { BriefSource, RcaPack } from "@/lib/types";
import { HypothesesPanel } from "./_components/hypotheses-panel";
import { InvestigationCard } from "./_components/investigation-card";
import { OperatingConditionsCard } from "./_components/operating-conditions-card";
import { PendingMocNotice, ResultHeader } from "./_components/result-header";
import { SupportingDocs } from "./_components/supporting-docs";
import { TimelineCard } from "./_components/timeline-card";
import { CardSkeleton } from "@/components/skeleton";

/** Most authoritative first, as in Supporting documents, so one page never lists them in two orders. */
function docsToBriefSources(pack: RcaPack): BriefSource[] {
  return [...(pack.supporting_documents ?? [])].sort((a, b) => a.authority_level - b.authority_level).map((d) => ({
    document_id: d.document_id,
    document_type: "document",
    title: d.title,
    authority_level: d.authority_level,
    relevant_excerpt: "",
    vault_url: null,
    is_quarantine: !!d.is_quarantine,
  }));
}

/** What went wrong, in words, and whether trying again can help. Every failure used to read
 *  "Could not assemble the RCA pack." with a Retry, including a 404 that can never succeed and a
 *  429 where Retry spends more of the demo budget. */
function describeFailure(e: unknown): { message: string; retry: boolean } {
  if (e instanceof Error && (e.name === "TimeoutError" || e.name === "AbortError")) {
    return { message: "No pack within 90 seconds. The analysis may still be running; try again in a minute.", retry: true };
  }
  const status = errorStatus(e);
  const message = e instanceof Error && e.message ? e.message : "Could not assemble the RCA pack.";
  return { message, retry: status === null || status >= 500 };
}

export default function RcaPage() {
  // `useSearchParams` needs a Suspense boundary; the form renders at once with the defaults.
  return (
    <Suspense>
      <RcaWorkspace />
    </Suspense>
  );
}

function RcaWorkspace() {
  // Deep links (`/rca?asset_id=HE-301&failure_code=TUBE-FOUL`) prefill the form; the non-conformance
  // queue's "Open RCA" used to land on the EQ-101 default whatever row it came from.
  const params = useSearchParams();
  const [asset, setAsset] = useState(() => params.get("asset_id") ?? "EQ-101");
  const [code, setCode] = useState(() => params.get("failure_code") ?? "SEAL-FAIL");
  // The local date: the UTC one kept "today" out of reach after local midnight in India.
  const [today] = useState(() => new Date(nowMs()).toLocaleDateString("en-CA"));
  const [incidentDate, setIncidentDate] = useState(today);
  const [includeQuarantine, setIncludeQuarantine] = useState(false);
  const [pack, setPack] = useState<RcaPack | null>(null);
  const [loading, setLoading] = useState(false);
  const [failure, setFailure] = useState<{ message: string; retry: boolean } | null>(null);
  // Latest request wins: a slower, older pack must not overwrite (or unset loading for) a newer one.
  const latest = useRef(0);

  function assemble(a = asset, c = code, d = incidentDate, q = includeQuarantine) {
    // Each run is a paid multi-call investigation: one at a time.
    if (loading) return;
    setAsset(a);
    setCode(c);
    setLoading(true);
    setPack(null);
    setFailure(null);
    const mine = ++latest.current;
    getRcaPack(a.trim(), c.trim(), `${d}T00:00:00Z`, q)
      .then((p) => { if (mine === latest.current) setPack(p); })
      .catch((e) => { if (mine === latest.current) setFailure(describeFailure(e)); })
      .finally(() => { if (mine === latest.current) setLoading(false); });
  }

  return (
    <div data-testid="rca-workspace" className="mx-auto max-w-[1400px]">
      <PageHeader title="RCA Workspace" info="Pick an asset and a failure and the system assembles the timeline of events, the documents that bear on it, and ranked hypotheses weighted by evidence authority, ready for an engineer to review. Nothing here is a verdict." />

      <form
        data-testid="rca-builder"
        onSubmit={(e) => { e.preventDefault(); assemble(); }}
        className="mt-6 rounded-xl border border-line bg-surface p-4 shadow-sm sm:p-5"
      >
        <div>
          <h2 className="text-sm font-semibold text-ink">Build an investigation pack</h2>
          <p className="mt-0.5 text-caption text-muted">Select the incident context to assemble evidence from connected systems.</p>
        </div>
        <div data-testid="rca-builder-fields" className="mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-[minmax(140px,0.7fr)_minmax(180px,1fr)_180px_auto] lg:items-end">
          <label className="grid gap-1">
            <span className="text-label font-semibold text-muted">Asset</span>
            <input
              value={asset}
              onChange={(e) => setAsset(e.target.value)}
              required
              maxLength={64}
              pattern=".*\S.*"
              title="An asset tag, such as EQ-101"
              className="tabular h-9 w-full rounded-lg border border-line bg-surface px-3 text-body outline-none focus:border-accent"
            />
          </label>
          <label className="grid gap-1">
            <span className="text-label font-semibold text-muted">Failure code</span>
            <input
              value={code}
              onChange={(e) => setCode(e.target.value)}
              required
              maxLength={200}
              pattern=".*\S.*"
              title="A failure code, such as SEAL-FAIL"
              className="tabular h-9 w-full rounded-lg border border-line bg-surface px-3 text-body outline-none focus:border-accent"
            />
          </label>
          <label className="grid gap-1">
            <span className="text-label font-semibold text-muted">Incident date</span>
            <input
              type="date"
              required
              value={incidentDate}
              onChange={(e) => setIncidentDate(e.target.value)}
              max={today}
              className="tabular h-9 w-full rounded-lg border border-line bg-surface px-3 text-body outline-none focus:border-accent"
            />
          </label>
          {/* Before the button in reading and tab order, so the option is met before the pack is built;
              on wide screens it still sits on its own row below. */}
          <label className="flex min-h-11 cursor-pointer items-center gap-2 text-caption text-muted sm:col-span-2 sm:min-h-0 lg:order-last lg:col-span-4 lg:mt-1">
            <input
              type="checkbox"
              checked={includeQuarantine}
              onChange={(e) => setIncludeQuarantine(e.target.checked)}
              className="size-3.5 rounded accent-accent"
            />
            Include unverified quarantine data (field observations, voice notes)
          </label>
          <Button variant="primary" type="submit" disabled={loading} className="sm:col-span-2 lg:col-span-1">
            Assemble RCA pack
          </Button>
        </div>

      <div className="mt-4 flex flex-col gap-2 border-t border-line pt-4 sm:flex-row sm:flex-wrap sm:items-center">
        <span className="text-label font-semibold text-muted">Example investigations</span>
        {RCA_PRESETS.map((p) => (
          <Button
            key={p.label}
            type="button"
            disabled={loading}
            onClick={() => assemble(p.asset_id, p.failure_code)}
            className="w-full justify-start sm:w-auto"
          >
            {p.label}
          </Button>
        ))}
      </div>
      </form>

      {loading && (
        <div className="mt-6">
          {/* The client budget for this call is 90s because the pack genuinely takes that long
              (synthesis over the whole timeline). Say so: an unexplained 90s skeleton reads as a hung page. */}
          <p className="border border-line bg-surface px-4 py-3 text-caption text-muted" role="status">
            Assembling the pack. Synthesis runs against the full evidence set and can take up to
            90 seconds.
          </p>
          {/* Shaped like the result: a header card, then the two columns. */}
          <div className="mt-3 space-y-6" aria-hidden="true">
            <CardSkeleton lines={2} />
            <div className="grid gap-6 lg:grid-cols-[3fr_2fr]">
              <CardSkeleton lines={9} />
              <CardSkeleton lines={9} />
            </div>
          </div>
        </div>
      )}

      {/* The error pattern used across pages: a title, the detail, then the primary action. */}
      {failure && (
        <section role="alert" className="mt-6 flex flex-col items-center gap-3 rounded-xl border border-line bg-surface px-4 py-8 text-center">
          <p className="text-body font-medium text-ink">Couldn&apos;t assemble the RCA pack.</p>
          <p className="text-caption text-muted">{failure.message}</p>
          {failure.retry && <Button variant="primary" onClick={() => assemble()}>Retry</Button>}
        </section>
      )}

      {pack && <RcaResult pack={pack} />}
    </div>
  );
}

function RcaResult({ pack }: { pack: RcaPack }) {
  const { ref: gridRef, revealed: gridRevealed } = useScrollReveal<HTMLDivElement>();
  const revealCls = (revealed: boolean) =>
    `min-w-0 transition-[opacity,transform] duration-500 ease-out ${revealed ? "translate-y-0 opacity-100" : "translate-y-3 opacity-0"}`;
  const briefSources = docsToBriefSources(pack);
  const docs = pack.supporting_documents ?? [];

  return (
    <div className="mt-6 space-y-6">
      <ResultHeader pack={pack} />
      <PendingMocNotice items={pack.pending_moc ?? []} />

      {pack.refused ? (
        <>
          <RefusalCard
            reason="This failure code is safety-critical and the evidence did not clear the gate, so no hypotheses are shown. The source documents and the event timeline are returned for engineer review."
            sources={briefSources}
            escalateTo="Reliability Engineer or Plant Safety Officer"
          />
          {/* The facts stay visible on a refusal: only the model's hypotheses are withheld. */}
          <div className="grid items-start gap-6 lg:grid-cols-[3fr_2fr]">
            <div className="min-w-0 space-y-6">
              <TimelineCard pack={pack} />
              <OperatingConditionsCard conditions={pack.operating_conditions} />
            </div>
            <div className="min-w-0"><SupportingDocs docs={docs} /></div>
          </div>
        </>
      ) : (
        <>
          {!pack.synthesis_available && (
            <div className="rounded-xl border border-[color-mix(in_srgb,var(--caution)_35%,var(--line))] bg-[color-mix(in_srgb,var(--caution)_8%,var(--surface))] px-4 py-3">
              <p className="text-caption text-ink">
                <span className="font-semibold">Timeline only.</span> The model did not return an
                analysis, so the event timeline and documents are shown without hypotheses.
              </p>
            </div>
          )}

          {/* Two column stacks. The hypotheses are the main output, so on a phone they come first
              instead of after every document. A timeline-only pack has none, so the facts take the
              full width rather than sitting beside an empty box that repeats the banner. */}
          <div ref={gridRef} data-testid="rca-result-grid" className={`grid items-start gap-6 ${pack.synthesis_available ? "lg:grid-cols-[3fr_2fr]" : ""} ${revealCls(gridRevealed)}`}>
            <div className="min-w-0 space-y-6">
              <InvestigationCard steps={pack.investigation ?? []} />
              <TimelineCard pack={pack} />
              <OperatingConditionsCard conditions={pack.operating_conditions} />
              <SupportingDocs docs={docs} />
            </div>
            {pack.synthesis_available && (
              <div className="order-first min-w-0 lg:order-none">
                <HypothesesPanel hypotheses={pack.hypotheses ?? []} dropped={pack.dropped_hypotheses ?? []} docs={docs} />
              </div>
            )}
          </div>
        </>
      )}
    </div>
  );
}
