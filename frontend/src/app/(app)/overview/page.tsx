"use client";

// Management overview — KPI strip (deep-linked), 14-day event trend, ranked
// attention queue, live signals feed, system health. One useFetch drives
// every zone: loading skeletons → live data → error + retry.
import { useMemo, useState, useSyncExternalStore } from "react";
import { Bar, BarChart, CartesianGrid, Tooltip, XAxis, YAxis } from "recharts";
import { AXIS, ChartCard, GRID, TONE_VAR, TOOLTIP } from "@/components/charts";
import { Button, ButtonLink, KpiCard, PageHeader } from "@/components/ui";
import type { Fetched } from "@/lib/api";
import { getComplianceDashboard, getEventSummary, getEvents, getHealthDetailed, getPendingConflictTotal, getPendingQuarantineTotal, getPlantState, getSlaReport } from "@/lib/api";
import { getMe } from "@/lib/auth";
import { useReducedMotion, useScrollReveal } from "@/lib/motion";
import type { ComplianceDashboard, EventSummary, OperationalEvent, PlantState, SlaReport } from "@/lib/types";
import { useFetch } from "@/lib/use-fetch";
import { AttentionList } from "./_components/attention-list";
import { STATE_META } from "./plant-state/_components/state-meta";
import { HealthStrip } from "./_components/health-strip";
import { SignalsFeed } from "./_components/signals-feed";

/** Each source is null when its request failed, so a tile can say so instead of showing a dash. */
interface Overview {
  conflictsTotal: number | null;
  quarantineTotal: number | null;
  sla: SlaReport | null;
  compliance: ComplianceDashboard | null;
  events: OperationalEvent[] | null;
  daily: EventSummary["daily"] | null;
}

const FEED_SIZE = 30;

/** The state word in the header. `danger` keeps the white of its red button. */
const STATE_TEXT = { verified: "text-verified-bright", caution: "text-caution", danger: "", neutral: "text-muted" };

/** The core situational-awareness sources in parallel. System health is fetched separately (see
 *  ManagementPage): it pings every cloud store (~2.5s) and must never block the core data. */
async function fetchOverview(): Promise<Fetched<Overview>> {
  // allSettled: one slow or failing source used to blank every tile on the page. A source that
  // fails now reads as unavailable in its own tile; only all of them failing is a page error.
  const settled = await Promise.allSettled([
    getPendingConflictTotal(),
    getPendingQuarantineTotal(),
    getSlaReport(),
    getComplianceDashboard(),
    getEvents({ limit: FEED_SIZE }),
    // The chart counts the server's day buckets over every event, in the viewer's days, as the
    // Events page does: paging the list here capped a busy fortnight and drew a different chart.
    getEventSummary(),
  ] as const);
  if (settled.every((r) => r.status === "rejected")) throw (settled[0] as PromiseRejectedResult).reason;
  const [cr, qr, sr, dr, er, sm] = settled.map((r) => (r.status === "fulfilled" ? r.value.data : null)) as [
    { total: number | null } | null,
    { total: number | null } | null,
    SlaReport | null,
    ComplianceDashboard | null,
    { items: OperationalEvent[] } | null,
    EventSummary | null,
  ];
  return {
    data: {
      conflictsTotal: cr?.total ?? null,
      quarantineTotal: qr?.total ?? null,
      sla: sr,
      compliance: dr,
      events: er?.items ?? null,
      daily: sm?.daily ?? null,
    },
    source: "live",
  };
}

/** The plant operating state for the caller's site, for the header badge. */
async function fetchPlantState(): Promise<Fetched<PlantState | null>> {
  const me = await getMe();
  return me?.site_id ? getPlantState(me.site_id) : { data: null, source: "live" };
}

const dayLabel = (day: string) =>
  new Date(`${day}T00:00:00Z`).toLocaleDateString(undefined, { day: "numeric", month: "short", timeZone: "UTC" });

const PHONE = "(max-width: 639px)";
const subscribePhone = (cb: () => void) => {
  const mq = window.matchMedia(PHONE);
  mq.addEventListener("change", cb);
  return () => mq.removeEventListener("change", cb);
};

