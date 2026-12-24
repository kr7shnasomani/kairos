"use client";

// Hybrid search locked to one asset's knowledge.
import { useId, useState } from "react";
import { AuthorityBadge, Button } from "@/components/ui";
import { searchAsset, type AssetSearchHit } from "@/lib/api";
import { plainError } from "@/lib/utils";
import { disputedValues, type CopilotAnswer } from "@/lib/copilot";
import { RouteLink } from "@/components/route-link";

export function AssetSearch({ assetId }: { assetId: string }) {
  const [q, setQ] = useState("");
  const [busy, setBusy] = useState(false);
  const [hits, setHits] = useState<AssetSearchHit[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [pendingMoc, setPendingMoc] = useState<CopilotAnswer["pending_moc"]>([]);
  const formId = useId();

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!q.trim()) return;
    setBusy(true);
    setError(null);
    try {
      const r = await searchAsset(assetId, q.trim());
      setHits(r.results);
      setPendingMoc(r.pending_moc ?? []);
    } catch (err) {
      setError(err instanceof Error ? plainError(err) : "Search failed.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section data-testid="asset-search" className="overflow-hidden rounded-xl border border-line bg-surface shadow-sm">
      <div className="border-b border-line px-4 py-4 sm:px-5">
        <h2 className="text-sm font-semibold text-ink">Search this asset</h2>
        <p className="mt-0.5 text-caption text-muted">Documents linked to {assetId}, ranked by authority then relevance.</p>
      </div>
      <div className="px-4 py-4 sm:px-5">
        <form id={formId} onSubmit={submit} className="flex gap-2">
          <input
            type="search"
            aria-label={`Search ${assetId}`}
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="e.g. seal failure, inspection interval"
            className="h-9 min-w-0 flex-1 rounded-lg border border-line bg-surface px-2.5 text-body"
          />
          <Button type="submit" variant="primary" disabled={busy || !q.trim()}>{busy ? "Searching…" : "Search"}</Button>
        </form>
        {error && (
          <div role="alert" className="mt-3 flex flex-wrap items-center justify-between gap-3">
            <p className="text-body text-muted">Could not search {assetId}. {error}</p>
            <Button type="submit" form={formId}>Retry</Button>
          </div>
        )}
        {hits && hits.length === 0 && <p className="mt-3 text-caption text-muted">No documents for {assetId} match that query.</p>}
        {hits && hits.length > 0 && (pendingMoc ?? []).length > 0 && (
          <p role="alert" className="mt-3 rounded-lg border border-[color-mix(in_srgb,var(--caution)_45%,var(--line))] bg-[color-mix(in_srgb,var(--caution)_10%,var(--surface))] px-3 py-2 text-caption text-caution-ink">
            {disputedValues(pendingMoc ?? [], "on this asset")} These documents may disagree: {(pendingMoc ?? []).map((m) => `${m.parameter.replaceAll("_", " ")} on ${m.asset_id}`).join(", ")}.
          </p>
        )}
        {hits && hits.length > 0 && (
          <ul className="mt-3 divide-y divide-line">
            {hits.map((h) => {
              const title = h.title || h.document_id;
              const body = (ink: string) => (
                <>
                  <span className="flex flex-wrap items-center gap-2">
                    <AuthorityBadge level={h.authority_level} />
                    <span title={title} className={`min-w-0 truncate text-caption font-semibold ${ink}`}>{title}</span>
                  </span>
                  {h.snippet && <span className="mt-1 line-clamp-2 text-caption text-muted">{h.snippet}</span>}
                </>
              );
              return (
                <li key={h.document_id}>
                  <RouteLink
                    href={`/documents/${encodeURIComponent(h.document_id)}`}
                    className="row-hover block px-2 py-2.5"
                    fallback={<div className="px-2 py-2.5">{body("text-ink")}</div>}
                  >
                    {body("text-link")}
                  </RouteLink>
                </li>
              );
            })}
          </ul>
        )}
      </div>
    </section>
  );
}
