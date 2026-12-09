"use client";

import { buttonClass, ConfidenceMeter, StatusBadge } from "@/components/ui";
import { Card } from "@/components/ui-card";
import type { PendingMoc } from "@/lib/copilot";
import { label } from "@/lib/labels";
import type { RcaPack } from "@/lib/types";

const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

/** Investigation-pack header: asset/failure/date identity, export, confidence + badges. */
export function ResultHeader({ pack }: { pack: RcaPack }) {
  const exportHref = `data:application/json;charset=utf-8,${encodeURIComponent(JSON.stringify(pack, null, 2))}`;

  return (
    <Card className="p-4 shadow-sm sm:p-5">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0">
          <p className="text-label font-semibold uppercase tracking-[0.1em] text-muted">Investigation pack</p>
          <div className="mt-2 flex flex-wrap items-center gap-2.5">
            <span className="tabular break-all text-subtitle font-semibold text-accent">{pack.asset_id}</span>
            <span className="tabular break-all rounded-md border border-line bg-surface-2 px-2 py-1 text-caption font-medium text-ink">{pack.failure_code}</span>
            <span className="tabular text-caption text-muted">
              {new Date(pack.incident_date).toLocaleDateString("en-GB", { day: "2-digit", month: "short", year: "numeric", timeZone: "UTC" })}
            </span>
          </div>
        </div>
        {/* A data: URL download, not a route, so an anchor with the shared button chrome. */}
        <a href={exportHref} download={`${pack.asset_id}-${pack.failure_code}-rca.json`} className={`${buttonClass()} min-h-11 shrink-0 sm:min-h-0`}>
          <span className="relative z-10">Export JSON</span>
        </a>
      </div>
      <div className="mt-4 flex flex-wrap items-center gap-3 border-t border-line pt-4">
        {/* A refusal withholds the model's output, so neither its availability nor its
            self-reported confidence is shown beside it. */}
        {pack.refused ? (
          <StatusBadge tone="danger">Hypotheses withheld</StatusBadge>
        ) : (
          <>
            {pack.synthesis_available ? <StatusBadge tone="verified">Synthesis available</StatusBadge> : <StatusBadge tone="caution">Timeline only</StatusBadge>}
            {/* Labelled: a bare bar with "78% medium" did not say what it measured. */}
            <div className="flex min-w-48 flex-1 items-center gap-2">
              <span className="text-label font-semibold text-muted">Confidence</span>
              {Number.isFinite(pack.confidence) ? (
                <div className="flex-1"><ConfidenceMeter value={pack.confidence} /></div>
              ) : (
                <span className="text-label text-muted">not reported</span>
              )}
            </div>
          </>
        )}
        <span className="text-label text-muted">
          {plural((pack.timeline ?? []).length, "event")}, {plural((pack.hypotheses ?? []).length, "hypothesis", "hypotheses")}, {plural((pack.supporting_documents ?? []).length, "source")}
        </span>
      </div>
    </Card>
  );
}

/** Same Layer 7 disclosure as the Copilot answer: the canonical graph is not updated while a
 *  conflict on this asset sits in the MoC queue, so a hypothesis may rest on a disputed value. */
export function PendingMocNotice({ items }: { items: PendingMoc[] }) {
  if (items.length === 0) return null;
  return (
    <div
      role="alert"
      data-testid="pending-moc-banner"
      className="rounded-xl border border-[color-mix(in_srgb,var(--caution)_45%,var(--line))] bg-[color-mix(in_srgb,var(--caution)_10%,var(--surface))] px-4 py-3 text-caption text-ink"
    >
      {/* Caution on the title only; the list reads as text, like the timeline-only banner. */}
      <p className="font-semibold text-caution-ink">
        Change under review: {items.length === 1 ? "a parameter" : "parameters"} on this asset{" "}
        {items.length === 1 ? "is" : "are"} awaiting Management of Change sign-off. Check any hypothesis that relies on {items.length === 1 ? "it" : "them"}.
      </p>
      <ul className="mt-1.5 space-y-0.5">
        {items.map((m) => (
          <li key={m.conflict_id}>
            <span className="tabular">{m.moc_id ?? "MoC pending assignment"}</span>: {label(m.parameter)} on {m.asset_id}
            {m.moc_status ? ` (${label(m.moc_status)})` : ""}
          </li>
        ))}
      </ul>
    </div>
  );
}
