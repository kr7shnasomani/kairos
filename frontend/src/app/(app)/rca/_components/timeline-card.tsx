"use client";

import { Timeline, type TimelineEvent } from "@/components/ui";
import { Card, CardDescription, CardHeader, CardTitle } from "@/components/ui-card";
import type { RcaPack } from "@/lib/types";

const SOURCE_TONE: Record<string, TimelineEvent["tone"]> = {
  neo4j: "verified",
  historian: "info",
  operational_events: "neutral",
  quarantine: "caution",
};

const SOURCE_LABEL: Record<string, string> = {
  neo4j: "graph",
  historian: "telemetry",
  operational_events: "plant events",
  quarantine: "unverified",
};

/** UTC, with the year when it differs from the incident's: the failure-history lookup reaches five
 *  years back, so "18 Jun 06:12" in local time could be any of them. */
function stamp(value: string, incidentYear: number): string {
  const at = new Date(value);
  if (!value || Number.isNaN(at.getTime())) return "Time unknown";
  const sameYear = at.getUTCFullYear() === incidentYear;
  return `${at.toLocaleString("en-GB", {
    day: "2-digit", month: "short", ...(sameYear ? {} : { year: "numeric" }), hour: "2-digit", minute: "2-digit", timeZone: "UTC",
  })} UTC`;
}

function toTimelineEvents(pack: RcaPack): TimelineEvent[] {
  const incidentYear = new Date(pack.incident_date).getUTCFullYear();
  return (pack.timeline ?? []).map((e, i) => {
    // A graph event can carry no type; that used to crash the whole page on `.replace`.
    const type = e.event_type || "event";
    return {
      id: `${type}-${i}`,
      timestamp: stamp(e.occurred_at, incidentYear),
      label: type.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase()),
      description: e.description,
      tone: SOURCE_TONE[e.source] ?? "neutral",
      meta: SOURCE_LABEL[e.source] ?? e.source,
    };
  });
}

/** Chronological evidence spine for the investigation pack, up to the end of the incident day. */
export function TimelineCard({ pack }: { pack: RcaPack }) {
  return (
    <Card className="overflow-hidden shadow-sm">
      <CardHeader className="border-b border-line p-4 sm:px-5">
        <CardTitle className="text-sm">Timeline</CardTitle>
        <CardDescription>Events leading up to the incident, oldest first, times in UTC.</CardDescription>
      </CardHeader>
      <div className="p-4 sm:p-5"><Timeline events={toTimelineEvents(pack)} /></div>
    </Card>
  );
}
