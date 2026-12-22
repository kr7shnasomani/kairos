"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { getConflictTotal, getMocList, getPendingQuarantine, getSlaReport } from "@/lib/api";
import { Button, KpiCard, PageHeader, StatusBadge, statusTone } from "@/components/ui";
import { LinkArrow } from "@/components/icon";

type SurfaceKey = "conflicts" | "quarantine" | "moc" | "sla" | "timestamp-drift" | "push-volume-gate" | "circuit-breaker" | "model-gate";

const SURFACES: Array<{ key: SurfaceKey; href: string; group: string; title: string; desc: string }> = [
  {
    key: "conflicts",
    href: "/governance/conflicts",
    group: "Adjudication",
    title: "Conflicts",
    desc: "Resolve administrative contradictions or route engineering-track decisions through Management of Change.",
  },
  {
    key: "quarantine",
    href: "/governance/quarantine",
    group: "Adjudication",
    title: "Quarantine",
    desc: "Review unverified field inputs before they can enter the canonical knowledge graph.",
  },
  {
    key: "moc",
    href: "/governance/moc",
    group: "Adjudication",
    title: "Management of Change",
    desc: "Review engineering-track changes, blast radius, and the human sign-off that closes old facts.",
  },
  {
    key: "sla",
    href: "/governance/sla",
    group: "Oversight",
    title: "SLA Report",
    desc: "Track overdue governance decisions, countdowns, and escalation state across active queues.",
  },
  {
    key: "timestamp-drift",
    href: "/governance/timestamp-drift",
    group: "Oversight",
    title: "Timestamp Drift",
    desc: "Check clock disagreement between source systems that recorded the same physical event.",
  },
  {
    key: "push-volume-gate",
    href: "/governance/push-volume-gate",
    group: "Oversight",
    title: "Push-Volume Gate",
    desc: "Confirm briefs per operator stay within the EEMUA 191 hourly ceiling before proactive mode is the default.",
  },
  {
    key: "circuit-breaker",
    href: "/governance/circuit-breaker",
    group: "Safeguards",
    title: "Circuit Breaker",
    desc: "See which asset classes are held out of the graph because reviewers' corrections spiked.",
  },
  {
    key: "model-gate",
    href: "/governance/model-gate",
    group: "Safeguards",
    title: "Model Gate",
    desc: "Score the extraction model on the validation corpus. A failed run is reported, not enforced.",
  },
];

interface Overview {
  openConflicts: number;
  pendingMoc: number;
  pendingQuarantine: number;
  overdue: number;
}

/** A MoC still waiting on someone: drafted, or sent for sign-off. */
const MOC_PENDING = new Set(["draft", "pending_approval"]);

