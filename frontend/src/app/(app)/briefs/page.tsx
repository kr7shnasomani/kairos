"use client";

// Briefs inbox — proactive knowledge briefs delivered at the moment of action.
import { getBriefs } from "@/lib/api";
import { shownOrThrow, useFetch } from "@/lib/use-fetch";
import { RouteSkeleton } from "@/components/route-skeleton";
import { BriefInbox } from "@/components/brief-inbox";
import { useWaiting, WaitingForYou } from "@/components/waiting-for-you";
import { PageHeader } from "@/components/ui";

export default function BriefsPage() {
  const data = shownOrThrow(useFetch(getBriefs, [], "briefs"));
  const waiting = useWaiting();
  if (!data) return <RouteSkeleton />;
  return (
    <div className="mx-auto max-w-[1400px]">
      <PageHeader
        title="Briefs"
        info="Knowledge pushed to you at the moment you need it, before you think to ask: permits that need a signature, alarms, and work orders with the manual, bulletin and history behind them. Routine briefs are paced so you are never flooded."
      />

      <WaitingForYou {...waiting} />

      <div className="mt-6">
        <BriefInbox response={data} />
      </div>
    </div>
  );
}
