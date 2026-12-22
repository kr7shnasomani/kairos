// Vault document detail: provenance, version chain, topology link, supersede action.
import Link from "next/link";
import { notFound } from "next/navigation";
import { getDocument, getDocumentStatus, isForbidden, isNotFound } from "@/lib/api";
import { authorityLabel, relativeTime } from "@/lib/utils";
import { label } from "@/lib/labels";
import { AuthorityBadge, SourceChip, StatusBadge, Timeline, type TimelineEvent, PageHeader, Timestamp } from "@/components/ui";
import { statusTone } from "@/lib/status-tone";
import { BlastRadiusPanel, SupersedeAction } from "@/components/lazy";
import { ExtractFormAction } from "./extract-form-action";
import { DemoFence } from "@/components/demo-fence";
import { ExtractionPanel } from "./extraction-panel";
import { OcrReviewActions } from "./ocr-review-actions";
import { ViewFileLink } from "@/components/view-file-link";
import { RedactedExport } from "./redacted-export";
import type { VaultDocument } from "@/lib/types";

import { Icon } from "@/components/icon";
function fmtSize(bytes?: number): string {
  if (!bytes) return "—";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function buildVersionChain(old: VaultDocument, newer: VaultDocument): TimelineEvent[] {
  return [
    {
      id: old.document_id,
      timestamp: relativeTime(old.ingested_at),
      label: old.document_id,
      description: old.file_name,
      tone: "neutral",
      meta: label(old.status),
    },
    {
      id: newer.document_id,
      timestamp: relativeTime(newer.ingested_at),
      label: newer.document_id,
      description: newer.file_name,
      tone: "verified",
      meta: label(newer.status),
    },
  ];
}

export default async function DocumentDetailPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const res = await getDocument(id).catch((e) => {
    // Another site's document reads as missing: the not-found page says "or your account cannot see
    // it", where a blank page said nothing.
    if (isNotFound(e) || isForbidden(e)) notFound();
    throw e;
  });
  const { data: d } = res;
  if (!d) notFound();

  // The version next to this one: what replaced it, or else what it replaced (`version_chain` points
  // from the new document to the old). Independent of the pipeline status, so fetched together.
  // A status failure hides only the review notice; it never blocks the document itself.
  const otherId = d.superseded_by ?? d.version_chain;
  const [other, status] = await Promise.all([
    otherId ? getDocument(otherId).then(({ data }) => data).catch(() => null) : null,
    getDocumentStatus(d.document_id).then(({ data }) => data).catch(() => null),
  ]);

  const versions = other && (d.superseded_by ? { old: d, newer: other } : { old: other, newer: d });

  const meta: { label: string; value: React.ReactNode }[] = [
    { label: "Type", value: label(d.document_type) },
    { label: "Source system", value: label(d.source_system) },
    // The exact UTC time like the list, with who ingested it.
    { label: "Ingested", value: <><Timestamp value={d.ingested_at} /><span className="mt-0.5 block text-muted">{d.ingested_by_name ?? d.ingested_by}</span></> },
    { label: "File", value: `${d.mime_type ?? "—"}, ${fmtSize(d.file_size_bytes)}` },
  ];

  return (
    <div data-testid="document-detail-workspace" className="mx-auto max-w-[1400px]">
      <Link href="/documents" className="inline-flex min-h-11 items-center gap-1.5 text-body text-muted hover:text-ink sm:min-h-0">
        <Icon name="caret-left" size={15} />
        Documents
      </Link>

      <div className="mt-4 flex flex-wrap items-center gap-x-3 gap-y-2">
        <AuthorityBadge level={d.authority_level} />
        {/* Every state by its own name: disputed and archived used to show a green "Active". */}
        <StatusBadge tone={statusTone(d.status)}>{label(d.status)}</StatusBadge>
        {d.handwriting_suspect && (
          <StatusBadge tone="caution">Handwriting suspect, read from image</StatusBadge>
        )}
      </div>
      <PageHeader
        compact
        className="mt-1"
        title={<span className="tabular">{d.document_id}</span>}
        lede={d.file_name}
      />

      <div data-testid="document-detail-summary" className="mt-5 grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        {meta.map((m) => (
          <div key={m.label} className="rounded-xl border border-line bg-surface p-3.5">
            <p className="text-micro font-semibold uppercase tracking-[0.1em] text-muted">{m.label}</p>
            <p className="mt-1.5 text-caption leading-snug">{m.value}</p>
          </div>
        ))}
      </div>

      {/* The OCR gate stopped this document: nothing from it was indexed or linked, so saying
          so here is the difference between "held for review" and "a document with no facts". */}
      {status?.stage === "review_required" && (
        <div data-testid="ocr-review-held" role="status" className="mt-4 rounded-xl border border-[color-mix(in_srgb,var(--caution)_35%,var(--line))] bg-[color-mix(in_srgb,var(--caution)_9%,var(--surface))] p-4">
          <p className="text-body font-semibold text-caution">Held for OCR review</p>
          <p className="mt-1 text-caption text-muted">
            {status.details ?? "The scan's recognised text is not reliable enough to use unreviewed."}
            {" "}Its text has not been indexed or linked into the knowledge graph, so it contributes no facts until a person reviews the scan.
          </p>
          <OcrReviewActions documentId={d.document_id} />
        </div>
      )}
      {status?.stage === "failed" && (
        <div data-testid="extraction-failed" role="status" className="mt-4 rounded-xl border border-[color-mix(in_srgb,var(--caution)_35%,var(--line))] bg-[color-mix(in_srgb,var(--caution)_9%,var(--surface))] p-4">
          <p className="text-body font-semibold text-caution">Extraction did not finish</p>
          <p className="mt-1 text-caption text-muted">
            {status.details ?? "The file is safe in the vault. Upload the same file again to retry."}
          </p>
        </div>
      )}
      {status?.stage === "rejected" && (
        <div data-testid="ocr-review-rejected" className="mt-4 rounded-xl border border-line bg-surface p-4">
          <p className="text-body font-semibold text-ink">Rejected at OCR review</p>
          <p className="mt-1 text-caption text-muted">
            {status.details ?? "A reviewer judged the scan unreadable."} Nothing is extracted from this scan; the original stays in the vault.
          </p>
        </div>
      )}

      {d.document_type === "pid_drawing" && (
        <div className="mt-4 flex items-center justify-between rounded-xl border border-line bg-surface px-4 py-3">
          <p className="text-caption text-muted">P&ID topology available for this drawing.</p>
          <Link
            href={`/documents/${encodeURIComponent(d.document_id)}/topology`}
            className="inline-flex min-h-11 items-center text-caption font-medium text-link hover:underline sm:min-h-0"
          >
            View topology →
          </Link>
        </div>
      )}

      {d.superseded_by && (
        <div className="mt-4 rounded-xl border border-[color-mix(in_srgb,var(--caution)_35%,var(--line))] bg-[color-mix(in_srgb,var(--caution)_9%,var(--surface))] p-4">
          <p className="text-caption">
            Superseded by{" "}
            <Link href={`/documents/${encodeURIComponent(d.superseded_by)}`} className="font-semibold text-link hover:underline">
              {d.superseded_by}
            </Link>
            . The original artifact is kept unchanged in the vault.
          </p>
        </div>
      )}

      <div data-testid="document-detail-layout" className="mt-6 grid items-start gap-5 lg:grid-cols-[minmax(0,1fr)_320px]">
        <div data-testid="document-evidence" className="min-w-0 space-y-6">
      <section>
        <h2 className="text-xs font-bold uppercase tracking-[0.1em] text-muted">Provenance</h2>
        <div className="mt-2.5 space-y-2 rounded-xl border border-line bg-surface p-4 text-caption">
          <Row label="Authority">{authorityLabel(d.authority_level)}</Row>
          {d.sha256_hash && <Row label="SHA-256"><span className="tabular break-all text-muted">{d.sha256_hash}</span></Row>}
          <Row label="Vault">
            {d.vault_url
              ? <ViewFileLink documentId={d.document_id} label="Open file ↗" className="inline-flex min-h-11 items-center font-medium text-link hover:underline disabled:opacity-60 sm:min-h-6" />
              : <span className="text-muted">Authenticated vault URL (available live)</span>}
          </Row>
        </div>
      </section>

      <ExtractionPanel documentId={d.document_id} />

      {/* Version chain */}
      {versions && (
        <section>
          <h2 className="mb-3 text-xs font-bold uppercase tracking-[0.1em] text-muted">
            Version chain
          </h2>
          <Timeline
            events={buildVersionChain(versions.old, versions.newer)}
          />
          <div className="mt-3 rounded-xl border border-line bg-surface p-4 text-caption">
            <p className="font-semibold text-muted mb-2">Metadata comparison</p>
            <div className="grid grid-cols-2 gap-4">
              {([
                ["Authority", (x: VaultDocument) => authorityLabel(x.authority_level)],
                ["Source system", (x: VaultDocument) => label(x.source_system)],
                ["Ingested", (x: VaultDocument) => <Timestamp value={x.ingested_at} />],
                ["Type", (x: VaultDocument) => label(x.document_type)],
              ] as const).map(([name, show]) => (
                <div key={name}>
                  <p className="text-micro font-semibold uppercase tracking-[0.1em] text-muted mb-1">{name}</p>
                  <div className="flex flex-col gap-0.5">
                    <span className="text-label text-muted line-through">{show(versions.old)}</span>
                    <span className="text-label font-semibold text-ink">{show(versions.newer)}</span>
                  </div>
                </div>
              ))}
            </div>
          </div>
        </section>
      )}

      <BlastRadiusPanel documentId={d.document_id} />
        </div>

        <aside data-testid="document-context" className="space-y-5 rounded-xl border border-line bg-surface p-4 shadow-sm lg:sticky lg:top-6">
          <section>
            <h2 className="text-xs font-bold uppercase tracking-[0.1em] text-muted">Linked assets</h2>
            {d.asset_links && d.asset_links.length > 0 ? (
              <div className="mt-2.5 flex flex-wrap gap-2">
                {d.asset_links.map((aid) => (
                  <Link key={aid} href={`/assets/${encodeURIComponent(aid)}`} className="inline-flex min-h-11 items-center">
                    <SourceChip>{aid}</SourceChip>
                  </Link>
                ))}
              </div>
            ) : (
              <p className="mt-2 text-caption text-muted">No assets linked to this artifact.</p>
            )}
          </section>

          <DemoFence showcase={!!d.showcase}>
            <RedactedExport documentId={d.document_id} />
            {d.mime_type === "application/pdf" && <ExtractFormAction documentId={d.document_id} />}
          </DemoFence>

      {/* Supersede only an active document: offered on a superseded one, the flow ingested the
          replacement first and then failed, leaving an extra active document behind. */}
      {d.status === "active" && (
        <DemoFence showcase={!!d.showcase}>
          <SupersedeAction documentId={d.document_id} assetId={d.asset_links?.[0] ?? null} />
        </DemoFence>
      )}
        </aside>
      </div>
    </div>
  );
}

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex flex-wrap items-baseline gap-x-3">
      <span className="w-20 shrink-0 text-label font-semibold uppercase tracking-[0.1em] text-muted">{label}</span>
      <span className="min-w-0 flex-1">{children}</span>
    </div>
  );
}
