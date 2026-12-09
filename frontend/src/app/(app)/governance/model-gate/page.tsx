"use client";

// Model-gate dashboard — precision/recall gate on the validation corpus; a failed run is reported,
// and halts the regressed classes only when MODEL_GATE_ENFORCE is on. KPI strip (latest run) → pass-mix donut +
// quality trend → paginated run history table. One useFetch drives every zone.
import Link from "next/link";
import { useEffect, useMemo, useRef, useState } from "react";
import type { TooltipContentProps } from "recharts";
import { CartesianGrid, Cell, Legend, Line, LineChart, Pie, PieChart, Tooltip, XAxis, YAxis } from "recharts";
import { AXIS, ChartContainer, GRID, downsample } from "@/components/charts";
import { ChartTooltip } from "@/components/charts/chart-tooltip";
import { Button, DataTable, EmptyState, MetricCard, PageHeader, StatusBadge, type TableColumn } from "@/components/ui";
import { getModelGateHistory, runModelGate } from "@/lib/api";
import { fmtNum, fmtPct, fmtRelTime } from "@/lib/format";
import { useReducedMotion } from "@/lib/motion";
import type { ModelGateResult } from "@/lib/types";
import { useFetch } from "@/lib/use-fetch";
import { plainError } from "@/lib/utils";
import { useRole, ADMIN_VIEW_ROLES } from "@/components/use-role";
import { DemoGate } from "@/components/demo-gate";

import { Icon } from "@/components/icon";
// There is no fixed F1 bar. The backend fails a run when any entity type or asset class scores below
// the last valid run (workers/model_validation.py). A hard-coded 80% here once labelled a passed
// 72% run as below threshold and coloured it red.
const GATE_RULE = "fails if any entity type regresses";

// No fixture fallback: this page once showed invented runs when the fetch failed, the most damaging
// place in the app to fabricate. `getModelGateHistory` throws and useFetch renders error+retry.

/** A SUSPECT run fell back off the model under test, so its F1 is a ceiling, not a score: it never counts as a pass. */
const suspect = (r: ModelGateResult) => r.validity === "SUSPECT";

/** ModelGateResult re-mapped so it satisfies DataTable's Record constraint. */
type GateRow = Pick<ModelGateResult, keyof ModelGateResult>;

/** Ratio → 0–100 chart value; bad input → null (recharts draws a gap, never NaN). */
const pct100 = (v: number | null | undefined) => (typeof v === "number" && Number.isFinite(v) ? v * 100 : null);

const TREND_SERIES = [
  { key: "Precision", color: "var(--accent)" },
  { key: "Recall", color: "var(--info)" },
  { key: "F1", color: "var(--muted)" },
] as const;

/** Trend tooltip — all three series plus that run's corpus size in the label. */
function TrendTip(props: Partial<TooltipContentProps<number | string, string>>) {
  const row = props.payload?.[0]?.payload as { day?: string; corpus_size?: number } | undefined;
  const label = row?.day ? `${row.day}, corpus ${fmtNum(row.corpus_size)}` : props.label;
  return <ChartTooltip {...props} label={label} valueFormat={(v) => `${fmtNum(v, 1)}%`} />;
}

const COLUMNS: TableColumn<GateRow>[] = [
  { key: "run_at", label: "Run", sortValue: (r) => Date.parse(r.run_at) || 0, render: (r) => <span className="tabular text-muted">{fmtRelTime(r.run_at)}</span> },
  { key: "precision", label: "Precision", className: "text-right", sortValue: (r) => r.precision ?? -1, render: (r) => <span className="tabular">{fmtPct(r.precision)}</span> },
  { key: "recall", label: "Recall", className: "text-right", sortValue: (r) => r.recall ?? -1, render: (r) => <span className="tabular">{fmtPct(r.recall)}</span> },
  { key: "f1", label: "F1", className: "text-right", sortValue: (r) => r.f1 ?? -1, render: (r) => (
    <span className="tabular font-semibold" style={{ color: r.passed ? "var(--verified)" : "var(--danger)" }}>{fmtPct(r.f1)}</span>
  ) },
  { key: "corpus_size", label: "Corpus", className: "text-right", sortValue: (r) => r.corpus_size ?? -1, render: (r) => <span className="tabular text-muted">{fmtNum(r.corpus_size)}</span> },
  { key: "passed", label: "Gate", render: (r) => suspect(r)
    ? <span title="Some extractions fell back off the model under test, so this score is a ceiling."><StatusBadge tone="caution">Suspect</StatusBadge></span>
    : <StatusBadge tone={r.passed ? "verified" : "danger"}>{r.passed ? "Passed" : "Failed"}</StatusBadge> },
];