export default function GovernancePage() {
  const [overview, setOverview] = useState<Overview | null>(null);
  const [failed, setFailed] = useState(false);
  const [reload, setReload] = useState(0);

  useEffect(() => {
    let alive = true;
    // Each tile counts what its own page lists: open conflicts (the Open tab), MoCs awaiting a
    // decision (the MoC page), and every overdue item (the SLA report, which applies the lists'
    // filters). Every count is a server total, never a page length.
    Promise.all([
      getConflictTotal("status=open"),
      getSlaReport(),
      getMocList(),
      getPendingQuarantine(),
    ]).then(([openConflicts, sla, moc, quarantine]) => {
      if (!alive) return;
      setFailed(false);
      setOverview({
        openConflicts,
        pendingMoc: moc.data.items.filter((m) => MOC_PENDING.has(m.status)).length,
        pendingQuarantine: quarantine.data.total ?? quarantine.data.items.length,
        overdue: (sla.data?.overdue_conflicts_total ?? 0) + (sla.data?.overdue_quarantine_total ?? 0),
      });
    }).catch(() => { if (alive) setFailed(true); });
    return () => { alive = false; };
  }, [reload]);

  const loading = overview === null && !failed;
  // A status badge only when there is a live count to show; a failed load shows none rather than a dash.
  const statusFor = (key: SurfaceKey): { label: string; tone: ReturnType<typeof statusTone>; dot?: boolean } | null => {
    if (key === "timestamp-drift" || key === "push-volume-gate") return { label: "Report", tone: statusTone("monitor") };
    if (key === "circuit-breaker") return { label: "Monitor", tone: statusTone("monitor") };
    if (key === "model-gate") return { label: "Validation", tone: statusTone("validation") };
    if (!overview) return null;
    // A zero count stays neutral: nothing pending is not a state worth colouring.
    if (key === "conflicts") return { label: `${overview.openConflicts} open`, tone: overview.openConflicts ? statusTone("open") : "neutral" };
    if (key === "quarantine") return { label: `${overview.pendingQuarantine} pending`, tone: overview.pendingQuarantine ? statusTone("pending") : "neutral" };
    if (key === "moc") return { label: `${overview.pendingMoc} pending`, tone: overview.pendingMoc ? statusTone("pending") : "neutral" };
    // Overdue is live state, so it is the one badge here with a dot.
    return { label: `${overview.overdue} overdue`, tone: overview.overdue ? statusTone("overdue") : "neutral", dot: overview.overdue > 0 };
  };
  const ctaFor = (key: SurfaceKey, status: ReturnType<typeof statusFor>) => {
    const n = status && overview ? `${status.label} ` : "";
    if (key === "conflicts") return `Review ${n}conflicts`;
    if (key === "quarantine") return `Review ${n}inputs`;
    if (key === "moc") return `Review ${n}changes`;
    if (key === "sla") return `Inspect ${n}decisions`;
    if (key === "timestamp-drift") return "Inspect clock drift";
    if (key === "push-volume-gate") return "Check push volume";
    return key === "circuit-breaker" ? "Inspect the breaker" : "Review model validation";
  };

  return (
    <div data-testid="governance-workspace" className="mx-auto max-w-[1400px]">
      <PageHeader
        title="Governance"
        info="The control room for what the system is allowed to believe. Contradicting sources, unverified field inputs and changes to engineering values wait here for a person's decision, and nothing becomes canonical without one."
      />

      {failed ? (
        <div role="alert" data-testid="governance-summary" className="mt-6 flex flex-wrap items-center justify-between gap-3 border border-line bg-surface px-4 py-3 text-caption">
          <span className="text-muted">Live counts are unavailable.</span>
          <Button onClick={() => { setFailed(false); setReload((r) => r + 1); }}>Retry</Button>
        </div>
      ) : (
        <div data-testid="governance-summary" className="mesh stagger mt-6 grid-cols-2 lg:grid-cols-4">
          <KpiCard href="/governance/conflicts" label="Open conflicts" value={overview?.openConflicts ?? 0} sub="Awaiting decision" tone={overview?.openConflicts ? "danger" : "neutral"} loading={loading} />
          <KpiCard href="/governance/moc" label="Pending MoC" value={overview?.pendingMoc ?? 0} sub="Awaiting sign-off" tone={overview?.pendingMoc ? "caution" : "neutral"} loading={loading} />
          <KpiCard href="/governance/quarantine" label="Pending quarantine" value={overview?.pendingQuarantine ?? 0} sub="Unverified inputs" tone={overview?.pendingQuarantine ? "caution" : "neutral"} loading={loading} />
          <KpiCard href="/governance/sla" label="Overdue" value={overview?.overdue ?? 0} sub="Across active queues" tone={overview?.overdue ? "danger" : "neutral"} loading={loading} />
        </div>
      )}

      <div className="mt-6 flex items-end justify-between gap-3 border border-b-0 border-line bg-surface px-5 py-4">
        <div>
          <h2 className="text-sm font-semibold text-ink">Governance controls</h2>
          <p className="mt-0.5 text-caption text-muted">Open a queue to review evidence, make a decision, or inspect a safeguard.</p>
        </div>
        <span className="tabular shrink-0 text-caption text-muted">{SURFACES.length} controls</span>
      </div>

      <div data-testid="governance-surfaces" className="mesh stagger md:grid-cols-2 xl:grid-cols-3">
        {SURFACES.map((surface) => {
          const status = statusFor(surface.key);
          const cta = ctaFor(surface.key, status);
          return (
            <Link
              key={surface.key}
              href={surface.href}
              data-testid={`governance-surface-${surface.key}`}
              className="lp-cell flex min-h-44 flex-col bg-surface p-5"
            >
              <div className="flex items-center justify-between gap-3">
                <span className="text-label font-semibold uppercase tracking-[0.1em] text-muted">{surface.group}</span>
                {status && <StatusBadge dot={status.dot} tone={status.tone}>{status.label}</StatusBadge>}
              </div>
              <h3 className="mt-4 font-display text-title font-medium text-ink">{surface.title}</h3>
              <p className="mt-1.5 text-body leading-relaxed text-muted">{surface.desc}</p>
              <span className="mt-auto pt-4 text-caption font-semibold text-accent">{cta}<LinkArrow /></span>
            </Link>
          );
        })}
      </div>
    </div>
  );
}
