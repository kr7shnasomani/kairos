"use client";

import { useState } from "react";
import Link from "next/link";
import type { VaultDocument, AssetSummary, OperationalEvent } from "@/lib/types";
import { AuthorityBadge, StatusBadge } from "@/components/ui";
import { plural } from "@/lib/labels";
import { triggerLabel, relativeTime } from "@/lib/utils";

/** What counts as a maintenance signal: a work order, a recurring failure or a tag-out. An alarm
 *  acknowledgement is an operator action, not maintenance, and was most of the old count. */
export const FAILURE_TYPES = new Set(["work_order_created", "recurring_failure_detected", "equipment_tag_out"]);
const HISTORY_ROWS = 8;
/** Per document type. A class with dozens of records ran the page several screens long. */
const EVIDENCE_ROWS = 5;
/** Asset chips before "Show all": a 33-asset class ran about 17 rows on a phone. */
const ASSET_CHIPS = 12;

export interface ClassGroup {
  equipment_class: string;
  assets: AssetSummary[];
  documents: VaultDocument[];
  events: OperationalEvent[];
}

export function classSlug(equipmentClass: string) {
  return equipmentClass.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/(^-|-$)/g, "");
}

export function ClassSection({ group, title, id }: { group: ClassGroup; title: string; id: string }) {
  const [allAssets, setAllAssets] = useState(false);
  const failures = group.events
    .filter((e) => FAILURE_TYPES.has(e.event_type))
    .sort((a, b) => Date.parse(b.occurred_at) - Date.parse(a.occurred_at));
  const revisions = group.documents.filter((document) => document.version_chain).length;
  const byType = new Map<string, VaultDocument[]>();
  for (const d of group.documents) {
    const list = byType.get(d.document_type) ?? [];
    list.push(d);
    byType.set(d.document_type, list);
  }
  const latest = failures[0];
  const history = failures.slice(1, 1 + HISTORY_ROWS);
  const headingId = `class-${id}`;

  return (
    <section data-testid={`project-class-${id}`} aria-labelledby={headingId} className="overflow-hidden rounded-xl border border-line bg-surface shadow-sm">
      <div className="p-4 sm:p-5">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <h2 id={headingId} className="text-subtitle font-semibold text-ink">{title}</h2>
          {failures.length > 0 && <StatusBadge tone="caution">{plural(failures.length, "signal")}</StatusBadge>}
        </div>
        <div className="mt-2 flex flex-wrap gap-x-5 gap-y-1 text-caption text-muted">
          {group.assets.length > 0 && <span><b className="tabular text-ink">{group.assets.length}</b> {group.assets.length === 1 ? "asset" : "assets"}</span>}
          <span><b className="tabular text-ink">{group.documents.length}</b> {group.documents.length === 1 ? "document" : "documents"}</span>
          {revisions > 0 && <span><b className="tabular text-ink">{revisions}</b> {revisions === 1 ? "revision" : "revisions"}</span>}
        </div>
        {group.assets.length > 0 && (
          <ul className="mt-3 flex flex-wrap gap-1.5" aria-label={`${title} assets`}>
            {(allAssets ? group.assets : group.assets.slice(0, ASSET_CHIPS)).map((asset) => (
              <li key={asset.asset_id}>
                <Link
                  href={`/assets/${encodeURIComponent(asset.asset_id)}`}
                  className="tabular inline-flex min-h-8 items-center rounded-md border border-line bg-surface-2 px-2.5 text-label font-medium text-link transition-colors hover:border-[color-mix(in_srgb,var(--link)_40%,var(--line))]"
                >
                  {asset.asset_id}
                </Link>
              </li>
            ))}
          </ul>
        )}
        {group.assets.length > ASSET_CHIPS && (
          <ShowAll open={allAssets} onToggle={() => setAllAssets((o) => !o)} first={ASSET_CHIPS} total={group.assets.length} />
        )}
      </div>

      <div className="grid border-t border-line xl:grid-cols-[minmax(0,1.15fr)_minmax(280px,0.85fr)]">
        <div className="min-w-0 space-y-4 p-4 sm:p-5 xl:border-r xl:border-line">
          <h3 className="text-label font-bold uppercase tracking-[0.1em] text-muted">Linked evidence</h3>
          {byType.size === 0 && <p className="text-caption text-muted">No documents are linked to this class.</p>}
          {Array.from(byType.entries()).map(([type, docs]) => <EvidenceGroup key={type} type={type} docs={docs} />)}
        </div>

        <div className="min-w-0 bg-surface-2/40 p-4 sm:p-5">
          <h3 className="text-label font-bold uppercase tracking-[0.1em] text-muted">Maintenance history</h3>
          {latest ? (
            <>
              <div className="mt-3 rounded-lg border border-[color-mix(in_srgb,var(--caution)_30%,var(--line))] bg-[color-mix(in_srgb,var(--caution)_7%,var(--surface))] p-3">
                <p className="text-label font-semibold uppercase tracking-[0.08em] text-caution">Latest signal</p>
                <p className="mt-1 text-caption font-semibold text-ink">{triggerLabel(latest.event_type)}</p>
                <p className="mt-1 text-label text-muted"><span className="tabular">{latest.asset_id}</span>, {relativeTime(latest.occurred_at)}</p>
              </div>
              {history.length > 0 && (
                <ul className="mt-3 divide-y divide-line">
                  {history.map((e) => (
                    <li key={e.event_id} className="grid grid-cols-[minmax(0,1fr)_auto] items-baseline gap-x-3 py-2.5 text-caption">
                      <span className="min-w-0 text-ink">
                        <span className="tabular">{e.asset_id}</span> {triggerLabel(e.event_type)}
                        {typeof e.payload?.failure_code === "string" && <>{" "}<span className="whitespace-nowrap text-muted">{e.payload.failure_code as string}</span></>}
                      </span>
                      <span className="tabular whitespace-nowrap text-label text-muted">{relativeTime(e.occurred_at)}</span>
                    </li>
                  ))}
                </ul>
              )}
              {failures.length > 1 + HISTORY_ROWS && (
                <p className="mt-2 text-label text-muted">
                  The latest {1 + HISTORY_ROWS} of {failures.length} are shown. Each asset&apos;s page holds its full history.
                </p>
              )}
            </>
          ) : <p className="mt-3 text-caption text-muted">No work orders, recurring failures or tag-outs recorded.</p>}
        </div>
      </div>
    </section>
  );
}

