// One asset's record. Its page draws it, and so does the copy saved for reading without a signal (assets/saved).
import Link from "next/link";
import type { AssetDetailView } from "@/lib/api";
import { label } from "@/lib/labels";
import { statusTone } from "@/lib/status-tone";
import { RouteLink } from "@/components/route-link";
import { AuthorityBadge, SourceChip, StatusBadge, PageHeader, BackLink, ErrorState } from "@/components/ui";
// React Flow must not SSR — imported from the client-only lazy module.
import { KnowledgeGraph } from "@/components/lazy";
import { AssetSearch } from "./asset-search";
import { HierarchyPanel } from "./hierarchy-panel";
import { LimitsPanel } from "./limits-panel";
import { LinkArrow } from "@/components/icon";

// Provenance and structure, not claims (GraphService.NON_ASSERTING_RELATIONSHIPS): a document link
// was listed as an "unverified fact" whose text was a filename.
const LINK_ONLY = new Set(["DOCUMENTED_BY", "MENTIONS_PERSON", "MENTIONS_ORGANISATION", "CONTAINS_TOPOLOGY_ELEMENT"]);

export function AssetView({ asset: a, saved = false }: { asset: AssetDetailView; /** The copy kept on this device: the parts that ask the server are left out. */ saved?: boolean }) {
  const limits = a.knowledge?.filter((k) => k.limit) ?? [];
  const facts = a.knowledge?.filter((k) => !k.limit && !LINK_ONLY.has(k.relationship)) ?? null;
  const documents = a.knowledge?.filter((k) => LINK_ONLY.has(k.relationship)) ?? null;
  const classLabel = label(a.equipment_class);

  const stats = [
    { label: "Open work orders", value: a.open_work_orders ?? "—" },
    { label: "Compliance gaps", value: a.compliance_gaps ?? "—" },
    // Read from the INSPECTION_RECORD edge written by an inspection-complete event, not from linked
    // documents, so an asset can show an inspection report under Knowledge and still have no date here.
    { label: "Last inspection", value: a.last_inspection ? new Date(a.last_inspection).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" }) : "—", note: a.last_inspection ? null : "No inspection-complete event found" },
  ];

  return (
    <div data-testid="asset-detail-workspace" className="mx-auto max-w-[1400px]">
      <BackLink href="/assets">Assets</BackLink>

      <div data-testid="asset-summary" className="mt-4 overflow-hidden rounded-xl border border-line bg-surface shadow-sm">
        <PageHeader
          compact
          className="px-4 py-5 sm:px-5"
          title={a.name}
          lede={<><span className="tabular text-accent">{a.asset_id}</span>, {classLabel}{a.parent && <>, part of {a.parent}</>}</>}
          actions={
            <>
              {a.asset_id.startsWith("PUB-") && <StatusBadge tone="neutral">Real public record</StatusBadge>}
              <StatusBadge tone={a.criticalityTone}>{a.criticalityLabel}</StatusBadge>
            </>
          }
        />
        <div className="divide-y divide-line border-t border-line sm:grid sm:grid-cols-3 sm:divide-x sm:divide-y-0">
          {stats.map((s) => (
            <div key={s.label} className="px-4 py-3.5 sm:px-5">
              <p className="text-micro font-semibold uppercase tracking-[0.1em] text-muted">{s.label}</p>
              <p className="tabular mt-1.5 text-title font-semibold leading-none text-ink">{s.value}</p>
              {"note" in s && s.note ? <p className="mt-1.5 text-caption text-muted">{s.note}</p> : null}
            </div>
          ))}
        </div>
      </div>

      {limits.length > 0 && <LimitsPanel limits={limits} titles={new Map(documents?.map((k) => [k.source_doc, k.claim]))} />}

      <div data-testid="asset-detail-columns" className="fluid-tile-pair mt-6">
        <section className="overflow-hidden rounded-xl border border-line bg-surface shadow-sm">
          <div className="flex flex-col gap-1 border-b border-line px-4 py-4 sm:flex-row sm:items-start sm:justify-between sm:gap-3 sm:px-5">
            <div className="min-w-0">
              <h2 className="text-sm font-semibold text-ink">Knowledge</h2>
              <p className="mt-0.5 text-caption text-muted">Facts linked to this asset, with the authority and verification status of each, and the documents that describe it.</p>
            </div>
            {/* Both counts: "0 facts" over a list of linked documents read as an empty asset. */}
            {facts && documents && (
              <span className="tabular shrink-0 whitespace-nowrap text-label font-semibold text-muted">
                {facts.length} {facts.length === 1 ? "fact" : "facts"}, {documents.length} {documents.length === 1 ? "document" : "documents"}
              </span>
            )}
          </div>
          <div className="divide-y divide-line">
          {a.knowledge === null && (
            <ErrorState size="row" className="px-4 py-6 sm:px-5" title="Could not load the knowledge for this asset" error="Reload the page to try again." />
          )}
          {facts?.length === 0 && documents?.length === 0 && (
            <p className="px-4 py-10 text-center text-body text-muted sm:px-5">
              {limits.length ? "No facts or documents are linked to this asset yet." : "Nothing is linked to this asset yet."}
            </p>
          )}
          {facts?.map((k, i) => (
            <article key={`${k.source_doc}-${i}`} className="px-4 py-4 sm:px-5">
              {/* The relationship first: a claim that is only a target's file name read as a stray filename. */}
              <p className="max-w-3xl text-body leading-relaxed text-ink [overflow-wrap:anywhere]">
                {k.relationshipLabel && <span className="font-semibold">{k.relationshipLabel}: </span>}
                {k.claim}
              </p>
              <div className="mt-3 flex flex-wrap items-center gap-2">
                <AuthorityBadge level={k.authority_level} />
                <StatusBadge tone={statusTone(k.verification)}>{label(k.verification)}</StatusBadge>
                <RouteLink
                  href={`/documents/${encodeURIComponent(k.source_doc)}`}
                  className="max-w-full rounded-md"
                  fallback={<SourceChip quarantine={k.verification !== "verified"}>{k.source_doc}</SourceChip>}
                >
                  <SourceChip quarantine={k.verification !== "verified"}>{k.source_doc}</SourceChip>
                </RouteLink>
              </div>
            </article>
          ))}
          {documents && documents.length > 0 && (
            <div className="px-4 py-4 sm:px-5">
              <h3 className="font-sans text-micro font-semibold uppercase tracking-[0.1em] text-muted">Linked documents</h3>
              {/* Two columns, so every title starts at the same x whatever its badge's width. Roles
                  that cannot open /documents still read the title, as text. */}
              <ul className="mt-2 grid grid-cols-[max-content_minmax(0,1fr)] items-start gap-x-2 gap-y-2">
                {documents.map((k, i) => (
                  <li key={`${k.source_doc}-${i}`} className="contents">
                    <AuthorityBadge level={k.authority_level} />
                    <RouteLink
                      href={`/documents/${encodeURIComponent(k.source_doc)}`}
                      className="min-w-0 text-body leading-[22px] text-link [overflow-wrap:anywhere] hover:underline"
                      fallback={<span className="min-w-0 text-body leading-[22px] text-ink [overflow-wrap:anywhere]">{k.claim}</span>}
                    >
                      {k.claim}
                    </RouteLink>
                  </li>
                ))}
              </ul>
            </div>
          )}
          </div>
        </section>

        <aside className="overflow-hidden rounded-xl border border-line bg-surface shadow-sm">
          <div className="border-b border-line px-4 py-4 sm:px-5">
            <h2 className="text-sm font-semibold text-ink">Asset identity</h2>
            <p className="mt-0.5 text-caption text-muted">Canonical master-data record.</p>
          </div>
          <dl className="divide-y divide-line px-4 sm:px-5">
            <div className="py-3.5">
              <dt className="text-label text-muted">Asset ID</dt>
              <dd className="tabular mt-1 text-caption font-semibold text-accent">{a.asset_id}</dd>
            </div>
            <div className="py-3.5">
              <dt className="text-label text-muted">Equipment class</dt>
              <dd className="mt-1 text-caption font-medium text-ink">{classLabel}</dd>
            </div>
            <div className="py-3.5">
              <dt className="text-label text-muted">Parent asset</dt>
              <dd className="mt-1 text-caption font-medium text-ink">
                {a.parent ? (
                  <Link href={`/assets/${encodeURIComponent(a.parent)}`} className="tabular text-link hover:underline">{a.parent}</Link>
                ) : (
                  "None recorded"
                )}
              </dd>
            </div>
            <div className="py-3.5">
              <dt className="text-label text-muted">Tag aliases</dt>
              <dd className="mt-2 flex flex-wrap gap-2">
                {a.aliases === null && <span role="alert" className="text-caption text-danger">Aliases could not be loaded</span>}
                {a.aliases?.length === 0 && <span className="text-caption text-muted">No aliases recorded</span>}
                {a.aliases?.map((al) => (
                  <span key={al} className="rounded-md border border-line bg-surface-2 px-2 py-1 text-caption text-muted">{al}</span>
                ))}
              </dd>
            </div>
          </dl>
        </aside>
      </div>

      {saved ? (
        <p className="mt-6 border border-line bg-surface px-4 py-3 text-body text-muted sm:px-5">Search, the equipment hierarchy and the knowledge graph need a connection.</p>
      ) : (
        <>
          <div className="fluid-tile-pair mt-6">
            <AssetSearch assetId={a.asset_id} />
            <HierarchyPanel assetId={a.asset_id} />
          </div>

          <section className="mt-6 overflow-hidden rounded-xl border border-line bg-surface shadow-sm">
            <div className="flex items-center justify-between gap-3 border-b border-line px-4 py-4 sm:px-5">
              <div>
                <h2 className="text-sm font-semibold text-ink">Knowledge graph</h2>
                <p className="mt-0.5 text-caption text-muted">Relationships connected to this asset.</p>
              </div>
              <RouteLink
                href={`/graph?asset=${encodeURIComponent(a.asset_id)}`}
                className="shrink-0 text-caption font-semibold text-link hover:underline focus-visible:outline-2 focus-visible:outline-accent"
              >
                Open full graph<LinkArrow />
              </RouteLink>
            </div>
            <div className="p-3 sm:p-4">
              <KnowledgeGraph assetId={a.asset_id} />
            </div>
          </section>
        </>
      )}
    </div>
  );
}
