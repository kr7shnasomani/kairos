"use client";

import { Suspense, useMemo } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import type { AssetSummary, OperationalEvent, VaultDocument } from "@/lib/types";
import { getAllDocuments, getAllEvents, getAssets } from "@/lib/api";
import { useFetch } from "@/lib/use-fetch";
import { cn, plainError, triggerLabel } from "@/lib/utils";
import { Button, EmptyState, PageHeader } from "@/components/ui";
import { RouteSkeleton } from "@/components/route-skeleton";
import { ClassSection, FAILURE_TYPES, classSlug, type ClassGroup } from "./_components/class-section";

const UNCLASSIFIED = "Unclassified";
// Process units (and the showcase's general-notes placeholder) are plant areas, not equipment a
// procurement officer buys, so they are left out of this view.
const NOT_EQUIPMENT = new Set(["process_unit"]);

interface Portfolio {
  assets: AssetSummary[];
  documents: VaultDocument[];
  events: OperationalEvent[];
  documentTotal: number;
}

/** Everything, not the newest 100: every per-class figure is built from these lists. Only the
 *  signal event types are read, each page by page. */
async function loadPortfolio() {
  const [assets, documents, ...events] = await Promise.all([
    getAssets(),
    getAllDocuments(),
    ...[...FAILURE_TYPES].map((type) => getAllEvents(type)),
  ]);
  const data: Portfolio = {
    assets: assets.data.items.filter((a) => !NOT_EQUIPMENT.has(a.equipment_class)),
    documents: documents.data.items,
    events: events.flatMap((e) => e.data.items),
    documentTotal: documents.data.total ?? documents.data.items.length,
  };
  return { data, source: "live" as const };
}

export default function ProjectsPage() {
  // `useSearchParams` needs a Suspense boundary.
  return (
    <Suspense fallback={<RouteSkeleton />}>
      <Portfolio />
    </Suspense>
  );
}

