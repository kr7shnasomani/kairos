"use client";

import { useState } from "react";
import { AuthorityBadge, SourceChip, StatusBadge } from "@/components/ui";
import { Card, CardDescription, CardHeader, CardTitle } from "@/components/ui-card";
import { ViewFileLink } from "@/components/view-file-link";
import { fmtPct } from "@/lib/format";
import type { RcaSupportingDoc } from "@/lib/types";

/** The most authoritative few are what a reviewer reads; a busy asset retrieves dozens, and the
 *  full list pushed the rest of the pack a screen or more down. */
const SHOWN = 5;

/** Every document the investigation retrieved, most authoritative first (1 is regulatory), with a
 *  signed-URL link to open it. `match` is the retrieval similarity, not a confidence in the claim. */

export function SupportingDocs({ docs }: { docs: RcaSupportingDoc[] }) {
  const [open, setOpen] = useState(false);
  if ((docs ?? []).length === 0) return null;
  const ranked = [...docs].sort((a, b) => a.authority_level - b.authority_level || (b.match ?? 0) - (a.match ?? 0));
  const visible = open ? ranked : ranked.slice(0, SHOWN);

  return (
    <Card className="overflow-hidden shadow-sm">
      <CardHeader className="border-b border-line p-4 sm:px-5">
        <CardTitle className="text-sm">Supporting documents</CardTitle>
        <CardDescription>Evidence retrieved for this analysis, most authoritative first.</CardDescription>
      </CardHeader>
      <div className="divide-y divide-line">
        {visible.map((d) => (
          <div
            key={d.document_id}
            className="grid gap-3 px-4 py-3.5 sm:grid-cols-[minmax(0,1fr)_auto] sm:items-center sm:px-5"
          >
            <div className="min-w-0">
              <p className="break-words text-body font-semibold text-ink [overflow-wrap:anywhere]">{d.title}</p>
              <div className="mt-1.5 flex flex-wrap items-center gap-2">
                <SourceChip quarantine={d.is_quarantine}>{d.document_id}</SourceChip>
                <AuthorityBadge level={d.authority_level} />
                {d.is_quarantine && <StatusBadge tone="caution">Unverified</StatusBadge>}
                <ViewFileLink documentId={d.document_id} accessibleName={`Open ${d.title}`} />
              </div>
            </div>
            {d.match !== null && Number.isFinite(d.match) && (
              <span className="tabular text-label text-muted">
                Match <span className="text-caption font-semibold text-ink">{fmtPct(d.match)}</span>
              </span>
            )}
          </div>
        ))}
      </div>
      {ranked.length > SHOWN && (
        <button
          type="button"
          aria-expanded={open}
          onClick={() => setOpen((o) => !o)}
          className="min-h-11 w-full border-t border-line px-4 text-left text-caption font-semibold text-link hover:underline sm:px-5"
        >
          {open ? "Show the top 5 only" : `Show all ${ranked.length} documents`}
        </button>
      )}
    </Card>
  );
}
