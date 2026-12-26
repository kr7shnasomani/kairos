import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { cache } from "react";
import { getBrief, isNotFound } from "@/lib/api";
import { BriefDetail } from "@/components/brief-detail";
import { Reveal } from "@/components/reveal";

// A missing brief, or one this user may not read (the API answers 404 for both), is a not-found
// page, not "Something went wrong" with a retry that can never succeed. Cached so the tab title
// and the page share one request.
const loadBrief = cache((id: string) =>
  getBrief(id).then(
    (r) => r.data,
    (e) => {
      if (isNotFound(e)) return null;
      throw e;
    },
  ),
);

// Every brief tab read "Kairos: Briefs"; with several open there was no telling them apart.
export async function generateMetadata({ params }: { params: Promise<{ id: string }> }): Promise<Metadata> {
  const brief = await loadBrief((await params).id).catch(() => null);
  return { title: brief ? `Kairos: ${brief.headline}` : "Kairos: Briefs" };
}

export default async function BriefPage({ params }: { params: Promise<{ id: string }> }) {
  const brief = await loadBrief((await params).id);
  if (!brief) notFound();
  return <Reveal><BriefDetail brief={brief} /></Reveal>;
}
