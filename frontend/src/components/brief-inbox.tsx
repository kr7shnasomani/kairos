"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { GOVERNOR_UPDATED } from "@/lib/api";
import type { AuthorityLevel, Brief, BriefPriority, BriefsResponse } from "@/lib/types";
import { cn, priorityMeta, relativeTime, triggerLabel } from "@/lib/utils";
import { Icon } from "./icon";
import { AuthorityBadge, DataTable, EmptyState, FilterTabs, KeepTags, StatusBadge, type TableColumn } from "./ui";

// PTW-critical first, then by priority order per EEMUA-191.
const PRIORITY_ORDER: BriefPriority[] = ["critical", "high", "normal", "medium", "low"];

/** Critical and high start open; the routine groups start closed with their counts showing. */
const OPEN_BY_DEFAULT: BriefPriority[] = ["critical", "high"];

/** Rows per page within a priority, the app's list size. */
const PAGE_SIZE = 25;

// The priority sections replace the old "Critical" tab.
type FilterKey = "all" | "unacknowledged";

function GovernorBanner({ response }: { response: BriefsResponse }) {
  const gov = response.governor_state;
  const pct = Math.min(100, Math.round((gov.push_count_last_hour / gov.ceiling) * 100));
  const atCeiling = gov.state === "suppressed";
  const held = response.suppressed_held ?? [];

  if (!atCeiling && response.suppressed_count === 0) {
    return null;
  }

  const queued = response.suppressed_count;
  return (
    <section aria-label="Brief delivery governor" className="rounded-xl border border-line bg-surface">
      <div className="flex items-center gap-5 px-4 py-3.5">
        <div className="min-w-0 flex-1">
          <p className="text-body font-semibold text-ink">
            {queued > 0
              ? `${queued} routine brief${queued !== 1 ? "s" : ""} queued`
              : "Delivery paused until the hour rolls over"}
          </p>
          <p className="mt-0.5 text-caption text-pretty text-muted">
            The EEMUA 191 governor sends each operator at most {gov.ceiling} pushes an hour, so routine briefs wait their
            turn. Permits and safety briefs are never held.
            {response.next_delivery_allowed_at && <> Next delivery {relativeTime(response.next_delivery_allowed_at)}.</>}
          </p>
        </div>
        <div className="w-28 shrink-0 text-right">
          <p className={cn("tabular text-title font-semibold", atCeiling ? "text-danger" : "text-ink")}>
            {gov.push_count_last_hour}<span className="text-body font-normal text-muted">/{gov.ceiling}</span>
          </p>
          <p className="text-micro uppercase tracking-[0.1em] text-muted">pushes this hour</p>
          <div className="mt-1.5 h-1 overflow-hidden bg-line">
            <div className={cn("h-full", atCeiling ? "bg-danger" : "bg-accent")} style={{ width: `${pct}%` }} />
          </div>
        </div>
      </div>

      {/* What is waiting, not just how many: a bare count cannot answer "does it concern my asset", which
          decides whether to act. Closed by default so a long queue never pushes the real briefs off screen. */}
      {held.length > 0 && (
        <details className="group border-t border-line">
          <summary className="flex min-h-11 cursor-pointer list-none items-center gap-2 px-4 text-caption font-medium text-muted transition-colors hover:text-ink">
            <Icon name="caret-right" size={12} className="transition-transform group-open:rotate-90" />
            Show the queued briefs
          </summary>
          <ul className="space-y-1.5 px-4 pb-3">
            {held.map((b) => (
              <li key={b.brief_id} className="flex items-baseline justify-between gap-3 text-caption">
                {/* A link: queued briefs could be seen but not opened. */}
                <Link href={`/briefs/${encodeURIComponent(b.brief_id)}`} className="min-w-0 flex-1 truncate text-muted hover:underline">
                  <span className="font-medium text-ink">{b.headline}</span>
                  {b.asset_id ? <>, {b.asset_id}</> : null}
                </Link>
                <span className="tabular shrink-0 text-muted">{relativeTime(b.delivered_at)}</span>
              </li>
            ))}
          </ul>
        </details>
      )}
    </section>
  );
}

type BriefRow = Pick<Brief, keyof Brief>;

