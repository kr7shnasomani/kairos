"use client";

import { Suspense, useEffect, useState } from "react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Bar, BarChart, CartesianGrid, Legend, Tooltip, XAxis, YAxis } from "recharts";
import type { OperationalEvent } from "@/lib/types";
import { getEvents, getEventSummary } from "@/lib/api";
import { useFetch } from "@/lib/use-fetch";
import { getMe } from "@/lib/auth";
import { useRole, RESOLVE_ROLES, visibleTo } from "@/components/use-role";
import { Button, DataTable, EmptyState, FilterTabs, PageHeader, Pager, StatusBadge, Timestamp, statusTone, type TableColumn } from "@/components/ui";
import { AXIS, ChartContainer, GRID, TOOLTIP } from "@/components/charts";
import { useReducedMotion } from "@/lib/motion";
import { plainError, relativeTime } from "@/lib/utils";
import { label } from "@/lib/labels";
import { EmitPanel } from "./_components/emit-panel";

import { Icon } from "@/components/icon";
/** OperationalEvent re-mapped so it satisfies DataTable's Record constraint. */
type EventRow = Pick<OperationalEvent, keyof OperationalEvent>;

const PAGE_SIZE = 25;
const CHART_DAYS = 14;

// Severity order, not alphabetical: the filter tabs and the chart legend read most severe first.
const PRIORITY_RANK: Record<string, number> = { critical: 0, high: 1, normal: 2, low: 3 };
const rankOf = (p: string) => PRIORITY_RANK[p] ?? 99;

/** Chart colour comes from the VALUE, never its index in the series. Normal is info blue, the same
 *  tone as its badge in the table; only critical takes danger red. */
const PRIORITY_FILL: Record<string, string> = {
  critical: "var(--danger)",
  high: "var(--caution)",
  normal: "var(--info)",
  low: "var(--muted)",
};
const priorityFill = (priority: string) => PRIORITY_FILL[priority] ?? "var(--muted)";

// ponytail: first known payload string wins; extend the key list if new event
// types grow their own summary field.
const SUMMARY_KEYS = ["alarm_description", "findings", "tag_out_reason", "description", "summary"] as const;
const UUID_LIKE = /^[0-9a-f]{8}-[0-9a-f]{4}-/i;
function describeEvent(e: EventRow): string {
  for (const key of SUMMARY_KEYS) {
    const v = e.payload?.[key];
    if (typeof v === "string" && v) return v;
  }
  // Permits and handovers carry no free-text summary; say what they are rather than repeating the type.
  const p = e.payload ?? {};
  if (e.event_type === "ptw_generated" && typeof p.ptw_type === "string") {
    return `${label(p.ptw_type)} permit${typeof p.work_area === "string" ? `, ${p.work_area}` : ""}`;
  }
  if (e.event_type === "shift_handover" && typeof p.outgoing_shift_lead_id === "string" && typeof p.incoming_shift_lead_id === "string"
      && !UUID_LIKE.test(p.outgoing_shift_lead_id) && !UUID_LIKE.test(p.incoming_shift_lead_id)) {
    return `${p.outgoing_shift_lead_id} handing over to ${p.incoming_shift_lead_id}`;
  }
  return label(e.event_type);
}

const eventHref = (id: string) => `/events/${encodeURIComponent(id)}`;

// Columns appear as the width allows: below md the asset and description fold under the type, and
// below xl the description does and the time is relative (the exact UTC time is its tooltip).
const COLUMNS: TableColumn<EventRow>[] = [
  {
    key: "occurred_at", label: "Occurred", className: "w-[5.5rem] xl:w-[12rem]",
    render: (r) => (
      <>
        <span className="tabular whitespace-nowrap text-caption text-muted xl:hidden" title={r.occurred_at}>{relativeTime(r.occurred_at)}</span>
        <span className="hidden xl:block"><Timestamp value={r.occurred_at} /></span>
      </>
    ),
  },
  {
    key: "priority", label: "Priority", className: "w-[6rem]",
    render: (r) => <StatusBadge tone={statusTone(r.priority)}>{label(r.priority)}</StatusBadge>,
  },
  {
    key: "event_type", label: "Type", className: "xl:w-[17%]",
    render: (r) => (
      <>
        {/* A real link, so every row (a handover has no asset link) opens from the keyboard. */}
        <Link href={eventHref(r.event_id)} onClick={(e) => e.stopPropagation()} title={label(r.event_type)} className="block truncate font-semibold text-ink hover:underline">
          {label(r.event_type)}
        </Link>
        <span className="block truncate text-caption text-muted md:hidden">{[r.asset_id, describeEvent(r)].filter(Boolean).join(", ")}</span>
        <span className="hidden truncate text-caption text-muted md:block xl:hidden">{describeEvent(r)}</span>
      </>
    ),
  },
  {
    key: "asset_id", label: "Asset", className: "hidden w-[9rem] md:table-cell",
    render: (r) => r.asset_id
      ? <Link href={`/assets/${encodeURIComponent(r.asset_id)}`} onClick={(event) => event.stopPropagation()} className="tabular whitespace-nowrap text-caption font-medium text-link">{r.asset_id}</Link>
      : <span className="text-muted">None</span>,
  },
  {
    key: "description", label: "Description", className: "hidden xl:table-cell",
    render: (r) => <span className="block truncate text-muted" title={describeEvent(r)}>{describeEvent(r)}</span>,
  },
  {
    key: "acknowledged", label: "Status", className: "hidden w-[8rem] md:table-cell",
    render: (r) => <StatusBadge tone={r.acknowledged ? "verified" : "neutral"}>{r.acknowledged ? "Acknowledged" : "Pending"}</StatusBadge>,
  },
];

