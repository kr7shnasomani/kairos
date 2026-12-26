// Asset detail — identity, stats, aliases, and knowledge graph for one canonical asset.
import { notFound, redirect } from "next/navigation";
import { getAssetDetail } from "@/lib/api";
import { Reveal } from "@/components/reveal";
import { AssetView } from "./asset-view";

export default async function AssetDetailPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const { data: a } = await getAssetDetail(id);
  if (!a) notFound();
  // A confirmed alias (P-101) resolves to its canonical asset; show that one under its own URL.
  if (a.asset_id !== decodeURIComponent(id)) redirect(`/assets/${encodeURIComponent(a.asset_id)}`);
  return <Reveal><AssetView asset={a} /></Reveal>;
}
