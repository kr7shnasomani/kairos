"use client";

import { label } from "@/lib/labels";
import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { getDocumentStatus, ingestDocument, supersedeDocument } from "@/lib/api";
import { useRole, RESOLVE_ROLES, AUTHORITY_ASSERT_ROLES, visibleTo } from "@/components/use-role";
import { Button, Modal } from "@/components/ui";
import { TERMINAL_STAGES, type AuthorityLevel } from "@/lib/types";
import { ACCEPTED_FILES } from "@/lib/utils";

const DOC_TYPES = [
  "oem_manual", "procedure", "inspection_report", "ptw",
  "shift_log", "regulation", "pid_drawing", "incident_report",
] as const;
const POLL_MS = 3000;
const MAX_POLLS = 100; // 5 minutes, then the server says why it cannot be replaced yet

export function SupersedeAction({ documentId, assetId }: { documentId: string; assetId?: string | null }) {
  const role = useRole();
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState<"Uploading" | "Reading the replacement" | null>(null);
  // Closing the dialog, or leaving the page, stops a supersede that has not happened yet.
  const wanted = useRef(false);
  useEffect(() => () => { wanted.current = false; }, []);
  const [done, setDone] = useState<string | null>(null);
  // Set instead of `done` when the backend held the supersede for MoC approval (HTTP 202).
  const [pendingMoc, setPendingMoc] = useState<{ mocId: string | null; newId: string } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const [docType, setDocType] = useState<string>("procedure");
  const [authority, setAuthority] = useState<AuthorityLevel>(3);
  // The replacement already in the vault from an earlier attempt: a retry supersedes with it
  // instead of ingesting the file a second time.
  const [replacementId, setReplacementId] = useState<string | null>(null);

  if (!visibleTo(RESOLVE_ROLES, role)) return null;
  // Levels 1 to 3 need reliability or admin; the backend caps anyone else to 4 at ingest.
  const levels = visibleTo(AUTHORITY_ASSERT_ROLES, role) ? [1, 2, 3, 4, 5] : [4, 5];
  const level = levels.includes(authority) ? authority : 4;

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    const file = fileRef.current?.files?.[0];
    if (!file && !replacementId) return;

    const fd = new FormData();
    if (file) fd.append("file", file);
    fd.append("document_type", docType);
    fd.append("authority_level", String(level));
    fd.append("source_system", "manual_upload");
    // The replacement describes the same equipment, so it links to the same asset.
    if (assetId) fd.append("asset_id", assetId);

    setBusy("Uploading");
    setError(null);
    wanted.current = true;
    let newId = replacementId;
    try {
      // Two steps: the replacement enters the vault, then the old version's validity window closes.
      if (!newId) {
        const ingested = await ingestDocument(fd);
        if (ingested.document_id === documentId) {
          setError("That file is identical to this document. Upload the revised version.");
          return;
        }
        newId = ingested.document_id;
        setReplacementId(newId);
      }
      // Which limits the replacement gives is known once it is read, and until then the server refuses.
      setBusy("Reading the replacement");
      for (let polls = 0; polls < MAX_POLLS; polls++) {
        const stage = await getDocumentStatus(newId).then(({ data }) => data?.stage, () => undefined);
        if (stage && TERMINAL_STAGES.includes(stage)) break;
        if (!wanted.current) return;
        await new Promise((resolve) => setTimeout(resolve, POLL_MS));
      }
      if (!wanted.current) return;
      const res = await supersedeDocument(documentId, newId);
      if (res.status === "pending_moc_approval") {
        // Nothing is superseded yet: the old document stays current until the MoC is approved.
        setPendingMoc({ mocId: res.moc_id, newId });
        return;
      }
      setDone(newId);
      setReplacementId(null);
      // Refresh the page so the version chain + blast radius update
      router.refresh();
    } catch (err) {
      // The server's own reason (MoC gate, role, demo fence, already superseded), not a guess.
      const reason = err instanceof Error ? err.message : "Supersede failed. Try again.";
      setError(
        newId
          ? `${reason} The replacement is already in the vault as ${newId}; retrying uses it without uploading again.`
          : reason,
      );
    } finally {
      setBusy(null);
    }
  }

  function close() {
    wanted.current = false;
    setOpen(false);
  }

  // The explanation lives with the button: on the page it showed for the read-only auditor too,
  // "This action is irreversible." above no action at all.
  return (
    <>
      <section className="border-t border-line pt-4">
        <h2 className="text-xs font-bold uppercase tracking-[0.1em] text-muted">Supersede</h2>
        <p className="mt-2 text-caption text-muted">
          Superseded documents are retained in the vault. This action is irreversible.
        </p>
        <Button
          variant="ghost"
          onClick={() => { setOpen(true); setDone(null); setPendingMoc(null); setError(null); }}
          className="mt-3 text-caption"
        >
          Supersede document
        </Button>
      </section>

      {open && (
        <Modal title="Supersede document" onClose={close}>
          {pendingMoc ? (
            <div className="space-y-3" role="status">
              <p className="text-body text-ink">
                Awaiting MoC approval. <span className="font-semibold text-ink">{documentId}</span> is
                still current; it is not superseded yet.
              </p>
              <p className="text-caption text-muted">
                The replacement <span className="font-semibold text-ink">{pendingMoc.newId}</span> is
                stored in the vault. Change request{" "}
                <span className="font-semibold text-ink">{pendingMoc.mocId ?? "pending"}</span> must be approved{" "}
                {pendingMoc.mocId && (
                  <>
                    on{" "}
                    <Link href={`/governance/moc/${encodeURIComponent(pendingMoc.mocId)}`} className="text-link hover:underline">
                      the MoC page
                    </Link>{" "}
                  </>
                )}
                by an engineer or admin who neither asked for it nor uploaded the replacement. After approval, repeat this supersede with the same replacement to apply it.
              </p>
              <Button variant="cancel" onClick={() => setOpen(false)}>Close</Button>
            </div>
          ) : done ? (
            <div className="space-y-3">
              <p className="text-body text-ink">
                Document <span className="font-semibold text-ink">{documentId}</span> superseded.
                New document: <span className="font-semibold text-ink">{done}</span>.
              </p>
              <p className="text-caption text-muted">
                The blast-radius panel below now shows downstream items flagged for review.
                If any affected edge has authority ≤ 3, an MoC item may have been auto-created.
              </p>
              <Button variant="cancel" onClick={() => setOpen(false)}>Close</Button>
            </div>
          ) : (
            <form onSubmit={handleSubmit} className="space-y-4">
              <p className="text-caption text-muted">
                Upload the replacement document. The original is retained in the vault (immutability is
                non-negotiable). All downstream knowledge edges will be flagged for review.
              </p>

              <div className="space-y-3">
                <label className="flex flex-col gap-1">
                  <span className="text-label font-semibold uppercase tracking-[0.1em] text-muted">
                    Replacement file
                  </span>
                  <input
                    ref={fileRef}
                    onChange={() => setReplacementId(null)}
                    type="file"
                    required
                    accept={ACCEPTED_FILES}
                    className="text-caption text-muted file:mr-3 file:rounded-md file:border file:border-line file:bg-surface-2 file:px-2.5 file:py-1 file:text-label file:font-semibold file:text-ink"
                  />
                </label>

                <label className="flex flex-col gap-1">
                  <span className="text-label font-semibold uppercase tracking-[0.1em] text-muted">
                    Document type
                  </span>
                  <select
                    value={docType}
                    onChange={(e) => setDocType(e.target.value)}
                    className="h-9 rounded-lg border border-line bg-surface px-2 text-caption outline-none focus:border-accent"
                  >
                    {DOC_TYPES.map((t) => (
                      <option key={t} value={t}>{label(t)}</option>
                    ))}
                  </select>
                </label>

                <label className="flex flex-col gap-1">
                  <span className="text-label font-semibold uppercase tracking-[0.1em] text-muted">
                    Authority level
                  </span>
                  <select
                    value={level}
                    onChange={(e) => setAuthority(Number(e.target.value) as AuthorityLevel)}
                    className="h-9 rounded-lg border border-line bg-surface px-2 text-caption outline-none focus:border-accent"
                  >
                    {levels.map((l) => (
                      <option key={l} value={l}>L{l}</option>
                    ))}
                  </select>
                </label>
              </div>

              {error && (
                <p className="text-caption text-danger">{error}</p>
              )}

              <div className="flex justify-end gap-2 pt-1">
                <Button variant="cancel" type="button" onClick={close}>
                  Cancel
                </Button>
                <Button variant="primary" type="submit" disabled={!!busy}>
                  {busy ? `${busy}…` : "Confirm supersede"}
                </Button>
              </div>
            </form>
          )}
        </Modal>
      )}
    </>
  );
}