const frozen = (b: Brief) => !!(b.frozen || b.delivery_frozen);
/** A permit is urgent only while a signature is owed; a signed-off one is like any brief. */
const openPermit = (b: Brief) => b.requires_countersignature && !b.countersigned_by;
// Cited quarantine sources, or the engine's own flags: a brief can rest on unverified input it does not cite.
const unverified = (b: Brief) => Math.max(b.sources.filter((s) => s.is_quarantine).length, b.quarantine_flags?.length ?? 0);
/** One name per kind: the permit engine's `ptw` and `ptw_generated` both read "Permit to Work". */
const typeLabel = (b: Brief) => (b.requires_countersignature ? "Permit to Work" : triggerLabel(b.trigger_event_type));

function Status({ b }: { b: Brief }) {
  const flags = unverified(b);
  return (
    <span className="flex flex-col items-start gap-1">
      {frozen(b) ? (
        <span title={b.freeze_reason ?? undefined}>
          <StatusBadge tone="info"><Icon name="lock-simple" className="size-3" />Frozen</StatusBadge>
        </span>
      ) : openPermit(b) ? (
        // Once the recipient has signed, the permit is waiting on the second signature only.
        <StatusBadge tone="danger">{b.acknowledged_by ? "Awaiting countersignature" : "Needs countersignature"}</StatusBadge>
      ) : b.acknowledged_at ? (
        <StatusBadge tone="verified">Acknowledged</StatusBadge>
      ) : (
        <StatusBadge tone="neutral">Unacknowledged</StatusBadge>
      )}
      {flags > 0 && <StatusBadge tone="caution">{flags} unverified</StatusBadge>}
    </span>
  );
}

const COLUMNS: TableColumn<BriefRow>[] = [
  {
    key: "type",
    label: "Type",
    className: "hidden w-36 @3xl:table-cell",
    render: (b) => <span className="text-caption text-muted">{typeLabel(b)}</span>,
  },
  {
    key: "headline",
    label: "Brief",
    render: (b) => (
      <div className="min-w-0 py-0.5">
        {/* Unread in bold, like a mail inbox: what still needs acknowledging stands out. */}
        <Link
          href={`/briefs/${encodeURIComponent(b.brief_id)}`}
          onClick={(e) => e.stopPropagation()}
          className={cn("block break-words text-body hover:underline", b.acknowledged_at ? "font-normal text-ink" : "font-semibold text-ink", frozen(b) && "text-muted")}
        >
          <KeepTags text={b.headline} />
        </Link>
        {/* Each column a narrow table hides moves under the title. The breakpoints are the table's
            own width (the section is the container), not the window's: beside the 316 px rail a
            1100 px window left the title column no room at all. */}
        <div className="mt-1.5 flex flex-col items-start gap-1.5 @5xl:hidden">
          <span className="flex flex-wrap gap-x-3 text-label text-muted">
            <span className="@3xl:hidden">{typeLabel(b)}</span>
            {b.asset_id && <span className="tabular">{b.asset_id}</span>}
          </span>
          <span className="@xl:hidden"><Status b={b} /></span>
        </div>
      </div>
    ),
  },
  {
    key: "asset_id",
    label: "Asset",
    className: "hidden w-36 @5xl:table-cell",
    render: (b) => <span className="tabular text-caption text-muted">{b.asset_id ?? "Site-wide"}</span>,
  },
  { key: "status", label: "Status", className: "hidden w-56 @xl:table-cell", render: (b) => <Status b={b} /> },
  {
    key: "evidence",
    label: "Evidence",
    className: "hidden w-44 @5xl:table-cell",
    render: (b) =>
      b.sources.length > 0 ? (
        <span className="flex flex-col items-start gap-1">
          <AuthorityBadge level={b.sources.reduce<number>((m, s) => Math.min(m, s.authority_level), 5) as AuthorityLevel} />
          <span className="text-label text-muted">{b.sources.length} source{b.sources.length === 1 ? "" : "s"}</span>
        </span>
      ) : (
        // A handover brief summarises plant events and cites no document; an L5 badge here would invent one.
        <span className="text-label text-muted">Plant events</span>
      ),
  },
  {
    key: "delivered_at",
    label: "Age",
    align: "right",
    className: "w-24",
    sortValue: (b) => b.delivered_at,
    render: (b) => <span className="tabular text-label text-muted">{relativeTime(b.delivered_at)}</span>,
  },
];

/** One priority as a table, its name and count in the table's own top bar. Critical never
 *  collapses: a permit owed a signature must not sit behind a click. The others fold to the bar. */
