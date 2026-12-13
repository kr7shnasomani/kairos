"use client";

import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import type { VaultDocument } from "@/lib/types";
import { label } from "@/lib/labels";
import { AuthorityBadge, DataTable, EmptyState, FilterTabs, StatusBadge, statusTone, Timestamp, Truncate, type TableColumn } from "@/components/ui";
import { ViewFileLink } from "@/components/view-file-link";

/** VaultDocument re-mapped so it satisfies DataTable's Record constraint. */
type DocRow = Pick<VaultDocument, keyof VaultDocument>;

// No column sorting: the server pages 25 documents at a time, newest first, so sorting the page
// in view looked like sorting the vault and was not.
const COLUMNS: TableColumn<DocRow>[] = [
  {
    key: "file_name", label: "Document", className: "md:w-[29%]",
    render: (r) => (
      <span className="block min-w-0">
        {/* A real link: rows opened only on a mouse click, so no document was reachable by keyboard. */}
        <Link href={`/documents/${encodeURIComponent(r.document_id)}`} onClick={(e) => e.stopPropagation()} className="block min-w-0 hover:underline">
          <Truncate text={r.file_name} className="font-semibold text-ink" />
        </Link>
        <span className="tabular block truncate text-label font-medium text-muted">{r.document_id}</span>
      </span>
    ),
  },
  {
    key: "document_type", label: "Type and source", className: "hidden w-[16%] lg:table-cell",
    render: (r) => (
      <span className="block min-w-0">
        <span className="block truncate text-caption font-medium text-ink" title={label(r.document_type)}>{label(r.document_type)}</span>
        <span className="block truncate text-label text-muted">{label(r.source_system)}</span>
      </span>
    ),
  },
  {
    key: "authority_level", label: "Authority", className: "hidden w-[14%] md:table-cell",
    render: (r) => (
      <span className="block min-w-0">
        <AuthorityBadge level={r.authority_level} />
        <span className="mt-1 block whitespace-nowrap text-label text-muted">{(r.asset_links ?? []).length} linked {(r.asset_links ?? []).length === 1 ? "asset" : "assets"}</span>
      </span>
    ),
  },
  {
    key: "status", label: "State", className: "w-24 md:w-[12%]",
    render: (r) => <StatusBadge tone={statusTone(r.status)}>{label(r.status)}</StatusBadge>,
  },
  {
    key: "ingested_at", label: "Ingested", className: "hidden w-[220px] xl:table-cell",
    render: (r) => <Timestamp value={r.ingested_at} />,
  },
  {
    key: "download", label: "File", align: "right", className: "hidden w-24 sm:table-cell",
    render: (r) => (r.vault_url ? (
      <ViewFileLink
        documentId={r.document_id}
        label="Download"
        download
        accessibleName={`Download ${r.file_name}`}
        className="inline-flex min-h-11 items-center text-link transition-opacity hover:underline disabled:opacity-60 sm:min-h-6"
      />
    ) : null),
  },
];

/** The state filter is a server query (`?state=`), and its counts are the whole vault's, passed in
 *  by the page: counting the rows in view said "All 100" over a 497-document vault. */
export function DocumentsTable({ items, counts }: { items: VaultDocument[]; counts: { all: number; active: number; superseded: number } }) {
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const stateFilter = params.get("state") ?? "all";

  function setState(next: string) {
    const q = new URLSearchParams();
    if (next !== "all") q.set("state", next);
    router.push(q.size ? `${pathname}?${q}` : pathname);
  }

  return (
    <section data-testid="documents-registry" className="mt-4">
      <div className="mb-3 flex flex-wrap items-center gap-3">
        <FilterTabs
          tabs={[
            { key: "all", label: "All", count: counts.all },
            { key: "active", label: "Active", count: counts.active },
            { key: "superseded", label: "Superseded", count: counts.superseded },
          ]}
          active={stateFilter}
          onChange={setState}
        />
      </div>
      <DataTable<DocRow>
        columns={COLUMNS}
        rows={items}
        keyFn={(r) => r.document_id}
        // Columns fold away as the screen narrows: with Ingested (220 px) shown at 660 px, the rest
        // were squeezed to "L5 Fiel", so it waits for xl.
        minWidth={340}
        onRowClick={(r) => router.push(`/documents/${encodeURIComponent(r.document_id)}`)}
        emptyState={<EmptyState message="No documents match this filter." />}
      />
    </section>
  );
}
