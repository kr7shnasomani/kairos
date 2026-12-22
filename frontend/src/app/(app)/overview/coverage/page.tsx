"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useMemo, useState } from "react";
import { DataTable, EmptyState, PageHeader, type TableColumn, Button, BackLink } from "@/components/ui";
import { Card } from "@/components/ui-card";
import { getAssetCoverage } from "@/lib/api";
import { useFetch } from "@/lib/use-fetch";
import { routeAllowed, useRole } from "@/components/use-role";
import type { AssetCoverage } from "@/lib/types";
import { cn } from "@/lib/utils";

import { Icon } from "@/components/icon";
import { TableSkeleton } from "@/components/skeleton";

// DataTable constrains its row to Record<string, unknown>; a plain interface has no
// index signature. Same shape, same fields -- see audit/page.tsx for the precedent.
type CoverageRow = AssetCoverage & Record<string, unknown>;

// The four dimensions the platform can honestly report per asset, counted on the same edges the
// asset page reads. "Verified" is deliberately included even though it reads zero across the estate
// today: that is the quarantine gate doing its job (nothing is auto-promoted), and hiding the column
// would hide the finding.
const DIMENSIONS = [
  { key: "documents", label: "Documents", hint: "Distinct documents linked to the asset" },
  { key: "authoritative_facts", label: "Authoritative", hint: "Facts and document links from a level 1 to 3 source (regulatory, engineering, OEM)" },
  { key: "facts", label: "Facts", hint: "Claims the asset holds; a linked document counts under Documents" },
  { key: "verified_facts", label: "Verified", hint: "Facts and links a person promoted through the quarantine gate" },
] as const;

const PILL = "inline-block min-w-[2.5rem] rounded-lg px-2 py-1 text-center tabular font-medium";

// Relative to the strongest asset in the column: "how thin is this compared with the best-covered
// equipment we have" is the question a reliability engineer actually asks, and an absolute scale would
// paint a small corpus uniformly empty and say nothing.
const SHADES = [
  { test: (r: number) => r >= 0.75, cls: "bg-[color-mix(in_srgb,var(--verified)_28%,var(--surface))] text-ink", key: "75% of the best or more" },
  { test: (r: number) => r >= 0.4, cls: "bg-[color-mix(in_srgb,var(--verified)_16%,var(--surface))] text-ink", key: "40 to 75%" },
  { test: (r: number) => r > 0, cls: "bg-[color-mix(in_srgb,var(--caution)_14%,var(--surface))] text-ink", key: "Under 40%" },
];
const NONE = "bg-surface-2 text-muted";

function shade(value: number, max: number): string {
  if (value === 0) return NONE;
  const ratio = max > 0 ? value / max : 0;
  return SHADES.find((s) => s.test(ratio))?.cls ?? NONE;
}

const isBlindSpot = (r: AssetCoverage) => r.documents === 0 || r.authoritative_facts === 0;

// A plant with many blind spots listed every one; the table below has them all, paged.
const BLIND_SPOTS_SHOWN = 5;