function Portfolio() {
  const state = useFetch(loadPortfolio, []);
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const active = params.get("class") ?? "all";

  const groups = useMemo<ClassGroup[]>(() => {
    if (state.status !== "live") return [];
    const { assets, documents, events } = state.data;
    const classOf = new Map(assets.map((a) => [a.asset_id, a.equipment_class]));
    const by = new Map<string, ClassGroup>();
    const ensure = (cls: string) =>
      by.get(cls) ?? by.set(cls, { equipment_class: cls, assets: [], documents: [], events: [] }).get(cls)!;
    for (const a of assets) ensure(a.equipment_class).assets.push(a);
    for (const d of documents) {
      const cls = d.asset_links?.map((id) => classOf.get(id)).find(Boolean) ?? UNCLASSIFIED;
      ensure(cls).documents.push(d);
    }
    // An event with no equipment asset belongs to no class; it used to create an empty "Unclassified".
    for (const ev of events) {
      const cls = ev.asset_id ? classOf.get(ev.asset_id) : undefined;
      if (cls) ensure(cls).events.push(ev);
    }
    return Array.from(by.values()).sort((a, b) => b.documents.length - a.documents.length);
  }, [state]);

  const header = (
    <PageHeader
      title="Engineering Portfolio"
      lede="Documents and maintenance history for each equipment class, in one place. Use it to judge a replacement or a vendor against the record the plant already holds."
    />
  );

  if (state.status === "loading") return <RouteSkeleton />;
  if (state.status === "error") {
    return (
      <div data-testid="projects-workspace" className="mx-auto max-w-[1400px]">
        {header}
        <div className="mt-6 flex flex-col items-center gap-3 rounded-xl border border-line bg-surface px-5 py-10 text-center shadow-sm">
          <p role="alert" className="text-body text-muted">The portfolio could not be loaded. {plainError(state.error)}</p>
          <Button onClick={state.retry}>Retry</Button>
        </div>
      </div>
    );
  }

  const { assets, events, documentTotal } = state.data;
  const classCount = groups.filter((g) => g.equipment_class !== UNCLASSIFIED).length;
  const visible = active === "all" ? groups : groups.filter((g) => g.equipment_class === active);
  const revisionCount = state.data.documents.filter((d) => d.version_chain).length;

  function choose(cls: string) {
    const next = new URLSearchParams(params);
    if (cls === "all") next.delete("class");
    else next.set("class", cls);
    router.replace(next.toString() ? `${pathname}?${next}` : pathname, { scroll: false });
    // Land on the chosen section's heading, not wherever the page was scrolled to.
    requestAnimationFrame(() => document.getElementById("projects-results")?.scrollIntoView({ block: "start" }));
  }

  return (
    <div data-testid="projects-workspace" className="mx-auto max-w-[1400px]">
      {header}

      <div data-testid="projects-portfolio-pulse" className="mt-6 grid overflow-hidden rounded-xl border border-line bg-surface shadow-sm sm:grid-cols-2 lg:grid-cols-[minmax(0,1.25fr)_repeat(3,minmax(130px,0.55fr))]">
        <div className="px-5 py-5 sm:col-span-2 lg:col-span-1">
          <p className="text-label font-semibold uppercase tracking-[0.1em] text-muted">Portfolio coverage</p>
          <p className="mt-1 text-title font-semibold text-ink">
            <span className="tabular">{classCount}</span> equipment {classCount === 1 ? "class" : "classes"}
          </p>
          {revisionCount > 0 && (
            <p className="mt-1 text-label text-muted"><span className="tabular">{revisionCount}</span> retained {revisionCount === 1 ? "revision" : "revisions"}</p>
          )}
        </div>
        <PortfolioMetric value={assets.length} label="equipment assets" className="sm:border-r lg:border-l" />
        <PortfolioMetric value={documentTotal} label="documents" />
        <PortfolioMetric value={events.length} label="maintenance signals" tone={events.length > 0 ? "caution" : undefined} className="sm:col-span-2 lg:col-span-1 lg:border-l" />
      </div>

      {groups.length === 0 ? (
        <div className="mt-6">
          <EmptyState message="No registry data yet. Ingest documents and register assets to fill the portfolio." action={{ label: "Ingest a document", href: "/documents/ingest" }} />
        </div>
      ) : (
        <div data-testid="projects-portfolio" className="mt-6 grid grid-cols-[minmax(0,1fr)] gap-4 lg:grid-cols-[220px_minmax(0,1fr)] lg:items-start">
          <nav data-testid="projects-class-navigation" aria-label="Equipment classes" className="min-w-0 rounded-xl border border-line bg-surface p-2 shadow-sm lg:sticky lg:top-6 lg:max-h-[calc(100dvh-3rem)] lg:overflow-y-auto">
            <p className="px-2 pb-2 pt-1 text-label font-semibold uppercase tracking-[0.1em] text-muted">Equipment classes</p>
            <div className="flex gap-1 overflow-x-auto pb-1 lg:flex-col lg:overflow-visible lg:pb-0">
              <ClassButton label="All classes" count={assets.length} active={active === "all"} onClick={() => choose("all")} />
              {groups.map((group) => (
                <ClassButton
                  key={group.equipment_class}
                  label={group.equipment_class === UNCLASSIFIED ? "Not linked to equipment" : triggerLabel(group.equipment_class)}
                  count={group.equipment_class === UNCLASSIFIED ? group.documents.length : group.assets.length}
                  unit={group.equipment_class === UNCLASSIFIED ? "document" : "asset"}
                  active={active === group.equipment_class}
                  onClick={() => choose(group.equipment_class)}
                />
              ))}
            </div>
          </nav>

          <div id="projects-results" className="min-w-0 scroll-mt-6 space-y-4">
            {visible.length === 0 && (
              <EmptyState message={`No equipment class matches ${active}.`} action={{ label: "All classes", href: pathname }} />
            )}
            {visible.map((g) => (
              <ClassSection
                key={g.equipment_class}
                group={g}
                title={g.equipment_class === UNCLASSIFIED ? "Not linked to equipment" : triggerLabel(g.equipment_class)}
                id={classSlug(g.equipment_class)}
              />
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

function PortfolioMetric({ value, label, tone, className = "" }: { value: number; label: string; tone?: "caution"; className?: string }) {
  return (
    <div className={`border-t border-line px-5 py-4 lg:border-t-0 ${className}`}>
      <p className={`tabular text-title font-semibold ${tone === "caution" ? "text-caution" : "text-ink"}`}>{value}</p>
      <p className="mt-1 text-label font-medium uppercase tracking-[0.08em] text-muted">{label}</p>
    </div>
  );
}

function ClassButton({ label, count, unit = "asset", active, onClick }: { label: string; count: number; unit?: string; active: boolean; onClick: () => void }) {
  return (
    <button
      type="button"
      aria-pressed={active}
      onClick={onClick}
      className={cn(
        "flex min-h-11 shrink-0 items-center justify-between gap-3 whitespace-nowrap rounded-lg px-3 text-left text-caption font-semibold transition-colors lg:whitespace-normal",
        active ? "bg-accent-soft text-accent-on-soft" : "text-muted hover:bg-surface-2 hover:text-ink",
      )}
    >
      <span>{label}</span>
      <span className="tabular text-label">
        {count}
        <span className="sr-only"> {count === 1 ? unit : `${unit}s`}</span>
      </span>
    </button>
  );
}
