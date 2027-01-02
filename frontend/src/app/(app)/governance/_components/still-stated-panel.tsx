"use client";

// The current documents that still give the value a conflict or a change replaces. Shared by both detail pages.
import { useState } from "react";
import Link from "next/link";
import { EmptyState } from "@/components/ui";
import { Panel } from "@/components/ui-card";
import { label } from "@/lib/labels";
import type { StillStated } from "@/lib/types";
import { cn } from "@/lib/utils";

const SHOWN = 6;

export function StillStatedPanel({ stated }: { stated: StillStated }) {
  const [open, setOpen] = useState(false);
  const { value, documents, unread } = stated;
  return (
    <Panel
      data-testid="still-stated"
      title="Documents to update"
      sub={<>Current documents that still give <span className="tabular font-semibold text-ink">{value}</span>. Each needs review until a new version replaces it.</>}
    >
      {documents === null ? (
        <p role="alert" className="px-4 py-3 text-caption text-muted sm:px-5">Couldn&apos;t check the documents. Reload the page to try again.</p>
      ) : documents.length === 0 ? (
        !unread.length && <EmptyState message={`No current document still gives ${value}.`} />
      ) : (
        <ul className="divide-y divide-line">
          {(open ? documents : documents.slice(0, SHOWN)).map((d) => (
            <li key={d.document_id} className="px-4 py-3 sm:px-5">
              <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
                <Link href={`/documents/${encodeURIComponent(d.document_id)}`} className="min-w-0 text-body font-semibold text-link [overflow-wrap:anywhere] hover:underline">{d.file_name}</Link>
                <span className="text-caption text-muted">{label(d.document_type)}</span>
              </div>
              <p className="mt-1 text-caption text-pretty text-muted [overflow-wrap:anywhere]">{d.quote}</p>
            </li>
          ))}
        </ul>
      )}
      {documents && documents.length > SHOWN && (
        <button
          type="button"
          aria-expanded={open}
          onClick={() => setOpen((o) => !o)}
          className="row-hover min-h-11 w-full border-t border-line px-4 text-left text-caption font-semibold text-link sm:px-5"
        >
          {open ? `Show the first ${SHOWN} only` : `Show all ${documents.length}`}
        </button>
      )}
      {unread.length > 0 && (
        <p className={cn("px-4 py-3 text-caption text-muted [overflow-wrap:anywhere] sm:px-5", !!documents?.length && "border-t border-line")}>
          Not checked, because the search index holds no text for {unread.join(", ")}.
        </p>
      )}
    </Panel>
  );
}