export default function ModelGatePage() {
  // reloadKey lets a completed run refresh every zone (KPIs, charts, table) via useFetch's deps.
  const [reloadKey, setReloadKey] = useState(0);
  const state = useFetch(getModelGateHistory, [reloadKey]);
  const loading = state.status === "loading";
  const gate = state.status === "live" ? state.data : null;
  const history = gate?.history ?? null;
  const reduced = useReducedMotion();
  const role = useRole();
  const isAdmin = role !== null && ADMIN_VIEW_ROLES.includes(role);
  // The demo role views admin pages but cannot run the gate (`DemoGate` disables the header button).
  const canRun = isAdmin && role !== "demo";
  const [running, setRunning] = useState(false);
  const [queued, setQueued] = useState(false);
  const [runError, setRunError] = useState<string | null>(null);
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);

  // Stop polling on unmount.
  useEffect(() => () => { if (pollRef.current) clearInterval(pollRef.current); }, []);

  // Newest-first — the table's default order (run_at desc); [0] is the latest run.
  const rows = useMemo(
    () => (history ? [...history].sort((a, b) => (Date.parse(b.run_at) || 0) - (Date.parse(a.run_at) || 0)) : []),
    [history],
  );
  const latest = rows[0] ?? null;
  const measured = rows.filter((r) => !suspect(r));
  const passedCount = measured.filter((r) => r.passed).length;
  const suspectCount = rows.length - measured.length;
  const passRate = measured.length > 0 ? passedCount / measured.length : null;
  const scope = gate && gate.total > rows.length ? `Latest ${rows.length} of ${gate.total} runs` : "All recorded runs";

  // Oldest-first for the trend axis; capped at 500 points.
  const trend = useMemo(
    () => downsample([...rows].reverse().map((r) => ({
      day: new Date(r.run_at).toLocaleDateString("en-US", { month: "short", day: "numeric" }),
      Precision: pct100(r.precision), Recall: pct100(r.recall), F1: pct100(r.f1), corpus_size: r.corpus_size,
    }))),
    [rows],
  );

  async function handleRun() {
    setRunning(true);
    setRunError(null);
    // The gate evaluates the NER model over the whole validation corpus (a NIM call per
    // item) — it runs ~2-3 min on the Celery queue. The POST only *enqueues* it, so poll
    // the history until a newer run appears, then refresh every zone.
    const baselineTop = latest?.run_at ?? "";
    try {
      await runModelGate();
      setQueued(true);
      if (pollRef.current) clearInterval(pollRef.current);
      let attempts = 0;
      pollRef.current = setInterval(async () => {
        attempts += 1;
        try {
          const res = await getModelGateHistory();
          const newTop = res.data?.history[0]?.run_at ?? "";
          if (newTop && newTop > baselineTop) {
            if (pollRef.current) clearInterval(pollRef.current);
            setQueued(false);
            setReloadKey((k) => k + 1); // refresh KPIs, charts, table
            return;
          }
        } catch { /* transient — keep polling */ }
        if (attempts >= 15) { // ~5 min ceiling
          if (pollRef.current) clearInterval(pollRef.current);
          setQueued(false);
        }
      }, 20_000);
    } catch (e) {
      // Distinguish a permission failure (admin-only endpoint) and other server
      // errors from an actual offline backend — postJson encodes the status as
      // "… → HTTP <code>"; a network/timeout failure has no HTTP code.
      const msg = e instanceof Error ? e.message : "";
      const code = msg.match(/HTTP (\d+)/)?.[1];
      if (code === "403") {
        setRunError("Only an admin can run the gate.");
      } else if (code) {
        setRunError(`Couldn't start the run. The server returned ${code}. Try again.`);
      } else {
        setRunError("Couldn't reach the server. Check your connection and try again.");
      }
    } finally {
      setRunning(false);
    }
  }

  return (
    <div data-testid="model-gate-workspace" className="mx-auto max-w-[1400px]">
      <Link href="/governance" className="inline-flex items-center gap-1.5 text-body text-muted hover:text-ink">
        <Icon name="caret-left" size={15} />
        Governance
      </Link>

      <PageHeader
        className="mt-4"
        title="Model Gate"
        lede="Scores the extraction model's precision and recall on the validation corpus. An admin starts each run before a new model is promoted."
        actions={
          // Running the gate is admin-only on the backend (403 otherwise), so only
          // admins see the trigger. Everyone else views history read-only.
          isAdmin && state.status !== "error" ? (
            <DemoGate>
              <Button variant="primary" onClick={handleRun} disabled={running || queued} className="min-h-11">
                {running ? "Triggering…" : queued ? "Running…" : "Run gate now"}
              </Button>
            </DemoGate>
          ) : undefined
        }
      />

      {queued && (
        <p className="mt-2 text-caption text-accent">
          Gate run queued. It scores the extraction model over the validation corpus in about 2 to 3 minutes, and this page refreshes when the run lands.
        </p>
      )}
      {runError && <p className="mt-2 text-caption text-danger">{runError}</p>}

      {state.status === "error" ? (
        <section data-testid="model-gate-error" className="mt-6 rounded-xl border border-line bg-surface p-8 text-center">
          <p className="text-body font-medium text-ink">Couldn&apos;t load gate history.</p>
          <p className="mt-1 text-caption text-muted">{plainError(state.error)}</p>
          <Button className="mt-4" onClick={state.retry}>Retry</Button>
        </section>
      ) : (
        <>
          {gate && (
            <div className="mt-5 flex flex-wrap items-center gap-2 text-caption text-muted">
              <StatusBadge tone={gate.enforced ? "caution" : "neutral"}>{gate.enforced ? "Enforced" : "Report only"}</StatusBadge>
              <span>{gate.enforced ? "A failed run halts the asset classes it regressed on." : "A failed run is reported, not enforced."}</span>
            </div>
          )}
          {/* KPI strip — latest run quality + pass rate across history */}
          <div data-testid="model-gate-summary" className="mt-4 mesh stagger grid-cols-2 xl:grid-cols-4">
            <MetricCard label="Precision" value={fmtPct(latest?.precision)} sub={latest ? "Latest run" : undefined} tone={latest ? "accent" : "neutral"} loading={loading} />
            <MetricCard label="Recall" value={fmtPct(latest?.recall)} sub={latest ? "Latest run" : undefined} tone={latest ? "info" : "neutral"} loading={loading} />
            <MetricCard label="F1" value={fmtPct(latest?.f1)} sub={latest ? GATE_RULE : undefined} tone="neutral" loading={loading} />
            <MetricCard
              label="Pass rate"
              value={fmtPct(passRate)}
              sub={measured.length > 0 ? `${passedCount} of ${measured.length} runs${suspectCount ? `, ${suspectCount} suspect` : ""}` : undefined}
              tone={!latest || suspect(latest) ? "neutral" : latest.passed ? "verified" : "danger"}
              loading={loading}
            />
          </div>

          {/* Pass mix + quality trend — asymmetric 2fr/3fr split. With no run, the table's empty state says so once. */}
          {(loading || rows.length > 0) && (
          <div data-testid="model-gate-layout" className="mt-5 grid items-start gap-6 lg:grid-cols-[2fr_3fr]">
            <ChartContainer title="Pass mix" sub={scope} height={240} collapsible loading={loading}>
              <PieChart>
                <Pie data={[{ name: "Passed", value: passedCount }, { name: "Failed", value: measured.length - passedCount }, { name: "Suspect", value: suspectCount }].filter((d) => d.value > 0)} dataKey="value" nameKey="name" cy="45%" innerRadius={60} outerRadius={90} paddingAngle={2} stroke="none" isAnimationActive={!reduced}>
                  {[{ name: "Passed", fill: "var(--verified)", n: passedCount }, { name: "Failed", fill: "var(--danger)", n: measured.length - passedCount }, { name: "Suspect", fill: "var(--caution)", n: suspectCount }]
                    .filter((d) => d.n > 0)
                    .map((d) => <Cell key={d.name} fill={d.fill} />)}
                </Pie>
                <text x="50%" y="45%" dy={-4} textAnchor="middle" dominantBaseline="middle" className="tabular" style={{ fill: "var(--ink)", fontSize: 22, fontWeight: 600 }}>{rows.length}</text>
                <text x="50%" y="45%" dy={16} textAnchor="middle" dominantBaseline="middle" style={{ fill: "var(--muted)", fontSize: 11 }}>runs</text>
                <Legend iconType="circle" iconSize={8} wrapperStyle={{ fontSize: 11, color: "var(--muted)" }} />
                <Tooltip content={<ChartTooltip />} />
              </PieChart>
            </ChartContainer>
            <ChartContainer title="Quality trend" sub="Precision, recall and F1 per run" height={240} collapsible loading={loading}>
              <LineChart data={trend} margin={{ top: 4, right: 8, bottom: 0, left: 0 }}>
                <CartesianGrid {...GRID} />
                <XAxis dataKey="day" {...AXIS} minTickGap={24} />
                <YAxis {...AXIS} width={44} domain={[0, 100]} tickFormatter={(v: number) => `${v}%`} />
                <Tooltip content={<TrendTip />} />
                <Legend iconType="circle" iconSize={8} wrapperStyle={{ fontSize: 11, color: "var(--muted)" }} />
                {TREND_SERIES.map((s) => (
                  <Line key={s.key} type="monotone" dataKey={s.key} stroke={s.color} strokeWidth={2} dot={trend.length < 3} isAnimationActive={!reduced} />
                ))}
              </LineChart>
            </ChartContainer>
          </div>
          )}

          {/* Full run history */}
          <section data-testid="model-gate-history" className="mt-5">
            <h2 className="mb-3 text-label font-bold uppercase tracking-[0.1em] text-muted">Run history</h2>
            <DataTable<GateRow> columns={COLUMNS} rows={rows} keyFn={(r) => r.run_id} pageSize={25} loading={loading} emptyState={
              canRun
                ? <EmptyState message="No gate run is recorded yet. Run the gate to score the extraction model on the validation corpus." action={{ label: "Run gate now", onClick: handleRun }} />
                : <EmptyState message="No gate run is recorded yet. An admin runs the gate before a new extraction model is promoted." />
            } />
          </section>
        </>
      )}
    </div>
  );
}
