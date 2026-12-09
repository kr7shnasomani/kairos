"use client";

import { useMemo } from "react";
import { BarList } from "@/components/charts/bar-list";
import { AuthorityBadge, RefusalCard, SourceChip, StatusBadge } from "@/components/ui";
import { Card, CardDescription, CardHeader, CardTitle } from "@/components/ui-card";
import { Icon } from "@/components/icon";
import { fmtNum } from "@/lib/format";
import type { AuthorityLevel, RcaHypothesis, RcaSupportingDoc } from "@/lib/types";


/** Ranked hypotheses: BarList of evidence weights + per-hypothesis detail rows. Each cited source
 *  carries its AuthorityBadge, looked up in the pack's documents (every cited id is in that set). */
export function HypothesesPanel({ hypotheses, dropped = [], docs = [] }: { hypotheses: RcaHypothesis[]; dropped?: RcaHypothesis[]; docs?: RcaSupportingDoc[] }) {
  const authority = useMemo(() => new Map(docs.map((d) => [d.document_id, d.authority_level])), [docs]);
  const ranked = useMemo(
    () => [...(hypotheses ?? [])].sort((a, b) => (b.evidence_weight ?? 0) - (a.evidence_weight ?? 0)),
    [hypotheses],
  );
  const bars = useMemo(
    () =>
      ranked
        .filter((h) => !h.refused)
        // Labelled by rank, matching the "#1" rows below: hypothesis text cut to fit the axis read
        // "Same first sixt…" twice and could not be told apart.
        .map((h) => ({
          label: `#${ranked.indexOf(h) + 1}`,
          value: h.evidence_weight ?? 0,
        })),
    [ranked],
  );

  return (
    <Card className="overflow-hidden shadow-sm">
      <CardHeader className="border-b border-line p-4 sm:px-5">
        <CardTitle className="text-sm">Ranked hypotheses</CardTitle>
        <CardDescription>Evidence weight indicates support, not certainty.</CardDescription>
      </CardHeader>
      {ranked.length === 0 ? (
        <div className="p-4 sm:p-5">
          <p className="text-caption text-muted">No hypotheses were generated from this evidence.</p>
        </div>
      ) : (
        <>
          {bars.length > 0 && (
            // A picture of the ranked list below, which carries the same data for assistive tech.
            <div aria-hidden="true" inert className="border-b border-line p-4 sm:p-5">
              <BarList data={bars} height={bars.length * 36 + 12} valueFormat={(v) => fmtNum(v, 2)} axisWidth={36} />
            </div>
          )}
          <div className="divide-y divide-line">
            {ranked.map((h, i) => (
              <HypothesisRow key={i} h={h} rank={i + 1} authority={authority} />
            ))}
          </div>
        </>
      )}
      {dropped.length > 0 && (
        <details className="group border-t border-line">
          {/* The app's caret, not the browser's disclosure triangle, as on the briefs queue. */}
          <summary className="flex min-h-11 cursor-pointer list-none items-center gap-2 px-4 text-caption font-semibold text-muted transition-colors hover:text-ink sm:px-5">
            <Icon name="caret-right" size={12} className="transition-transform group-open:rotate-90" />
            Dropped after checking ({dropped.length})
          </summary>
          <ul className="divide-y divide-line border-t border-line">
            {dropped.map((h, i) => (
              <li key={i} className="px-4 py-3 sm:px-5">
                {/* Plain text, not struck through: a long struck-out sentence could not be read, and
                    the reason it was dropped is what the reviewer needs. */}
                <p className="text-body text-ink [overflow-wrap:anywhere]">{h.hypothesis}</p>
                {h.check_reason && (
                  <p className="mt-1.5 text-caption text-muted [overflow-wrap:anywhere]">
                    <span className="font-semibold text-ink">Why it was dropped: </span>
                    {h.check_reason}
                  </p>
                )}
                {/* What it was checked against: a dropped claim keeps its provenance too. */}
                {(h.sources ?? []).length > 0 && (
                  <div className="mt-2 flex flex-wrap items-center gap-2">
                    {h.sources.map((s) => {
                      const level = authority.get(s);
                      return (
                        <span key={s} className="inline-flex max-w-full items-center gap-1">
                          <SourceChip>{s}</SourceChip>
                          {level !== undefined && <AuthorityBadge level={level} />}
                        </span>
                      );
                    })}
                  </div>
                )}
              </li>
            ))}
          </ul>
        </details>
      )}
    </Card>
  );
}

function HypothesisRow({ h, rank, authority }: { h: RcaHypothesis; rank: number; authority: Map<string, AuthorityLevel> }) {
  if (h.refused) {
    return <RefusalCard reason={`Hypothesis #${rank}: ${h.hypothesis}`} escalateTo="Reliability Engineer" />;
  }
  return (
    <article className="p-4 sm:px-5" title={h.hypothesis}>
      <div className="flex items-baseline gap-3">
        {/* Fixed width, so the text starts in one column from #1 to #10 and the chips line up under it. */}
        <span className="tabular w-6 shrink-0 text-label font-bold text-muted">#{rank}</span>
        <p className="min-w-0 flex-1 break-words text-body leading-relaxed text-ink [overflow-wrap:anywhere]">{h.hypothesis}</p>
        <span className="tabular shrink-0 text-caption font-semibold text-ink">{fmtNum(h.evidence_weight, 2)}</span>
      </div>
      {((h.sources ?? []).length > 0 || h.check) && (
        <div className="mt-2 flex flex-wrap items-center gap-2 pl-9">
          {h.check === "supported" && (
            <StatusBadge tone="verified">Checked against its sources</StatusBadge>
          )}
          {h.check === "unchecked" && (
            <StatusBadge tone="neutral">Not checked</StatusBadge>
          )}
          {(h.sources ?? []).map((s) => {
            const level = authority.get(s);
            return (
              <span key={s} className="inline-flex max-w-full items-center gap-1">
                <SourceChip>{s}</SourceChip>
                {level !== undefined && <AuthorityBadge level={level} />}
              </span>
            );
          })}
        </div>
      )}
    </article>
  );
}