const dayLabel = (day: string) =>
  new Date(`${day}T00:00:00Z`).toLocaleDateString(undefined, { day: "numeric", month: "short", timeZone: "UTC" });

export default function EventsPage() {
  // `useSearchParams` needs a Suspense boundary.
  return (
    <Suspense>
      <EventsView />
    </Suspense>
  );
}

function EventsView() {
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const role = useRole();
  const canEmit = visibleTo(RESOLVE_ROLES, role);
  const reduced = useReducedMotion();

  // Filters and page live in the URL, so a reload or a shared link keeps them.
  const typeFilter = params.get("type") ?? "";
  const priorityFilter = params.get("priority") ?? "";
  const query = params.get("q") ?? "";
  const page = Math.max(0, Math.floor(Number(params.get("page")) || 1) - 1);
  const setParams = (next: Record<string, string>) => {
    const qs = new URLSearchParams(params.toString());
    for (const [k, v] of Object.entries(next)) if (v) qs.set(k, v); else qs.delete(k);
    if (!("page" in next)) qs.delete("page"); // a filter change starts at the first page
    router.replace(qs.size ? `${pathname}?${qs}` : pathname, { scroll: false });
  };

  // The search box answers each keystroke; the URL (and the API) follow once typing pauses.
  const [search, setSearch] = useState(query);
  // The URL changed from outside the box (back button, a shared link): show its query.
  const [shownQuery, setShownQuery] = useState(query);
  if (query !== shownQuery) {
    setShownQuery(query);
    if (query !== search.trim()) setSearch(query);
  }
  useEffect(() => {
    if (search.trim() === query) return;
    const t = setTimeout(() => setParams({ q: search.trim() }), 300);
    return () => clearTimeout(t);
  });

  const [reload, setReload] = useState(0);
  const filters = { event_type: typeFilter, priority: priorityFilter, q: query };
  const list = useFetch(() => getEvents({ ...filters, limit: PAGE_SIZE, offset: page * PAGE_SIZE }), [typeFilter, priorityFilter, query, page, reload]);
  const summary = useFetch(() => getEventSummary(filters), [typeFilter, priorityFilter, query, reload]);
  const failed = list.status === "error" ? list : summary.status === "error" ? summary : null;
  const events = list.status === "live" ? list.data.items : [];
  const matched = list.status === "live" ? list.data.total : 0;
  const facets = summary.status === "live" ? summary.data : null;

  const [siteId, setSiteId] = useState("SITE_001");
  const [userId, setUserId] = useState("dev-user");
  const [showEmitter, setShowEmitter] = useState(false);
  useEffect(() => { getMe().then((u) => { if (u) { setSiteId(u.site_id); setUserId(u.user_id); } }); }, []);

  // A selected tab stays even when the other filters leave it at zero, so it can be cleared.
  const withSelected = (counts: Record<string, number | undefined>, selected: string) =>
    selected && !(selected in counts) ? { ...counts, [selected]: 0 } : counts;
  const priorityCounts = withSelected(facets?.by_priority ?? {}, priorityFilter);
  const typeCounts = withSelected(facets?.by_type ?? {}, typeFilter);
  const priorities = Object.keys(priorityCounts).sort((a, b) => rankOf(a) - rankOf(b));
  const types = Object.keys(typeCounts).sort((a, b) => label(a).localeCompare(label(b)));
  // Series only for priorities the chart actually holds, stacked least severe at the bottom.
  const series = priorities.filter((p) => facets?.daily.some((d) => d[p as keyof typeof d]));
  const trend = (facets?.daily ?? []).map((d) => ({ ...d, day: dayLabel(d.day) }));

  const hasFilters = !!(query || typeFilter || priorityFilter);
  const pages = Math.max(1, Math.ceil(matched / PAGE_SIZE));
  const retry = () => setReload((r) => r + 1);
  // A page past the end (a stale link, or a filter that shrank the set) goes to the last real page.
  const pastEnd = list.status === "live" && page > 0 && events.length === 0 && matched > 0;
  useEffect(() => {
    if (pastEnd) setParams({ page: pages > 1 ? String(pages) : "" });
  });

  return (
    <div data-testid="events-workspace" className="mx-auto max-w-[1400px]">
      <PageHeader
        title="Operational Events"
        lede="The live feed of work orders, alarms, permits, tag-outs, inspections and shift handovers from the plant's systems. Each event can trigger a brief, and together they form the operating history shown on every asset."
        actions={canEmit && <Button variant="primary" className="h-11 sm:h-9" onClick={() => setShowEmitter((open) => !open)}>{showEmitter ? "Close emitter" : "Emit event"}</Button>}
      />

      {canEmit && showEmitter && <EmitPanel siteId={siteId} userId={userId} demo={role === "demo"} onEmitted={retry} />}

      {failed ? (
        <section role="alert" className="mt-6 rounded-xl border border-line bg-surface p-8 text-center">
          <p className="text-body font-medium text-ink">Couldn&apos;t load operational events.</p>
          <p className="mt-1 text-caption text-muted">{plainError(failed.error)}</p>
          <Button className="mt-4" onClick={retry}>Retry</Button>
        </section>
      ) : (
        <>
          <section data-testid="events-filter-toolbar" className="mt-5 flex flex-wrap items-center gap-3">
            <FilterTabs
              label="Priority"
              tabs={[{ key: "", label: "All priorities" }, ...priorities.map((p) => ({ key: p, label: label(p), count: priorityCounts[p] }))]}
              active={priorityFilter}
              onChange={(p) => setParams({ priority: p })}
            />
            <FilterTabs
              label="Event type"
              tabs={[{ key: "", label: "All types" }, ...types.map((t) => ({ key: t, label: label(t), count: typeCounts[t] }))]}
              active={typeFilter}
              onChange={(t) => setParams({ type: t })}
            />
            <label className="flex h-11 min-w-[290px] flex-1 items-center gap-2 rounded-lg border border-line bg-surface px-3 focus-within:border-accent sm:h-9 sm:max-w-[340px]">
              <Icon name="magnifying-glass" size={16} className="shrink-0 text-muted" />
              <input type="text" aria-label="Search events" placeholder="Search description, asset or ID" value={search} onChange={(e) => setSearch(e.target.value)} className="min-w-0 flex-1 bg-transparent text-body outline-none placeholder:text-muted" />
              {search && (
                <button type="button" aria-label="Clear search" onClick={() => { setSearch(""); setParams({ q: "" }); }} className="-mr-1 grid size-7 shrink-0 place-items-center rounded text-muted hover:text-ink">
                  <Icon name="x" size={14} />
                </button>
              )}
            </label>
          </section>

          <ChartContainer
            className="mt-4"
            title="Event volume"
            sub={`Events per day by priority, last ${CHART_DAYS} days (UTC)`}
            height={180}
            loading={summary.status === "loading"}
            empty={series.length === 0 && "No events in the last 14 days"}
          >
            <BarChart data={trend} margin={{ top: 4, right: 8, bottom: 0, left: 0 }} barCategoryGap="22%" accessibilityLayer title={`Events per day by priority, last ${CHART_DAYS} days`}>
              <CartesianGrid {...GRID} />
              <XAxis dataKey="day" {...AXIS} interval="preserveStartEnd" minTickGap={28} />
              <YAxis {...AXIS} width={32} allowDecimals={false} tickCount={5} interval={0} />
              <Tooltip {...TOOLTIP} cursor={{ fill: "var(--surface-2)" }} />
              <Legend
                iconType="circle"
                iconSize={8}
                itemSorter={(item) => rankOf(String(item.dataKey))}
                formatter={(value) => <span className="text-muted">{value}</span>}
                wrapperStyle={{ fontSize: 11 }}
              />
              {[...series].reverse().map((p) => (
                <Bar key={p} dataKey={p} name={label(p)} stackId="volume" fill={priorityFill(p)} isAnimationActive={!reduced} />
              ))}
            </BarChart>
          </ChartContainer>

          <section data-testid="events-table" className="mt-4">
            <p className="tabular mb-2 min-h-5 text-caption font-medium text-muted">
              {list.status === "live" && facets && (hasFilters ? `${matched} of ${facets.total} events` : `${facets.total} events`)}
            </p>
            <DataTable<EventRow>
              columns={COLUMNS}
              rows={events}
              keyFn={(r) => r.event_id}
              loading={list.status === "loading"}
              minWidth={340}
              onRowClick={(r) => router.push(eventHref(r.event_id))}
              emptyState={<EmptyState message={hasFilters ? "No events match these filters." : canEmit ? "No events yet. Emit one to see the flow end to end." : "No operational events recorded."} />}
            />
            {list.status === "live" && pages > 1 && (
              <Pager
                label="Event pages"
                start={page * PAGE_SIZE + 1}
                end={Math.min((page + 1) * PAGE_SIZE, matched)}
                total={matched}
                prev={page === 0 ? null : () => setParams({ page: page > 1 ? String(page) : "" })}
                next={page + 1 >= pages ? null : () => setParams({ page: String(page + 2) })}
              />
            )}
          </section>
        </>
      )}
    </div>
  );
}
