"use client";

import { Suspense, useState } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Button, PageHeader } from "@/components/ui";
import { GraphCanvas } from "@/components/knowledge-graph";
import { getKnowledgeGraph, isNotFound } from "@/lib/api";
import { useFetch, type FetchState } from "@/lib/use-fetch";
import type { KnowledgeGraphData } from "@/lib/types";
import { Skeleton } from "@/components/skeleton";
import { cn, nowMs } from "@/lib/utils";
import { plural } from "@/lib/labels";
import { GraphLegend, RelationshipList } from "./_components/legend";

// Assets whose surroundings are worth opening: a crude feed pump with a long failure history, a
// recycle compressor, a storage tank, and the original plant's two reference assets.
const EXAMPLE_ASSETS = ["DEMO-P-1101A", "DEMO-K-2101A", "DEMO-T-6101", "EQ-101", "V-247"];
const DAY = /^\d{4}-\d{2}-\d{2}$/;

// ── Page ──────────────────────────────────────────────────────────────────────

export default function GraphPage() {
  // `useSearchParams` needs a Suspense boundary.
  return (
    <Suspense>
      <GraphWorkspace />
    </Suspense>
  );
}

function GraphWorkspace() {
  // The asset and the date live in the URL, so "Open full graph" on an asset page, a reload and a
  // shared link all open the graph that was asked for.
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  // No default asset: the page opens empty and the person picks one, as on RCA. Loading a graph
  // nobody asked for spent a query and showed a spinner on every visit.
  const assetId = (params.get("asset") ?? "").trim().toUpperCase();
  const asOfParam = params.get("as_of") ?? "";
  const asOf = DAY.test(asOfParam) ? asOfParam : "";

  const [inputValue, setInputValue] = useState(assetId);
  const [shownAsset, setShownAsset] = useState(assetId);
  if (assetId !== shownAsset) {
    setShownAsset(assetId);
    setInputValue(assetId);
  }

  // One fetch for the tiles, the canvas and the relationship list; none until an asset is chosen.
  const state = useFetch<KnowledgeGraphData | null>(
    () => (assetId ? getKnowledgeGraph(assetId, asOf || undefined) : Promise.resolve({ data: null, source: "live" })),
    [assetId, asOf],
  );
  // The render that picks a new asset still holds the last fetch (the effect resets it after), so
  // data for another asset, or the empty no-asset result, reads as loading rather than flashing.
  const graphData = state.status === "live" && state.data?.requested_id === assetId ? state.data : null;
  const canvasState: FetchState<KnowledgeGraphData> =
    state.status === "error" ? state : graphData ? { status: "live", data: graphData } : { status: "loading" };
  const notFound = state.status === "error" && isNotFound(state.error);

  function setParams(next: { asset?: string; as_of?: string }) {
    const q = new URLSearchParams(params.toString());
    for (const [k, v] of Object.entries(next)) {
      if (v) q.set(k, v);
      else q.delete(k);
    }
    const qs = q.toString();
    router.replace(qs ? `${pathname}?${qs}` : pathname, { scroll: false });
  }

  function handleLoadGraph(id: string) {
    const trimmed = id.trim().toUpperCase();
    if (trimmed) setParams({ asset: trimmed });
  }

  const today = new Date(nowMs()).toISOString().split("T")[0];
  const resolved = graphData && graphData.asset_id !== assetId ? graphData.asset_id : null;
  const loading = !!assetId && canvasState.status === "loading";
  // Figures and the list load as skeletons in their own shape; only the canvas keeps the spinner.
  const summary = (live: string) =>
    graphData ? live : loading ? <span role="status" aria-label="Loading"><Skeleton className="h-6 w-32" /></span> : "None";

  return (
    <div data-testid="graph-workspace" className="mx-auto max-w-[1400px]">
      <PageHeader className="mb-6" title="Temporal Asset Graph" lede="See an asset in its surroundings: the unit it belongs to, its documents, the people and organisations they name, other equipment that shares them, and recent events. Pick a date to see what was known at that moment." />

      <section data-testid="graph-summary" className="grid overflow-hidden rounded-xl border border-line bg-surface shadow-sm sm:grid-cols-3">
        <div className="border-b border-line p-4 sm:border-b-0 sm:border-r">
          <p className="text-micro font-bold uppercase tracking-[0.1em] text-muted">Selected asset</p>
          <p className="mt-1 break-words text-title font-semibold text-ink">{resolved ?? (assetId || "None")}</p>
          <p className="mt-1 text-label text-muted">
            {!assetId ? "Pick an asset below" : resolved ? `${assetId} is a tag for ${resolved}` : notFound ? "Not found" : asOf ? `As known on ${asOf}` : "Current knowledge"}
          </p>
        </div>
        <div className="border-b border-line p-4 sm:border-b-0 sm:border-r">
          <p className="text-micro font-bold uppercase tracking-[0.1em] text-muted">Connected knowledge</p>
          <div className="mt-1 flex h-[1lh] items-center text-title font-semibold text-ink">{summary(plural(graphData?.nodes.length ?? 0, "node"))}</div>
          {/* A filtered view has to say it is filtered. The backend withholds facts sourced from
              test/sweep artifacts, and stating the count keeps the denominator auditable. */}
          <p className="mt-1 text-label text-muted">
            {graphData && graphData.excluded_test_documents > 0
              ? `${graphData.excluded_test_documents} test ${graphData.excluded_test_documents === 1 ? "document" : "documents"} hidden`
              : "Assets, documents, events and people"}
          </p>
        </div>
        <div className="p-4">
          <p className="text-micro font-bold uppercase tracking-[0.1em] text-muted">Relationships</p>
          <div className="mt-1 flex h-[1lh] items-center text-title font-semibold text-ink">{summary(plural(graphData?.edges.length ?? 0, "relationship"))}</div>
          <p className="mt-1 text-label text-muted">Each with its authority and validity</p>
        </div>
      </section>

      {/* Controls: one column until xl, where the three fit side by side without squeezing the input. */}
      <section data-testid="graph-controls" className="mt-4 grid gap-4 rounded-xl border border-line bg-surface p-4 shadow-sm xl:grid-cols-[minmax(16rem,1fr)_auto_auto] xl:items-end">
        <div className="min-w-0">
          <label htmlFor="asset-id" className="text-label font-medium text-muted">
            Asset ID
          </label>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              handleLoadGraph(inputValue);
            }}
            className="mt-1.5 flex min-w-0 items-center gap-2"
          >
            <input
              id="asset-id"
              value={inputValue}
              onChange={(e) => setInputValue(e.target.value)}
              placeholder="e.g. P-1101A"
              className="h-11 min-w-0 flex-1 rounded-lg border border-line bg-surface px-3 text-body outline-none focus-visible:border-accent sm:max-w-xs"
            />
            <Button type="submit" variant="primary" className="h-11 px-4">
              View
            </Button>
          </form>
        </div>

        <div>
          <p className="text-label font-medium text-muted">Quick views</p>
          <div className="mt-1.5 flex flex-wrap gap-2">
            {EXAMPLE_ASSETS.map((id) => (
              <button
                key={id}
                type="button"
                aria-pressed={assetId === id}
                onClick={() => handleLoadGraph(id)}
                className={cn(
                  "min-h-11 border px-3 text-caption font-medium transition-colors",
                  assetId === id
                    ? "border-accent bg-accent-soft text-accent-on-soft"
                    : "fill-sweep border-line bg-surface text-muted [--on-sweep:var(--accent-on-soft)] [--sweep:var(--accent-soft)]"
                )}
              >
                <span className="relative z-10">{id}</span>
              </button>
            ))}
          </div>
        </div>

        <div>
          <label htmlFor="graph-asof" className="text-label font-medium text-muted">
            As of (time travel)
          </label>
          <div className="mt-1.5 flex items-center gap-2">
            <input
              id="graph-asof"
              type="date"
              value={asOf}
              onChange={(e) => setParams({ as_of: e.target.value })}
              max={today}
              className="h-11 min-w-0 flex-1 rounded-lg border border-line bg-surface px-3 text-caption outline-none focus-visible:border-accent sm:max-w-xs xl:w-44"
            />
            {asOf && (
              <Button onClick={() => setParams({ as_of: "" })} className="h-11" aria-label="Clear time travel date">
                Clear
              </Button>
            )}
          </div>
        </div>
      </section>

      <div data-testid="graph-layout" className="mt-4 min-w-0">
        {assetId ? (
          <GraphCanvas state={canvasState} assetId={assetId} height="min(640px, 75dvh)" />
        ) : (
          <div className="flex items-center justify-center border border-line bg-surface px-6 text-center" style={{ height: "min(640px, 75dvh)" }}>
            <p className="max-w-sm text-body text-muted">Enter an asset ID, or pick a quick view, to load its graph.</p>
          </div>
        )}
        {assetId && <p className="mt-2 text-label text-muted">Select a node, or focus it and press Enter, to see its details; Escape closes them. Scroll to zoom and drag to pan; Fit, Rearrange and Full screen are in the corner.</p>}

        <aside data-testid="graph-context" className="mt-4 grid items-start gap-4 xl:grid-cols-[minmax(0,18rem)_minmax(0,1fr)]">
          <section className="rounded-xl border border-line bg-surface p-4 shadow-sm">
            <h2 className="text-micro font-bold uppercase tracking-[0.1em] text-muted">Authority &amp; verification</h2>
            <div className="mt-3"><GraphLegend /></div>
          </section>
          <section className="min-w-0">
            <h2 className="sr-only">Relationships</h2>
            {graphData && graphData.edges.length > 0 ? (
              <RelationshipList graph={graphData} />
            ) : loading ? (
              <div role="status" aria-label="Loading relationships" className="space-y-3 rounded-xl border border-line bg-surface p-4 shadow-sm">
                {[72, 56, 64, 48].map((w) => (
                  <div key={w} className="flex items-center gap-3">
                    <Skeleton className="h-4 w-24 shrink-0" />
                    <Skeleton className="h-4" style={{ width: `${w}%` }} />
                  </div>
                ))}
              </div>
            ) : (
              <p className="rounded-xl border border-line bg-surface p-4 text-label text-muted shadow-sm">
                {graphData
                  ? asOf ? `Nothing was recorded about ${graphData.asset_id} by ${asOf}.` : `Nothing is linked to ${graphData.asset_id} yet.`
                  : !assetId ? "Relationships appear here once an asset is loaded."
                  : "No relationships to list."}
              </p>
            )}
          </section>
        </aside>
      </div>
    </div>
  );
}
