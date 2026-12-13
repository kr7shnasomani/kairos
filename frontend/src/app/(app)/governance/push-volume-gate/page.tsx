"use client";

// Push-volume gate — EEMUA 191 ceiling on briefs per operator per hour, measured over a window.
// Reporting only: it informs the phase decision, it never blocks delivery.
import Link from "next/link";
import { Suspense } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Button, DataTable, EmptyState, KpiCard, PageHeader, StatusBadge, type TableColumn } from "@/components/ui";
import { Icon } from "@/components/icon";
import { Skeleton } from "@/components/skeleton";
import { getPushVolumeGate, type PushVolumeGate } from "@/lib/api";
import { useFetch } from "@/lib/use-fetch";
import { plainError } from "@/lib/utils";

type Breach = PushVolumeGate["breaches"][number] & Record<string, unknown>;
type Operator = PushVolumeGate["operators"][number] & Record<string, unknown>;

// The API names people and site queues; a short id is the fallback for an account it could not name.
const operatorName = ({ recipient_user_id: id, recipient_name: name }: { recipient_user_id: string; recipient_name?: string | null }) =>
  name ?? (id === "unknown" ? "Unassigned" : id.startsWith("site-") ? `${id.slice(5)} site queue` : `Operator ${id.slice(0, 8)}`);
const hourLabel = (hour: string) => `${hour.replace("T", " ")}:00`;

const WINDOWS = [7, 30, 90] as const;
const DEFAULT_DAYS = 30;

const COLUMNS: TableColumn<Breach>[] = [
  {
    key: "recipient_user_id", label: "Operator",
    render: (r) => <span className="text-caption font-medium text-ink" title={r.recipient_user_id}>{operatorName(r)}</span>,
  },
  { key: "hour", label: "Hour (UTC)", sortable: true, render: (r) => <span className="tabular whitespace-nowrap text-caption">{hourLabel(r.hour)}</span> },
  { key: "count", label: "Briefs", align: "right", sortable: true, render: (r) => <span className="tabular font-semibold text-danger">{r.count}</span> },
];

function operatorColumns(ceiling: number): TableColumn<Operator>[] {
  return [
    { key: "recipient_user_id", label: "Operator", render: (r) => <span className="text-caption font-medium text-ink" title={r.recipient_user_id}>{operatorName(r)}</span> },
    { key: "briefs", label: "Briefs", align: "right", sortable: true, render: (r) => <span className="tabular">{r.briefs}</span> },
    { key: "exempt", label: "Exempt", align: "right", sortable: true, render: (r) => <span className="tabular text-muted">{r.exempt}</span> },
    {
      key: "peak_per_hour", label: "Peak per hour", align: "right", sortable: true,
      render: (r) => <span className={`tabular font-semibold ${r.peak_per_hour > ceiling ? "text-danger" : "text-ink"}`}>{r.peak_per_hour}/h</span>,
    },
    {
      key: "busiest_hour", label: "Busiest hour (UTC)", sortable: true,
      render: (r) => <span className="tabular whitespace-nowrap text-caption">{r.busiest_hour ? hourLabel(r.busiest_hour) : "Exempt briefs only"}</span>,
    },
  ];
}

export default function PushVolumeGatePage() {
  // `useSearchParams` needs a Suspense boundary.
  return (
    <Suspense>
      <PushVolumeGateView />
    </Suspense>
  );
}

