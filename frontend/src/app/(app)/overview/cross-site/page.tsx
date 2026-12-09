"use client";

import Link from "next/link";
import { EmptyState, PageHeader, StatusBadge, Button } from "@/components/ui";
import { Icon } from "@/components/icon";
import { getCrossSitePatterns } from "@/lib/api";
import { label, plural } from "@/lib/labels";
import type { CrossSitePattern } from "@/lib/types";
import { useFetch } from "@/lib/use-fetch";
import { relativeTime } from "@/lib/utils";
import { CardSkeleton } from "@/components/skeleton";

// A pattern is the same failure family on the same equipment class at more than one site, or
// recurring at one site while a sister site runs that class. The server sends counts and codes
// only, so nothing personal crosses a site boundary and there is no free text to render.

function PatternCard({ pattern, siteNames }: { pattern: CrossSitePattern; siteNames: Record<string, string> }) {
  const shared = pattern.kind === "shared";
  return (
    <li data-testid="cross-site-pattern" className="rounded-xl border border-line bg-surface p-4 shadow-sm">
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="text-body font-semibold text-ink">
          {label(pattern.failure_family.toLowerCase())} failures on {label(pattern.equipment_class)}
        </h2>
        {/* A category label, so no dot; caution, not danger: a pattern is a warning, not an alarm. */}
        <StatusBadge tone={shared ? "caution" : "neutral"}>
          {shared ? "Seen at more than one site" : "Advisory"}
        </StatusBadge>
      </div>
      <table className="mt-3 w-full table-fixed text-body">
        {/* Fixed columns, so every card's numbers line up whatever its site names. */}
        <colgroup>
          <col />
          <col className="w-[16%] sm:w-[22%]" />
          <col className="w-[20%] sm:w-[24%]" />
          <col className="w-[22%]" />
        </colgroup>
        <thead>
          <tr className="text-left text-label text-muted">
            <th scope="col" className="py-1 font-medium">Site</th>
            <th scope="col" className="py-1 text-right font-medium">Work orders</th>
            <th scope="col" className="py-1 text-right font-medium">Assets affected</th>
            <th scope="col" className="py-1 text-right font-medium">Last seen</th>
          </tr>
        </thead>
        <tbody>
          {pattern.sites.map((s) => (
            <tr key={s.site_id} className="border-t border-line">
              <td className="truncate py-1.5 text-ink" title={s.site_id}>{siteNames[s.site_id] ?? s.site_id}</td>
              <td className="py-1.5 text-right tabular-nums text-ink">{s.events}</td>
              <td className="py-1.5 text-right tabular-nums text-ink">
                {s.assets_affected} of {s.assets_in_class}
              </td>
              <td className="py-1.5 text-right text-muted">
                {s.last_seen ? <span className="whitespace-nowrap">{relativeTime(s.last_seen)}</span> : "Not seen here"}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </li>
  );
}

export default function CrossSiteAlertsPage() {
  const state = useFetch(() => getCrossSitePatterns(), []);

  return (
    <div data-testid="cross-site-workspace" className="mx-auto max-w-[1400px]">
      <Link href="/overview" className="inline-flex min-h-11 items-center gap-1.5 text-body text-muted hover:text-ink">
        <Icon name="caret-left" size={15} />
        Overview
      </Link>

      <PageHeader
        className="mt-4"
        title="Cross-Site Pattern Alerts"
        lede="Failure patterns that repeat on the same equipment class at more than one site, so a problem seen at one plant can warn the others. Only counts and failure codes cross a site boundary, never names or work order text."
      />

      {state.status === "loading" && (
        <CardSkeleton className="mt-6" lines={5} label="Loading cross-site patterns" />
      )}

      {state.status === "error" && (
        <div className="mt-6 flex flex-wrap items-center gap-3 rounded-xl border border-[color-mix(in_srgb,var(--danger)_30%,var(--line))] bg-[color-mix(in_srgb,var(--danger)_5%,var(--surface))] p-4 text-body text-ink">
          <span>Couldn&apos;t load cross-site patterns.</span>
          <Button onClick={state.retry}>Retry</Button>
        </div>
      )}

      {state.status === "live" && state.data.patterns.length === 0 && (
        <div data-testid="cross-site-empty" className="mt-6 rounded-xl border border-line bg-surface">
          <EmptyState
            message={
              state.data.sites.length < 2
                ? "Your account covers one site, so there is nothing to compare."
                : `No failure family has reached ${state.data.min_events} work orders on a shared equipment class in the last ${state.data.window_days} days.`
            }
          />
        </div>
      )}

      {state.status === "live" && state.data.patterns.length > 0 && (
        <>
          <p className="mt-6 text-caption text-muted">
            {plural(state.data.patterns.length, "pattern")} across {plural(state.data.sites.length, "site")} from work orders
            in the last {state.data.window_days} days. A pattern needs at least {state.data.min_events} work orders in one
            failure family at one site.
            {state.data.truncated ? " Only the newest work orders were counted." : ""}
          </p>
          <ul className="mt-3 grid gap-3 lg:grid-cols-2">
            {state.data.patterns.map((p) => (
              <PatternCard key={`${p.equipment_class}:${p.failure_family}`} pattern={p} siteNames={state.data.site_names ?? {}} />
            ))}
          </ul>
        </>
      )}
    </div>
  );
}