export default function CoveragePage() {
  const router = useRouter();
  const state = useFetch(() => getAssetCoverage(), []);
  const role = useRole();
  const [query, setQuery] = useState("");
  const [allSpots, setAllSpots] = useState(false);
  const all = useMemo(() => (state.status === "live" ? (state.data.items as CoverageRow[]) : []), [state]);
  const q = query.trim().toLowerCase();
  const rows = useMemo(
    () => (q ? all.filter((r) => r.asset_id.toLowerCase().includes(q) || r.name.toLowerCase().includes(q)) : all),
    [all, q],
  );

  // Shading compares against the whole estate, not the filtered rows, so a search never changes a cell's tint.
  const maxima = useMemo(() => {
    const m: Record<string, number> = {};
    for (const d of DIMENSIONS) m[d.key] = Math.max(0, ...all.map((r) => Number(r[d.key] ?? 0)));
    return m;
  }, [all]);

  // DataTable brings sorting and the compact row rhythm the rest of the app uses; the heat shading
  // lives in `render`, and every numeric column sorts on its raw value.
  const columns: TableColumn<CoverageRow>[] = useMemo(
    () => [
      {
        key: "asset_id",
        label: "Asset",
        sortValue: (r) => r.asset_id,
        render: (r) => (
          <>
            <Link href={`/assets/${encodeURIComponent(r.asset_id)}`} className="font-medium text-link">
              {r.asset_id}
            </Link>
            <div className="text-label text-muted">{r.name}</div>
          </>
        ),
      },
      ...DIMENSIONS.map((d) => ({
        key: d.key,
        label: d.label,
        align: "right" as const,
        sortValue: (r: CoverageRow) => Number(r[d.key] ?? 0),
        render: (r: CoverageRow) => {
          const v = Number(r[d.key] ?? 0);
          return <span title={d.hint} className={cn(PILL, shade(v, maxima[d.key]))}>{v}</span>;
        },
      })),
      {
        key: "pending_quarantine",
        label: "Quarantined",
        align: "right" as const,
        sortValue: (r) => r.pending_quarantine,
        render: (r) => (
          <span
            title="Items from this asset waiting for review in quarantine"
            className={cn(PILL, r.pending_quarantine > 0 ? "bg-[color-mix(in_srgb,var(--caution)_16%,var(--surface))] text-caution-ink" : "text-muted")}
          >
            {r.pending_quarantine}
          </span>
        ),
      },
    ],
    [maxima],
  );

  const blindSpots = useMemo(() => all.filter(isBlindSpot), [all]);
  const excluded = state.status === "live" ? state.data.excluded_test_assets : 0;

  return (
    <div data-testid="coverage-workspace" className="mx-auto max-w-[1400px]">
      {/* Overview is a staff page; the field worker and the auditor reach Coverage from the sidebar. */}
      {role && routeAllowed("/overview", role) && (
        <BackLink href="/overview">Overview</BackLink>
      )}

      <PageHeader
        className="mt-4"
        title="Knowledge Coverage"
        info="What the plant knows about each asset, and where it is blind: linked documents, authoritative sources, facts and verified knowledge per asset. Shading is relative to the best-covered asset, so it shows where knowledge is thin, not whether it is enough."
      />

      {state.status === "loading" && (
        <div className="mt-6" role="status" aria-label="Loading coverage"><TableSkeleton rows={8} cols={6} /></div>
      )}

      {state.status === "error" && (
        <div className="mt-6 flex flex-wrap items-center gap-3 rounded-xl border border-[color-mix(in_srgb,var(--danger)_30%,var(--line))] bg-[color-mix(in_srgb,var(--danger)_5%,var(--surface))] p-4 text-body text-ink">
          <span>Couldn&apos;t load coverage.</span>
          <Button onClick={state.retry}>Retry</Button>
        </div>
      )}

      {state.status === "live" && all.length === 0 && (
        <div className="mt-6 rounded-xl border border-line bg-surface">
          <EmptyState message="No registered assets yet." />
        </div>
      )}

      {state.status === "live" && all.length > 0 && (
        <>
          {blindSpots.length > 0 && (
            <div
              data-testid="coverage-blind-spots"
              className="mt-6 rounded-xl border border-[color-mix(in_srgb,var(--caution)_30%,var(--line))] bg-[color-mix(in_srgb,var(--caution)_6%,var(--surface))] p-4"
            >
              <p className="text-body font-semibold text-ink">
                {blindSpots.length} asset{blindSpots.length === 1 ? "" : "s"} with a coverage blind spot
              </p>
              <p className="mt-1 text-caption leading-relaxed text-muted">
                No linked document, or nothing from a level 1 to 3 source. These are the assets where a
                question is most likely to go unanswered, or to be answered from a site procedure rather
                than an engineering source.
              </p>
              <div className="mt-3 flex flex-wrap gap-1.5">
                {(allSpots ? blindSpots : blindSpots.slice(0, BLIND_SPOTS_SHOWN)).map((b) => (
                  <Link
                    key={b.asset_id}
                    href={`/assets/${encodeURIComponent(b.asset_id)}`}
                    className="lp-cell inline-flex min-h-8 items-center rounded-md border border-line bg-surface px-2.5 text-label font-medium text-link"
                  >
                    {b.asset_id}
                  </Link>
                ))}
              </div>
              {blindSpots.length > BLIND_SPOTS_SHOWN && (
                <button
                  type="button"
                  aria-expanded={allSpots}
                  onClick={() => setAllSpots((o) => !o)}
                  className="mt-2 min-h-11 text-label font-semibold text-link hover:underline sm:min-h-0"
                >
                  {allSpots ? "Show fewer" : `Show all ${blindSpots.length}`}
                </button>
              )}
            </div>
          )}

          <div className="mt-6">
            <DataTable<CoverageRow>
              columns={columns}
              rows={rows}
              keyFn={(r) => r.asset_id}
              pageSize={25}
              minWidth={860}
              onRowClick={(r) => router.push(`/assets/${encodeURIComponent(r.asset_id)}`)}
              toolbar={
                <label className="flex h-9 w-full min-w-0 items-center gap-2 rounded-lg border border-line bg-surface px-3 focus-within:border-accent sm:max-w-[320px]">
                  <Icon name="magnifying-glass" size={16} className="shrink-0 text-muted" />
                  <input
                    type="text"
                    aria-label="Find an asset"
                    placeholder="Find an asset by ID or name"
                    value={query}
                    onChange={(e) => setQuery(e.target.value)}
                    className="min-w-0 flex-1 bg-transparent text-body outline-none placeholder:text-muted"
                  />
                  {query && (
                    <button type="button" aria-label="Clear search" onClick={() => setQuery("")} className="-mr-1 grid size-7 shrink-0 place-items-center rounded text-muted hover:bg-surface-2 hover:text-ink">
                      <Icon name="x" size={14} />
                    </button>
                  )}
                </label>
              }
              emptyState={<EmptyState message={`No asset matches "${query.trim()}".`} />}
            />
          </div>

          <Card className="mt-4 px-4 py-3.5 sm:px-5">
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 text-label text-muted" aria-label="Shading key">
            {[{ cls: NONE, key: "None" }, ...[...SHADES].reverse()].map((s) => (
              <span key={s.key} className="flex items-center gap-1.5">
                <span className={cn("inline-block size-3 rounded-sm border border-line", s.cls)} />
                {s.key}
              </span>
            ))}
          </div>
          <p className="mt-2 text-caption leading-relaxed text-muted">
            Each fact and document link is counted once however often its document was ingested, and only
            while it is current. Documents from test runs are left out
            {excluded > 0 ? `, and so are ${excluded} test ${excluded === 1 ? "asset" : "assets"}` : ""}. Verified
            counts only what a person promoted through the quarantine gate, which is human-only.
          </p>
          </Card>
        </>
      )}
    </div>
  );
}
