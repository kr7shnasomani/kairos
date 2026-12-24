"use client";

// One asset (`?id=`) from the copy on this device. public/sw.js opens it in place of /assets/[id] when Kairos
// cannot be reached; the shell says how old the copy is.
import { useSearchParams } from "next/navigation";
import { Suspense } from "react";
import { RouteSkeleton } from "@/components/route-skeleton";
import { EmptyState } from "@/components/ui";
import { getAssetDetail, getOfflineCopy } from "@/lib/api";
import { useFetch } from "@/lib/use-fetch";
import { useLeaveSaved } from "@/lib/use-leave-saved";
import { AssetView } from "../[id]/asset-view";

export default function SavedAssetPage() {
  return <Suspense><SavedAsset /></Suspense>;
}

function SavedAsset() {
  const id = useSearchParams()?.get("id") ?? "";
  const copy = useFetch(async () => {
    const { savedAt } = await getOfflineCopy(`/assets/${encodeURIComponent(id)}`);
    return { data: { asset: (await getAssetDetail(id)).data, savedAt }, source: "live" as const };
  }, [id]);

  const live = `/assets/${encodeURIComponent(id)}`;
  useLeaveSaved(copy.status === "live" && copy.data.savedAt === null, live);

  if (copy.status === "loading") return <RouteSkeleton pathname={live} />;
  if (copy.status === "error" || !copy.data.asset) {
    return <EmptyState message="This asset is not saved on this device. Connect to Kairos to open it." action={{ label: "Saved briefs", href: "/briefs" }} />;
  }
  return <AssetView asset={copy.data.asset} saved />;
}
