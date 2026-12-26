"use client";

// Where this asset sits in the plant: its PARENT_OF ancestry and direct children.
import Link from "next/link";
import { Button } from "@/components/ui";
import { getAssetHierarchy, type HierarchyAsset } from "@/lib/api";
import { plainError } from "@/lib/utils";
import { useFetch } from "@/lib/use-fetch";
import { Skeleton } from "@/components/skeleton";
import { LinkArrow } from "@/components/icon";

function AssetLink({ asset }: { asset: HierarchyAsset }) {
  return (
    <Link href={`/assets/${encodeURIComponent(asset.asset_id)}`} className="font-semibold text-link [overflow-wrap:anywhere] hover:underline">
      <span className="tabular">{asset.asset_id}</span>
      {asset.name && <span className="font-normal text-muted">, {asset.name}</span>}
    </Link>
  );
}

export function HierarchyPanel({ assetId }: { assetId: string }) {
  const state = useFetch(() => getAssetHierarchy(assetId), [assetId], "hierarchy");

  return (
    <section data-testid="asset-hierarchy" className="overflow-hidden rounded-xl border border-line bg-surface shadow-sm">
      <div className="border-b border-line px-4 py-4 sm:px-5">
        <h2 className="text-sm font-semibold text-ink">Hierarchy</h2>
        <p className="mt-0.5 text-caption text-muted">Parent chain and direct children in the facility structure.</p>
      </div>
      <div className="px-4 py-4 text-caption sm:px-5">
        {state.status === "loading" && <div className="space-y-3" aria-hidden="true"><Skeleton className="h-3 w-1/3" /><Skeleton className="h-3 w-full" /><Skeleton className="h-3 w-5/6" /></div>}
        {state.status === "error" && (
          <div role="alert" className="flex flex-wrap items-center justify-between gap-3">
            <p className="text-body text-muted">Could not load the hierarchy. {plainError(state.error)}</p>
            <Button onClick={state.retry}>Retry</Button>
          </div>
        )}
        {state.status === "live" && (() => {
          // Ancestors come back root-first (ordered by depth); render the chain down to this asset.
          const { ancestors, children } = state.data;
          return (
            <>
              <p className="text-micro font-semibold uppercase tracking-[0.1em] text-muted">Parent chain</p>
              {ancestors.length === 0 ? (
                <p className="mt-1.5 text-muted">Top-level asset, no parent recorded.</p>
              ) : (
                <ol className="mt-1.5 flex flex-wrap items-center gap-x-1.5 gap-y-1">
                  {ancestors.map((a) => (
                    <li key={a.asset_id} className="flex items-center gap-1.5"><AssetLink asset={a} /><span className="text-muted"><LinkArrow /></span></li>
                  ))}
                  <li className="tabular font-semibold text-ink" aria-current="page">{assetId}</li>
                </ol>
              )}
              <p className="mt-4 text-micro font-semibold uppercase tracking-[0.1em] text-muted">Children ({children.length})</p>
              {children.length === 0 ? (
                <p className="mt-1.5 text-muted">No child assets.</p>
              ) : (
                // Capped: a unit with 36 children stretched the paired Search card into a tall empty box.
                <ul className="mt-1.5 max-h-72 space-y-1 overflow-y-auto">
                  {children.map((c) => <li key={c.asset_id}><AssetLink asset={c} /></li>)}
                </ul>
              )}
            </>
          );
        })()}
      </div>
    </section>
  );
}
