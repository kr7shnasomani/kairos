"use client";

// Assets list — the canonical asset registry every piece of knowledge attaches to.
import { Suspense } from "react";
import { getAssets } from "@/lib/api";
import { shownOrThrow, useFetch } from "@/lib/use-fetch";
import { RouteSkeleton } from "@/components/route-skeleton";
import { label } from "@/lib/labels";
import { EmptyState, KpiGroup, PageHeader } from "@/components/ui";
import { AssetRegistry } from "./asset-registry";
import { IdentityConfirmAction, RegisterAssetAction } from "./identity-action";

export default function AssetsPage() {
  const data = shownOrThrow(useFetch(() => getAssets(), [], "assets"));
  if (!data) return <RouteSkeleton />;
  // Live-only: never render fixtures. A fallback means the backend is unreachable →
  // surface the shared error boundary (Try again) instead of fabricated assets.
  const items = data.items ?? [];

  // Spec §3: pills by equipment class — total plus the top classes by count.
  const byClass = new Map<string, number>();
  for (const a of items) byClass.set(a.equipment_class, (byClass.get(a.equipment_class) ?? 0) + 1);
  const classPills = [...byClass.entries()]
    .sort((a, b) => b[1] - a[1])
    .slice(0, 4)
    .map(([label, value]) => ({ key: label, label, value }));

  return (
    <div data-testid="assets-workspace" className="mx-auto max-w-[1400px]">
      <PageHeader
        title="Assets"
        info="The registry of every piece of equipment on site, by its canonical tag. Documents, work orders, events and procedures all attach to an asset here, so open one to see everything the plant knows about it."
        actions={
          <>
            <RegisterAssetAction />
            <IdentityConfirmAction />
          </>
        }
      />

      <section data-testid="assets-summary" className="mt-5">
        <KpiGroup
          total={{ label: "Registered assets", value: data.total ?? items.length }}
          breakdownLabel="Largest classes"
          breakdown={classPills.map((p) => ({ label: label(p.label), value: p.value }))}
        />
      </section>

      {items.length === 0 ? (
        <div className="mt-4">
          <EmptyState message="No assets registered yet" action={{ label: "Register assets", href: "/assets/register" }} />
        </div>
      ) : (
        <Suspense>
          <AssetRegistry assets={items} />
        </Suspense>
      )}
    </div>
  );
}