function PushVolumeGateView() {
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  // The window lives in the URL, so a reload or a shared link keeps it.
  const asked = Number(params.get("days"));
  const days = (WINDOWS as readonly number[]).includes(asked) ? asked : DEFAULT_DAYS;
  const setDays = (d: number) => router.replace(d === DEFAULT_DAYS ? pathname : `${pathname}?days=${d}`, { scroll: false });

  const state = useFetch(() => getPushVolumeGate(days), [days]);
  const gate = state.status === "live" ? state.data : null;
  const loading = state.status === "loading";

  return (
    <div data-testid="push-volume-workspace" className="mx-auto max-w-[1400px]">
      <Link href="/governance" className="inline-flex items-center gap-1.5 text-body text-muted hover:text-ink">
        <Icon name="caret-left" size={15} />
        Governance
      </Link>

      <PageHeader
        className="mt-4"
        title="Push-Volume Gate"
        lede="Governed proactive mode stays the default only while briefs per operator stay within the hourly ceiling. This report informs that decision; it never blocks delivery."
        actions={
          <label className="flex items-center gap-2 text-caption">
            <span className="font-semibold text-ink">Window</span>
            <select value={days} onChange={(e) => setDays(Number(e.target.value))} className="button-size rounded-lg border border-line bg-surface px-2.5 text-body">
              {WINDOWS.map((d) => <option key={d} value={d}>{d} days</option>)}
            </select>
          </label>
        }
      />

      {state.status === "error" ? (
        <section className="mt-6 rounded-xl border border-line bg-surface p-8 text-center">
          <p className="text-body font-medium text-ink">Couldn&apos;t load the push-volume gate.</p>
          <p className="mt-1 text-caption text-muted">{plainError(state.error)}</p>
          <Button className="mt-4" onClick={state.retry}>Retry</Button>
        </section>
      ) : (
        <>
          {/* The row is held while loading, so the cards below do not drop when the verdict arrives. */}
          <div className="mt-5 flex min-h-[22px] flex-wrap items-center gap-2 text-caption text-muted">
            {gate ? (
              <StatusBadge dot tone={gate.within_eemua_norms ? "verified" : "danger"}>
                {gate.within_eemua_norms ? "Within EEMUA 191 norms" : "Ceiling breached"}
              </StatusBadge>
            ) : (
              <Skeleton className="h-[22px] w-44" />
            )}
            <span>Advisory: the ceiling is reported, not enforced</span>
          </div>
          <div className="mt-4 mesh stagger grid-cols-2 lg:grid-cols-4">
            <KpiCard
              label="Briefs assembled"
              value={gate?.briefs_delivered}
              sub={gate ? `Last ${gate.window_days} days${gate.exempt_briefs ? `, ${gate.exempt_briefs} exempt` : ""}` : undefined}
              loading={loading}
            />
            <KpiCard label="Peak per operator" value={gate ? `${gate.peak_per_operator_per_hour}/h` : null} sub={gate ? `Ceiling ${gate.ceiling_per_operator_per_hour}/h` : undefined} tone={gate && gate.peak_per_operator_per_hour > gate.ceiling_per_operator_per_hour ? "danger" : "neutral"} loading={loading} />
            <KpiCard label="Breaching hours" value={gate?.breach_count} tone={gate?.breach_count ? "danger" : "neutral"} loading={loading} />
            <KpiCard label="Ceiling" value={gate ? `${gate.ceiling_per_operator_per_hour}/h` : null} sub="Permit and critical briefs exempt" loading={loading} />
          </div>
          {gate && gate.breach_count > 0 && (
            <div className="mt-6">
              <h2 className="mb-2 text-sm font-semibold text-ink">Operator-hours over the ceiling</h2>
              <DataTable columns={COLUMNS} rows={gate.breaches as Breach[]} keyFn={(r) => `${r.recipient_user_id}-${r.hour}`} />
              {gate.breach_count > gate.breaches.length && (
                <p className="mt-2 text-caption text-muted">Showing the first {gate.breaches.length} of {gate.breach_count} operator-hours.</p>
              )}
            </div>
          )}
          <div className="mt-6">
            <h2 className="mb-2 text-sm font-semibold text-ink">Briefs per operator</h2>
            <DataTable
              columns={operatorColumns(gate?.ceiling_per_operator_per_hour ?? 0)}
              rows={(gate?.operators ?? []) as Operator[]}
              keyFn={(r) => r.recipient_user_id}
              loading={loading}
              emptyState={<EmptyState message={`No briefs in the last ${days} days.`} action={{ label: "Open briefs", href: "/briefs" }} />}
            />
            {gate && gate.operator_count > gate.operators.length && (
              <p className="mt-2 text-caption text-muted">Showing the {gate.operators.length} busiest of {gate.operator_count} operators.</p>
            )}
          </div>
        </>
      )}
    </div>
  );
}