function PrioritySection({ priority, briefs }: { priority: BriefPriority; briefs: Brief[] }) {
  const router = useRouter();
  const [open, setOpen] = useState(OPEN_BY_DEFAULT.includes(priority));
  const meta = priorityMeta(priority);
  const fixed = priority === "critical";
  const name = (
    <>
      <StatusBadge tone={meta.tone}>{meta.label}</StatusBadge>
      <span className="text-caption text-muted">{briefs.length} brief{briefs.length === 1 ? "" : "s"}</span>
    </>
  );
  const bar = fixed ? (
    <div className="flex min-h-9 items-center gap-2.5">{name}</div>
  ) : (
    <button
      type="button"
      aria-expanded={open}
      onClick={() => setOpen((o) => !o)}
      className="-mx-3 -my-2 flex min-h-[3.25rem] flex-1 items-center gap-2.5 px-3 text-left transition-colors hover:bg-surface-2"
    >
      {name}
      {/* At the far end, so every priority's badge starts on the same line, Critical's included. */}
      <Icon name="caret-down" size={12} className={cn("ml-auto text-muted transition-transform", open && "rotate-180")} />
    </button>
  );
  return (
    <section aria-label={`${meta.label} briefs`} className="@container">
      {open || fixed ? (
        <DataTable<BriefRow>
          columns={COLUMNS}
          rows={briefs}
          keyFn={(b) => b.brief_id}
          pageSize={PAGE_SIZE}
          minWidth={300}
          toolbar={bar}
          pagerLabel={`${meta.label} briefs pages`}
          onRowClick={(b) => router.push(`/briefs/${encodeURIComponent(b.brief_id)}`)}
        />
      ) : (
        <div className="flex items-center border border-line bg-surface px-3 py-2">{bar}</div>
      )}
    </section>
  );
}

export function BriefInbox({ response }: { response: BriefsResponse }) {
  const { briefs } = response;
  const [filter, setFilter] = useState<FilterKey>("all");
  const { push_count_last_hour, ceiling, state } = response.governor_state;
  useEffect(() => {
    window.dispatchEvent(new CustomEvent(GOVERNOR_UPDATED, { detail: { push_count_last_hour, ceiling, state } }));
  }, [push_count_last_hour, ceiling, state]);

  const filterTabs = [
    { key: "all" as FilterKey, label: "All", count: briefs.length },
    { key: "unacknowledged" as FilterKey, label: "Unacknowledged", count: briefs.filter((b) => !b.acknowledged_at).length },
  ].filter((t) => t.key === "all" || t.count > 0);

  const filtered = filter === "unacknowledged" ? briefs.filter((b) => !b.acknowledged_at) : briefs;
  const groups = PRIORITY_ORDER.filter((p) => filtered.some((b) => b.priority === p));

  // Within a priority: permits still owed a signature first, then unread, then acknowledged. Every
  // permit used to float, so a closed one sat above seven unread briefs. Stable within each rank.
  const rank = (b: Brief) => (openPermit(b) ? 0 : b.acknowledged_at ? 2 : 1);
  const sortGroup = (group: Brief[]) => [...group].sort((a, b) => rank(a) - rank(b));

  const unreadShown = briefs.filter((b) => !b.acknowledged_at).length;

  return (
    <div className="space-y-4">
      {/* Unread only: acknowledged briefs are listed too but are not pending. */}
      {unreadShown > 0 && response.total_pending > unreadShown && (
        <p role="status" className="text-caption text-muted">
          Showing the {unreadShown} highest-priority unread briefs of {response.total_pending}. Acknowledge some to see the rest.
        </p>
      )}
      {/* On the page, like /documents. The pending and critical chips only repeated the tab counts;
          the governor gauge stays, as live state. */}
      <div data-testid="brief-toolbar" className="flex flex-col gap-3 md:flex-row md:items-center md:justify-between">
        <FilterTabs tabs={filterTabs} active={filter} onChange={(k) => setFilter(k as FilterKey)} />
        <span title="Briefs pushed to you in the last hour, against the hourly ceiling">
          <StatusBadge dot tone={response.governor_state.state === "suppressed" || response.suppressed_count > 0 ? "danger" : "verified"}>
            Governor <span className="tabular">{response.governor_state.push_count_last_hour}/{response.governor_state.ceiling}</span>
          </StatusBadge>
        </span>
      </div>

      <GovernorBanner response={response} />

      <div className="flex flex-col gap-4">
        {groups.length === 0 && <EmptyState message="No briefs in this view." />}
        {groups.map((p) => (
          <PrioritySection key={p} priority={p} briefs={sortGroup(filtered.filter((b) => b.priority === p))} />
        ))}
      </div>
    </div>
  );
}
