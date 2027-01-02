"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { TERMINAL_STAGES, type DocumentPipelineStage, type DocumentStatus } from "@/lib/types";
import { ingestDocument, getDocumentStatus, type DocumentIngestResponse } from "@/lib/api";
import { useRole, RESOLVE_ROLES, AUTHORITY_ASSERT_ROLES, visibleTo } from "@/components/use-role";
import { Button, StatusBadge, Timeline, PageHeader, BackLink } from "@/components/ui";

import { Icon, LinkArrow } from "@/components/icon";
import { ACCEPTED_FILES, localDateString } from "@/lib/utils";

// Default authority follows the dataset canon (regulation L1 … field shift log L5); the uploader can
// still override it. A flat L3 default filed SOPs and shift logs as OEM-grade evidence.
const DOC_TYPES = [
  { value: "oem_manual", label: "OEM manual / bulletin", authority: "3" },
  { value: "procedure", label: "Procedure (SOP)", authority: "4" },
  { value: "inspection_report", label: "Inspection report", authority: "4" },
  { value: "ptw", label: "Permit to work", authority: "4" },
  { value: "shift_log", label: "Shift log", authority: "5" },
  { value: "regulation", label: "Regulation", authority: "1" },
  { value: "pid_drawing", label: "P&ID drawing", authority: "3" },
  { value: "incident_report", label: "Incident report", authority: "4" },
] as const;


// Asked every 2 seconds for 5 minutes. A read that stalled used to be asked about for as long as the tab was open.
const POLL_MS = 2000;
const MAX_POLLS = 150;

const STAGE_ORDER: DocumentPipelineStage[] = ["queued", "ocr", "ner", "graph_linking", "indexing", "complete"];
const STAGE_LABEL: Record<DocumentPipelineStage, string> = {
  queued: "Queued", ocr: "OCR extraction", ner: "Entity extraction",
  graph_linking: "Graph linking", indexing: "Vector + text indexing",
  complete: "Complete", review_required: "Review required", rejected: "Rejected at review", failed: "Failed",
};

// The 25 MB limit of backend/api/routers/documents.py.
const MAX_UPLOAD_BYTES = 25 * 1024 * 1024;

function fmtBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${Math.round(n / 1024)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

export default function IngestPage() {
  const role = useRole();
  const fileRef = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [docType, setDocType] = useState<string>("procedure");
  const [assetId, setAssetId] = useState("");
  // Empty means a manual upload: the field showed the stored code "manual_upload" as its value.
  const [sourceSystem, setSourceSystem] = useState("");
  const [authority, setAuthority] = useState("4");
  const [documentDate, setDocumentDate] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<DocumentIngestResponse | null>(null);
  const [status, setStatus] = useState<DocumentStatus | null>(null);
  const [pollStopped, setPollStopped] = useState(false);

  const canIngest = visibleTo(RESOLVE_ROLES, role);
  // Levels 1 to 3 need reliability or admin; the backend caps anyone else to 4, so do not offer them.
  // Same rule as the API: demo acts as reliability there (on showcase rows only).
  const canAssert = visibleTo(AUTHORITY_ASSERT_ROLES, role);
  const isDemo = role === "demo";
  const tooBig = !!file && file.size > MAX_UPLOAD_BYTES;
  const levels = canAssert ? [1, 2, 3, 4, 5] : [4, 5];
  const level = levels.includes(Number(authority)) ? authority : "4";

  // Poll the pipeline status until it reaches a terminal stage or the limit; "Check again" restarts it.
  useEffect(() => {
    if (!result?.document_id || pollStopped) return;
    let alive = true;
    let polls = 0;
    let timer: ReturnType<typeof setTimeout>;
    const id = result.document_id;
    const tick = async () => {
      try {
        const { data } = await getDocumentStatus(id);
        if (!alive) return;
        if (data) {
          setStatus(data);
          if (TERMINAL_STAGES.includes(data.stage)) return;
        }
      } catch {
        // One slow status read (4 s budget) used to reject here and stop polling for good, freezing
        // the timeline mid-pipeline. Keep polling on the same cadence instead.
        if (!alive) return;
      }
      if (++polls >= MAX_POLLS) setPollStopped(true);
      else timer = setTimeout(tick, POLL_MS);
    };
    tick();
    return () => { alive = false; clearTimeout(timer); };
  }, [result, pollStopped]);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!file) return;
    setBusy(true);
    setError(null);
    setStatus(null);
    setPollStopped(false);
    try {
      const fd = new FormData();
      fd.append("file", file);
      fd.append("document_type", docType);
      fd.append("source_system", sourceSystem.trim() || "manual_upload");
      fd.append("authority_level", level);
      if (assetId.trim()) fd.append("asset_id", assetId.trim());
      if (documentDate) fd.append("occurred_at", documentDate);
      const res = await ingestDocument(fd);
      setResult(res);
    } catch (err) {
      // The server's own reason (file too large, unknown asset, the demo fence), not a guess.
      setError(err instanceof Error ? err.message : "Ingestion failed. Try again.");
    } finally {
      setBusy(false);
    }
  }

  // `complete` is terminal, so every step is done — rendering it as the running step left the last row
  // on "in progress" forever. `review_required` stops after OCR (the confidence gate); `failed` has
  // nothing running.
  const running = status && !TERMINAL_STAGES.includes(status.stage) ? STAGE_ORDER.indexOf(status.stage) : -1;
  const lastDone = !status
    ? -1
    : status.stage === "complete"
      ? STAGE_ORDER.length - 1
      : status.stage === "review_required"
        ? STAGE_ORDER.indexOf("ocr")
        : running - 1;
  const timelineEvents = status
    ? STAGE_ORDER.map((s, i) => {
        const reached = i <= lastDone;
        const isCurrent = i === running;
        return {
          id: s,
          timestamp: isCurrent ? "in progress" : reached ? "done" : "pending",
          label: STAGE_LABEL[s],
          tone: (isCurrent ? "info" : reached ? "verified" : "neutral") as "info" | "verified" | "neutral",
        };
      })
    : [];

  return (
    <div data-testid="ingest-workspace" className="mx-auto max-w-[1400px]">
      <BackLink href="/documents">Documents</BackLink>

      <PageHeader className="mt-4" title="Ingest a Document" info="Add a document to the vault, where it is stored byte for byte and read by the extraction pipeline. A file already in the vault (same SHA-256) is recognised, not stored twice." />

      {!canIngest && (
        <div className="mt-5 rounded-xl border border-line bg-surface p-5 text-body text-muted">
          Document ingestion needs the <span className="font-semibold text-ink">engineer</span>,{" "}
          <span className="font-semibold text-ink">reliability</span> or <span className="font-semibold text-ink">admin</span> role.
        </div>
      )}

      {canIngest && !result && (
        <>
        <form data-testid="ingest-intake" onSubmit={handleSubmit} className="mt-6 grid gap-4 lg:grid-cols-[minmax(0,1.35fr)_minmax(260px,0.65fr)] lg:items-start">
          <div className="rounded-xl border border-line bg-surface p-4 shadow-sm sm:p-5">
            <div className="mb-4">
              <p className="text-label font-semibold uppercase tracking-[0.1em] text-muted">Source file</p>
              <h2 className="mt-1 text-subtitle font-semibold text-ink">Add evidence to the vault</h2>
            </div>
            <button
              data-testid="ingest-file-drop"
              type="button"
              onClick={() => fileRef.current?.click()}
              // It says "drop" to users, so it takes a dropped file.
              onDragOver={(e) => e.preventDefault()}
              onDrop={(e) => {
                e.preventDefault();
                const dropped = e.dataTransfer.files?.[0];
                if (dropped) setFile(dropped);
              }}
              className="lp-cell flex min-h-40 w-full flex-col items-center justify-center gap-2 rounded-xl border border-dashed border-line bg-surface-2 px-5 py-8 text-center focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
            >
              <span className="grid size-11 place-items-center rounded-xl bg-surface text-muted shadow-sm" aria-hidden="true">
                <Icon name="upload-simple" className="size-6" />
              </span>
              <span className="text-body font-semibold text-ink">{file ? file.name : "Choose a source file"}</span>
              <span className={tooBig ? "text-label text-danger" : "text-label text-muted"}>
                {file
                  ? tooBig ? `${fmtBytes(file.size)}, over the 25 MB limit` : `${fmtBytes(file.size)} selected`
                  : "PDF, image, spreadsheet, text or email, up to 25 MB"}
              </span>
            </button>
            <input ref={fileRef} type="file" accept={ACCEPTED_FILES} className="hidden" aria-label="Document file" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />

            <div data-testid="ingest-metadata" className="mt-5 border-t border-line pt-5">
              <p className="mb-3 text-label font-semibold uppercase tracking-[0.1em] text-muted">Evidence metadata</p>
              <div className="grid gap-4 sm:grid-cols-2">
                <label className="block text-caption">
                  <span className="font-semibold text-ink">Document type</span>
                  <select
                    value={docType}
                    onChange={(e) => {
                      const next = DOC_TYPES.find((t) => t.value === e.target.value);
                      setDocType(e.target.value);
                      if (next) setAuthority(next.authority);
                    }}
                    className="mt-1 min-h-9 w-full rounded-lg border border-line bg-surface px-2.5 text-body"
                  >
                    {DOC_TYPES.map((t) => <option key={t.value} value={t.value}>{t.label}</option>)}
                  </select>
                </label>
                <div>
                <label className="block text-caption">
                  <span className="font-semibold text-ink">Authority level</span>
                  <select value={level} onChange={(e) => setAuthority(e.target.value)} className="mt-1 min-h-9 w-full rounded-lg border border-line bg-surface px-2.5 text-body">
                    {levels.map((l) => <option key={l} value={l}>L{l}</option>)}
                  </select>
                </label>
                {!canAssert && <p className="mt-1 text-label text-muted">Levels 1 to 3 need the reliability or admin role.</p>}
                </div>
                <label className="block text-caption">
                  {/* The demo account files uploads against a showcase asset; the API refuses one without. */}
                  <span className="font-semibold text-ink">Asset link {isDemo ? <span className="font-normal text-muted">(a DEMO- asset, required)</span> : <span className="font-normal text-muted">(optional)</span>}</span>
                  <input value={assetId} onChange={(e) => setAssetId(e.target.value)} required={isDemo} placeholder={isDemo ? "DEMO-P-1101A" : "EQ-101"} className="mt-1 min-h-9 w-full rounded-lg border border-line bg-surface px-2.5 text-body" />
                </label>
                <label className="block text-caption">
                  <span className="font-semibold text-ink">Source system</span>
                  <input value={sourceSystem} onChange={(e) => setSourceSystem(e.target.value)} placeholder="Manual upload" className="mt-1 min-h-9 w-full rounded-lg border border-line bg-surface px-2.5 text-body" />
                </label>
                <div>
                  <label className="block text-caption">
                    <span className="font-semibold text-ink">Document date <span className="font-normal text-muted">(optional)</span></span>
                    <input type="date" value={documentDate} max={localDateString()} onChange={(e) => setDocumentDate(e.target.value)} aria-describedby="document-date-hint" className="mt-1 min-h-9 w-full rounded-lg border border-line bg-surface px-2.5 text-body" />
                  </label>
                  <p id="document-date-hint" className="mt-1 text-label text-muted">The date printed on it. It tells which of two documents is newer.</p>
                </div>
              </div>
            </div>

            <div className="mt-5 flex flex-wrap items-center gap-3 border-t border-line pt-4">
              <Button type="submit" variant="primary" disabled={!file || tooBig || busy}>{busy ? "Uploading…" : "Ingest document"}</Button>
              {error && <span role="alert" className="text-body text-danger">{error}</span>}
            </div>
          </div>

          <aside data-testid="ingest-guide" className="rounded-xl border border-line bg-surface p-4 shadow-sm sm:p-5">
            <p className="text-label font-semibold uppercase tracking-[0.1em] text-muted">What happens next</p>
            <ol className="mt-3 divide-y divide-line">
              {[
                ["Vault storage", "Hash, deduplicate, and retain the source byte\u2011for\u2011byte."],
                ["Extraction", "Read text and identify equipment, events, and technical entities."],
                ["Knowledge linking", "Connect verified evidence to the graph and search indexes."],
              ].map(([title, detail], index) => (
                <li key={title} className="flex gap-3 py-3 first:pt-1 last:pb-0">
                  <span className="tabular grid size-7 shrink-0 place-items-center rounded-full bg-surface-2 text-label font-semibold text-ink">{index + 1}</span>
                  <span><span className="block text-caption font-semibold text-ink">{title}</span><span className="mt-0.5 block text-label text-muted">{detail}</span></span>
                </li>
              ))}
            </ol>
          </aside>
        </form>
        </>
      )}

      {result && (
        <section className="mt-6">
          <div className="grid gap-4 lg:grid-cols-[minmax(0,0.7fr)_minmax(0,1.3fr)] lg:items-start">
          <div className="rounded-xl border border-line bg-surface p-5 shadow-sm">
            <div className="flex flex-wrap items-center gap-3">
              {result.status === "duplicate"
                ? <StatusBadge tone="caution">Already ingested</StatusBadge>
                : <StatusBadge tone="verified">Stored in vault</StatusBadge>}
              <span className="tabular text-body font-semibold text-accent">{result.document_id}</span>
            </div>
            <p className="mt-2 text-caption text-muted">
              {result.status === "duplicate"
                ? "This exact file is already in the vault, so it was not stored again."
                : "Stored unchanged and queued for extraction. Progress shows under Pipeline status."}
            </p>
            {result.authority_capped && (
              <p role="status" data-testid="ingest-authority-capped" className="mt-3 rounded-lg border border-line bg-surface-2 p-3 text-caption text-ink">
                <span className="font-semibold">Authority lowered.</span> You asked for L{result.authority_requested}; it was
                stored as L{result.authority_level}. Levels 1 to 3 can only be asserted by a reliability engineer or admin,
                who can re-classify it.
              </p>
            )}
            <div className="mt-3 flex flex-wrap gap-2">
              <Link href={`/documents/${result.document_id}`} className="text-caption text-link hover:underline">Open document<LinkArrow /></Link>
              {docType === "pid_drawing" && (
                <Link href={`/documents/${result.document_id}/topology`} className="text-caption text-link hover:underline">View topology<LinkArrow /></Link>
              )}
            </div>
          </div>

          <div className="rounded-xl border border-line bg-surface p-5 shadow-sm">
            <div className="flex items-center justify-between">
              <p className="text-label font-bold uppercase tracking-[0.1em] text-muted">Pipeline status</p>
              {status?.stage === "review_required" && <StatusBadge tone="caution">Review required</StatusBadge>}
              {status?.stage === "failed" && <StatusBadge tone="danger">Failed</StatusBadge>}
              {status?.stage === "rejected" && <StatusBadge tone="neutral">Rejected at review</StatusBadge>}
            </div>
            <div className="mt-4">
              {timelineEvents.length > 0
                ? <Timeline events={timelineEvents} />
                : <p className="text-body text-muted">Waiting for the first pipeline update…</p>}
            </div>
            {pollStopped && (
              <div role="status" className="mt-4 flex flex-wrap items-center justify-between gap-3 border-t border-line pt-4">
                <p className="min-w-0 flex-1 basis-64 text-caption text-muted">
                  Not finished after 5 minutes, so this page stopped checking. The file is safe in the vault, and reading it may still be under way.
                </p>
                <Button onClick={() => setPollStopped(false)}>Check again</Button>
              </div>
            )}
            {status?.stage === "failed" && status.details && (
              <p className="mt-2 text-caption text-muted">{status.details}</p>
            )}
            {/* A held document is not a quarantine item — the review happens on the document itself. */}
            {status?.stage === "review_required" && (
              <Link href={`/documents/${encodeURIComponent(result.document_id)}`} className="mt-2 inline-block text-caption text-link hover:underline">
                Held by the OCR confidence gate. Review the scan on the document<LinkArrow />
              </Link>
            )}
          </div>
          </div>

          <Button className="mt-4" variant="ghost" onClick={() => { setResult(null); setStatus(null); setFile(null); }}>
            Ingest another
          </Button>
        </section>
      )}
    </div>
  );
}
