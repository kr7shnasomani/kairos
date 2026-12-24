"use client";

// The inbox, or one brief of it (`?id=`), from the copy on this device. public/sw.js opens it in place of /briefs
// and /briefs/[id] when Kairos cannot be reached; the shell says how old the copy is.
import { useSearchParams } from "next/navigation";
import { Suspense } from "react";
import { BriefDetail } from "@/components/brief-detail";
import { BriefInbox } from "@/components/brief-inbox";
import { RouteSkeleton } from "@/components/route-skeleton";
import { EmptyState, PageHeader } from "@/components/ui";
import { useMe } from "@/components/use-role";
import { OFFLINE_BRIEFS, getOfflineCopy } from "@/lib/api";
import type { BriefsResponse } from "@/lib/types";
import { useFetch } from "@/lib/use-fetch";
import { useLeaveSaved } from "@/lib/use-leave-saved";

export default function SavedBriefsPage() {
  return <Suspense><SavedBriefs /></Suspense>;
}

function SavedBriefs() {
  const id = useSearchParams()?.get("id") ?? null;
  const me = useMe();
  const copy = useFetch(async () => ({ data: await getOfflineCopy<BriefsResponse>(OFFLINE_BRIEFS), source: "live" as const }), []);

  const live = id ? `/briefs/${encodeURIComponent(id)}` : "/briefs";
  useLeaveSaved(copy.status === "live" && copy.data.savedAt === null, live);

  if (copy.status === "loading") return <RouteSkeleton pathname={live} />;
  if (copy.status === "error") {
    return <EmptyState message="No briefs are saved on this device for you. Connect to Kairos to open them." action={{ label: "Try again", onClick: copy.retry }} />;
  }
  const { data } = copy.data;
  if (id) {
    const brief = [...data.briefs, ...(data.suppressed_held ?? [])].find((b) => b.brief_id === id);
    if (!brief) return <EmptyState message="This brief is not saved on this device. Connect to Kairos to open it." action={{ label: "Saved briefs", href: "/briefs" }} />;
    // The inbox lists only briefs addressed to its reader, which is what lets them sign (`get_brief` in briefs.py).
    return <BriefDetail brief={{ ...brief, can_ack: !!me && me.role !== "compliance" }} saved />;
  }
  return (
    <div className="mx-auto max-w-[1400px]">
      <PageHeader title="Briefs" info="The briefs in your inbox, kept on this device so that they open without a signal. To acknowledge one or sign a permit, connect to Kairos." />
      <div className="mt-6"><BriefInbox response={data} /></div>
    </div>
  );
}