function EvidenceGroup({ type, docs }: { type: string; docs: VaultDocument[] }) {
  const [open, setOpen] = useState(false);
  const shown = open ? docs : docs.slice(0, EVIDENCE_ROWS);
  return (
    <div>
      <p className="mb-1.5 text-label font-semibold text-muted">{triggerLabel(type)}</p>
      <ul className="divide-y divide-line rounded-lg border border-line">
        {shown.map((d) => (
          <li key={d.document_id} className="flex flex-wrap items-center gap-x-2 gap-y-1 px-3 py-2.5 text-caption">
            <Link data-testid="evidence-id" href={`/documents/${d.document_id}`} className="tabular font-medium text-link hover:underline">
              {d.document_id}
            </Link>
            {/* Its own line below sm, so the name is read in full instead of cut to a few characters. */}
            <span title={d.file_name} className="order-last min-w-0 basis-full break-all text-ink sm:order-none sm:basis-0 sm:flex-1 sm:truncate">
              {d.file_name}
            </span>
            <span className="ml-auto flex items-center gap-1.5 sm:ml-0">
              <AuthorityBadge level={d.authority_level} />
              {d.version_chain ? <StatusBadge tone="info">Revision</StatusBadge> : null}
              {d.status === "superseded" ? <StatusBadge tone="caution">Superseded</StatusBadge> : null}
            </span>
          </li>
        ))}
      </ul>
      {docs.length > EVIDENCE_ROWS && (
        <ShowAll open={open} onToggle={() => setOpen((o) => !o)} first={EVIDENCE_ROWS} total={docs.length} />
      )}
    </div>
  );
}

function ShowAll({ open, onToggle, first, total }: { open: boolean; onToggle: () => void; first: number; total: number }) {
  return (
    <button
      type="button"
      aria-expanded={open}
      onClick={onToggle}
      className="mt-1 min-h-11 text-label font-semibold text-link hover:underline sm:min-h-8"
    >
      {open ? `Show the first ${first} only` : `Show all ${total}`}
    </button>
  );
}
