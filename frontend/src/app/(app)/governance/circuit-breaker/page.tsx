"use client";

import { useMemo } from "react";
import type { CircuitBreakerEntry } from "@/lib/types";
import { getCircuitBreaker } from "@/lib/api";
import { Button, DataTable, EmptyState, KpiCard, PageHeader, StatusBadge, type TableColumn, BackLink } from "@/components/ui";
import { Card } from "@/components/ui-card";
import { BarList } from "@/components/charts/bar-list";
import { ChartSkeleton } from "@/components/skeleton";
import { useFetch } from "@/lib/use-fetch";
import { fmtNum } from "@/lib/format";
import { label } from "@/lib/labels";
import { plainError, triggerLabel } from "@/lib/utils";


// DataTable needs an index signature; Pick over the interface provides one.
type BreakerRow = Pick<CircuitBreakerEntry, keyof CircuitBreakerEntry>;

function zTone(e: BreakerRow): "danger" | "caution" | "verified" {
  return e.halted ? "danger" : (e.z_score ?? 0) >= 2 ? "caution" : "verified";
}

const COLUMNS: TableColumn<BreakerRow>[] = [
  { key: "asset_class", label: "Asset class", className: "w-[25%]", sortable: true, render: (r) => <span className="font-semibold text-ink">{label(r.asset_class)}</span> },
  { key: "halted", label: "Status", className: "w-[18%]", sortable: true, sortValue: (r) => (r.halted ? 1 : 0), render: (r) => <StatusBadge dot tone={r.halted ? "danger" : "verified"}>{r.halted ? "Halted" : "Clear"}</StatusBadge> },
  { key: "z_score", label: "z-score", className: "w-[15%]", sortable: true, sortValue: (r) => r.z_score ?? 0, render: (r) => <span className="tabular" style={{ color: `var(--${zTone(r)})` }}>{fmtNum(r.z_score, 1)}σ</span> },
  { key: "override_count_7d", label: "Corrections 7d", className: "w-[24%]", sortable: true, sortValue: (r) => r.override_count_7d ?? 0, render: (r) => <span className="tabular">{fmtNum(r.override_count_7d)}</span> },
  { key: "reason", label: "Reason", render: (r) => <span className="text-muted">{r.reason ? triggerLabel(r.reason) : "None"}</span> },
];

export default function CircuitBreakerPage() {
  const state = useFetch(getCircuitBreaker, [], "circuit-breaker");
  const loading = state.status === "loading";
  const cb = state.status === "live" ? state.data : null;
  const states = useMemo(() => cb?.states ?? [], [cb]);
  const halted = states.filter((e) => e.halted);
  const maxZ = states.length > 0 ? Math.max(...states.map((e) => e.z_score ?? 0)) : null;
  const overrides = states.reduce((n, e) => n + (e.override_count_7d ?? 0), 0);
  const bars = useMemo(
    () =>
      [...states]
        .sort((a, b) => (b.z_score ?? 0) - (a.z_score ?? 0))
        .map((e) => ({ label: label(e.asset_class), value: e.z_score ?? 0, tone: zTone(e) })),
    [states],
  );

  return (
    <div data-testid="circuit-workspace" className="mx-auto max-w-[1400px]">
      <BackLink href="/governance">Governance</BackLink>

      <PageHeader className="mt-4" title="Circuit Breaker" info="Watches how often reviewers correct what was extracted for each asset class. A class whose corrections spike is held out of the graph until the rate settles." />

      {state.status === "error" ? (
        // An error says only that: the empty-state copy ("every path is open") is a claim about data we do not have.
        <section data-testid="circuit-error" className="mt-6 rounded-xl border border-line bg-surface p-8 text-center">
          <p className="text-body font-medium text-ink">Couldn&apos;t load the circuit breaker.</p>
          <p className="mt-1 text-caption text-muted">{plainError(state.error)}</p>
          <Button className="mt-4" onClick={state.retry}>Retry</Button>
        </section>
      ) : (
      <>
      <div data-testid="circuit-summary" className="mt-5 mesh grid-cols-2 lg:grid-cols-4">
        <KpiCard label="Halted" value={cb ? halted.length : null} tone={!cb ? "neutral" : halted.length > 0 ? "danger" : "verified"} sub={cb && halted.length === 0 ? "All classes clear" : undefined} loading={loading} />
        <KpiCard label="Watched classes" value={cb ? states.length : null} loading={loading} />
        <KpiCard label="Max z-score" value={cb && maxZ !== null ? `${fmtNum(maxZ, 1)}σ` : null} tone={maxZ !== null && maxZ > 2 ? "caution" : "neutral"} loading={loading} />
        <KpiCard label="Corrections 7d" value={cb ? overrides : null} tone={overrides > 0 ? "caution" : "neutral"} loading={loading} />
      </div>

      <Card className="mt-4 p-4 shadow-sm">
        <h2 className="text-body font-semibold text-ink">z-score by asset class</h2>
        <p className="mt-0.5 text-caption text-muted">This week against the 3-week baseline. A class halts above 2.0σ.</p>
        <div className="mt-3">
          {loading
            ? <ChartSkeleton height={200} />
            : bars.length > 0
            ? <BarList data={bars} height={Math.max(140, bars.length * 36)} valueFormat={(v) => `${fmtNum(v, 1)}σ`} />
            : <EmptyState
                message="No asset class is under watch."
                action={{ label: "Open the review queue", href: "/governance/quarantine" }}
              />}
        </div>
      </Card>

      {/* The table repeats the chart's empty state, so it shows only once a class is under watch. */}
      <div data-testid="circuit-layout" className={`mt-4 grid items-start gap-4 ${states.length > 0 ? "lg:grid-cols-[minmax(0,1fr)_300px]" : ""}`}>
        {states.length > 0 && (
          <div data-testid="circuit-monitor" className="min-w-0">
            <DataTable
              columns={COLUMNS}
              rows={states as BreakerRow[]}
              keyFn={(r) => String(r.asset_class)}
            />
          </div>
        )}

        <aside data-testid="circuit-context" className="rounded-xl border border-line bg-surface p-4 text-caption text-muted shadow-sm lg:sticky lg:top-6">
          <p className="font-semibold text-ink">What triggers a halt?</p>
          <p className="mt-2 max-w-[34rem] leading-relaxed">
            A class halts when this week&apos;s reviewer corrections exceed its 3-week baseline by more than 2.0σ, or when the
            latest model gate run regressed on it. New documents of that class still enter the vault but are held out of the
            graph for review. The halt lifts by itself once the rate falls back or the model passes, and the held documents
            are then linked.
          </p>
          {cb && (
            <div className="mt-4 border-t border-line pt-3">
              <p className="text-micro font-semibold uppercase tracking-[0.1em] text-muted">Current posture</p>
              <p className="mt-1.5 font-medium text-ink">
                {halted.length === 0 ? "No class is held out of the graph." : halted.some((e) => e.asset_class === "All classes") ? "Every asset class is held out of the graph." : `${halted.length} asset ${halted.length === 1 ? "class is" : "classes are"} held out of the graph.`}
              </p>
            </div>
          )}
        </aside>
      </div>
      </>
      )}
    </div>
  );
}
