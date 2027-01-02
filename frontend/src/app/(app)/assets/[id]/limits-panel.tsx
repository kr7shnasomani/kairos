"use client";

// The limits documents set for one asset, each with its value. Kept apart from Knowledge: a limit is a number to
// hold the plant to, and two documents may give different ones.
import { useState } from "react";
import type { KnowledgeEdge } from "@/lib/api";
import { label } from "@/lib/labels";
import { statusTone } from "@/lib/status-tone";
import { RouteLink } from "@/components/route-link";
import { AuthorityBadge, StatusBadge } from "@/components/ui";

const SHOWN = 6;

export function LimitsPanel({ limits, titles }: { limits: KnowledgeEdge[]; /** Document titles by id. */ titles: Map<string, string> }) {
  const [open, setOpen] = useState(false);
  // Disagreements first, then by name, so the two sides of one stand together.
  const sorted = [...limits].sort((a, b) =>
    Number(b.limit?.differs) - Number(a.limit?.differs) || a.relationshipLabel.localeCompare(b.relationshipLabel) || a.authority_level - b.authority_level);

  return (
    <section data-testid="asset-limits" className="@container mt-6 overflow-hidden rounded-xl border border-line bg-surface shadow-sm">
      <div className="border-b border-line px-4 py-4 sm:px-5">
        <h2 className="text-sm font-semibold text-ink">Limits</h2>
        <p className="mt-0.5 text-caption text-muted">What the documents set for this asset, with the source of each value.</p>
      </div>
      {/* One grid for the list, so each column is as wide as its widest badge and every row lines up. */}
      <ul className="divide-y divide-line @2xl:grid @2xl:grid-cols-[minmax(0,1fr)_auto_auto_minmax(0,1.2fr)_auto]">
        {(open ? sorted : sorted.slice(0, SHOWN)).map((k, i) => {
          const title = titles.get(k.source_doc) ?? k.source_doc;
          return (
            <li key={`${k.source_doc}-${k.relationship}-${i}`} className="flex flex-wrap items-center gap-x-3 gap-y-1.5 px-4 py-3.5 text-body sm:px-5 @2xl:col-span-full @2xl:grid @2xl:grid-cols-subgrid">
              <p className="basis-full text-ink">
                {k.relationshipLabel}
                {k.limit?.restated && <span className="block text-caption text-muted">Repeated by a report</span>}
              </p>
              <p className="tabular font-semibold text-ink">{k.limit?.value}</p>
              <div><AuthorityBadge level={k.authority_level} /></div>
              <RouteLink
                href={`/documents/${encodeURIComponent(k.source_doc)}`}
                className="min-w-0 text-caption text-link [overflow-wrap:anywhere] hover:underline"
                fallback={<span className="min-w-0 text-caption text-muted [overflow-wrap:anywhere]">{title}</span>}
              >
                {title}
              </RouteLink>
              <div>
                {k.limit?.differs
                  ? <StatusBadge tone="danger">Sources disagree</StatusBadge>
                  : <StatusBadge tone={statusTone(k.verification)}>{label(k.verification)}</StatusBadge>}
              </div>
            </li>
          );
        })}
      </ul>
      {sorted.length > SHOWN && (
        <button
          type="button"
          aria-expanded={open}
          onClick={() => setOpen((o) => !o)}
          className="row-hover min-h-11 w-full border-t border-line px-4 text-left text-caption font-semibold text-link sm:px-5"
        >
          {open ? `Show the first ${SHOWN} only` : `Show all ${sorted.length}`}
        </button>
      )}
    </section>
  );
}