/** A dropped request surfaces as a bare `TypeError` (Chrome "Failed to fetch", Firefox
 *  "NetworkError…", Safari "Load failed"); say what it means. Any other TypeError is a bug, shown as is. */
const errorText = (e: Error) =>
  e instanceof TypeError && /fetch|network|load failed/i.test(e.message) ? "Can't reach the server." : e.message;

export default function ManagementPage() {
  // A partial failure is a live state with nulls, which has no `retry` of its own: refetch by key.
  const [reload, setReload] = useState(0);
  const state = useFetch(fetchOverview, [reload]);
  const retry = () => setReload((n) => n + 1);
  const loading = state.status === "loading";
  const data = state.status === "live" ? state.data : null;

  // Health is a secondary strip on its own fetch — a slow/failed cloud ping shows an
  // inline "unavailable" state instead of blanking the whole overview.
  const healthState = useFetch(getHealthDetailed);
  const health = healthState.status === "live" ? healthState.data : null;
  const healthLoading = healthState.status === "loading";
  // The badge links to the plant-state page, so it shows the operating state (normal, turnaround,
  // shutdown, emergency), not system health: it read "Healthy" during a shutdown.
  const plantFetch = useFetch(fetchPlantState);
  const plantMeta = plantFetch.status === "live" && plantFetch.data ? STATE_META[plantFetch.data.state] : null;
  const plantFailed = plantFetch.status === "error";

  const reduced = useReducedMotion();
  // Every date label fits a desktop axis; a phone shows every third so they never collide.
  const phone = useSyncExternalStore(subscribePhone, () => window.matchMedia(PHONE).matches, () => false);
  const trend = useMemo(
    () => data?.daily?.map((d) => ({ day: dayLabel(d.day), count: (d.critical ?? 0) + (d.high ?? 0) + (d.normal ?? 0) + (d.low ?? 0) })) ?? null,
    [data],
  );
  // All-zero series draws a misleading flat line — show nothing instead.
  const spark = useMemo(() => {
    const s = trend?.map((b) => b.count);
    return s?.some((v) => v > 0) ? s : undefined;
  }, [trend]);

  const overdueSla = data?.sla ? data.sla.overdue_conflicts_total + data.sla.overdue_quarantine_total : null;
  const criticalGaps = data?.compliance?.total_gaps.critical ?? null;
  const missing = (v: number | null) => (v === null ? "Unavailable" : v);

  const { ref: attentionRef, revealed: attentionRevealed } = useScrollReveal<HTMLDivElement>();
  const { ref: signalsRef, revealed: signalsRevealed } = useScrollReveal<HTMLDivElement>();
  const revealCls = (revealed: boolean) =>
    `min-w-0 transition-[opacity,transform] duration-500 ease-out ${revealed ? "translate-y-0 opacity-100" : "translate-y-3 opacity-0"}`;

  return (
    <div data-testid="overview-workspace" className="mx-auto max-w-[1400px]">
      <PageHeader
        title="Plant Overview"
        info="The state of the plant at a glance: what needs a decision, what sits in review, which deadlines are overdue and where compliance evidence is missing. The chart below shows what the plant has been doing over the last two weeks."
        actions={
          <>
            {/* The same box as its neighbour: only the state word takes a colour, and an emergency fills it red. */}
            <ButtonLink href="/overview/plant-state" variant={plantMeta?.tone === "danger" ? "danger" : "ghost"} className="group text-caption">
              Plant state{(plantFailed || plantMeta) && ": "}
              {(plantFailed || plantMeta) && (
                <span className={`transition-colors duration-150 group-hover:text-inherit group-focus-visible:text-inherit ${plantMeta ? STATE_TEXT[plantMeta.tone] : "text-muted"}`}>
                  {plantMeta?.label ?? "Unavailable"}
                </span>
              )}
            </ButtonLink>
            <ButtonLink href="/overview/cross-site" className="text-caption">
              Cross-site patterns
            </ButtonLink>
          </>
        }
      />

      {state.status === "error" ? (
        <section data-testid="overview-error" className="mt-6 rounded-xl border border-line bg-surface p-8 text-center">
          <p className="text-body font-medium text-ink">Couldn&apos;t load the overview.</p>
          <p className="mt-1 text-caption text-muted">{errorText(state.error)}</p>
          <Button onClick={retry} className="mt-4">Retry</Button>
        </section>
      ) : (
        <>
          {/* KPI strip — deep-linked tiles; numbers count up as live data lands */}
          <div data-testid="overview-kpis" className="mt-6 mesh stagger grid-cols-2 lg:grid-cols-4">
            <KpiCard label="Unresolved conflicts" value={data && missing(data.conflictsTotal)} sub="open or pending MoC" tone={data?.conflictsTotal === null ? "neutral" : "caution"} href="/governance/conflicts" loading={loading} />
            <KpiCard label="Quarantine backlog" value={data && missing(data.quarantineTotal)} sub="items in review queue" tone={data?.quarantineTotal === null ? "neutral" : "info"} href="/governance/quarantine" loading={loading} />
            <KpiCard label="Overdue SLA items" value={data && missing(overdueSla)} sub="past deadline" tone={overdueSla === null ? "neutral" : "danger"} href="/governance/sla" loading={loading} />
            <KpiCard label="Critical gaps" value={data && missing(criticalGaps)} sub="compliance findings" tone={criticalGaps === null ? "neutral" : criticalGaps === 0 ? "verified" : "danger"} href="/compliance" loading={loading} />
          </div>

          {/* Event volume trend — the page's live pulse (AC10 waived: chart stays) */}
          <div className="mt-4">
            <ChartCard
              title="Operational events"
              sub="Daily volume, last 14 days"
              height={180}
              loading={loading}
              error={data !== null && trend === null && "Couldn't load the event counts."}
              onRetry={retry}
              empty={trend !== null && trend.every((b) => b.count === 0) && "No events in this window."}
            >
              {/* Daily counts are discrete, so bars: a smoothed area drew a hump of
                  fractional events between integer days. Every bar is the full brand accent. */}
              <BarChart data={trend ?? []} margin={{ top: 4, right: 4, left: 0, bottom: 0 }} barCategoryGap="22%" accessibilityLayer title="Operational events per day, last 14 days">
                <CartesianGrid {...GRID} />
                <XAxis dataKey="day" {...AXIS} interval={phone ? 2 : 0} />
                <YAxis {...AXIS} allowDecimals={false} interval={0} width={36} />
                <Tooltip {...TOOLTIP} cursor={{ fill: "var(--surface-2)" }} />
                <Bar dataKey="count" name="Events" fill={TONE_VAR.info} isAnimationActive={!reduced} />
              </BarChart>
            </ChartCard>
          </div>

          {/* Triage (wider) + signals feed — two independent column stacks so a
              short attention card never strands blank space beside the feed. */}
          <div data-testid="overview-priority-layout" className="mt-4 grid items-stretch gap-4 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
            <div ref={attentionRef} className={revealCls(attentionRevealed)}>
              <AttentionList
                sla={data?.sla ?? null}
                compliance={data?.compliance ?? null}
                loading={loading}
                failed={data === null ? [] : [...(data.sla === null ? ["overdue items"] : []), ...(data.compliance === null ? ["compliance gaps"] : [])]}
                onRetry={retry}
              />
              <HealthStrip health={health} loading={healthLoading} onRetry={healthState.status === "error" ? healthState.retry : undefined} />
            </div>
            {/* The left column sets the row height; on lg the feed fills that height and scrolls
                inside it (absolute inset-0). A grid row otherwise grows to the tallest child, so the
                30-row feed ran 1,300 px past the left column. Below lg it stacks at natural height. */}
            <div ref={signalsRef} className={`${revealCls(signalsRevealed)} lg:relative`} style={{ transitionDelay: "100ms" }}>
              <div className="lg:absolute lg:inset-0">
                <SignalsFeed
                  events={data?.events ?? []}
                  spark={spark}
                  loading={loading}
                  onRetry={data !== null && data.events === null ? retry : undefined}
                />
              </div>
            </div>
          </div>
        </>
      )}
    </div>
  );
}
