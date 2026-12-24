"use client";

import Link from "next/link";
import { useState } from "react";
import { createPortal } from "react-dom";
import { getArtifactLink } from "@/lib/api";
import { routeAllowed, useRole } from "./use-role";
import { LinkArrow } from "@/components/icon";
import { Modal } from "@/components/ui";
import { isFieldNote } from "@/lib/utils";

type ArtifactLink = NonNullable<Awaited<ReturnType<typeof getArtifactLink>>>;

const LINK = "inline-flex min-h-11 items-center text-label text-link hover:underline aria-disabled:opacity-60 sm:min-h-0";

/** `vault_url` says where the private file is kept, which a plain <a> click cannot open. Fetch a
 *  short-lived signed URL instead (the token rides in the query string): a PDF, image or text file
 *  is shown in a window over the page, and Download saves it.
 *  The one control for every "open the stored file" action: the Copilot sources, brief evidence,
 *  `EvidenceLineage`, the document registry's Download and the document page's Open artifact.
 *  Hidden from a role that cannot open documents (a field worker): the API refuses it the signed
 *  URL, so the link could only ever show "Retry". */
export function ViewFileLink({
  documentId,
  label = "View file",
  accessibleName,
  download = false,
  // Link blue, like document links elsewhere (accent orange read as the id chips beside it), and
  // 44 px tall on touch screens.
  className = LINK,
}: {
  documentId: string;
  label?: string;
  /** Names the document for screen readers when the visible label is generic ("Download"). */
  accessibleName?: string;
  /** Save the file instead of showing it. */
  download?: boolean;
  className?: string;
}) {
  const [status, setStatus] = useState<"idle" | "loading" | "error">("idle");
  const [preview, setPreview] = useState<{ file: ArtifactLink; host: Element } | null>(null);
  const role = useRole();
  if (!role || !routeAllowed("/documents", role)) return null;
  // An approved field note has words but no stored file: its page shows them.
  if (isFieldNote(documentId)) {
    return <Link href={`/documents/${encodeURIComponent(documentId)}`} aria-label={accessibleName} className={className}>Read note</Link>;
  }
  async function show(host: Element) {
    setStatus("loading");
    const file = await getArtifactLink(documentId, true);
    if (file) setPreview({ file, host });
    setStatus(file ? "idle" : "error");
  }

  async function save() {
    // Open the tab now, inside the click: Safari and iOS block a window.open that runs only
    // after an await. The signed URL is filled in once it arrives.
    const tab = window.open("about:blank", "_blank");
    setStatus("loading");
    const file = await getArtifactLink(documentId);
    if (file && tab) {
      tab.opener = null;
      tab.location.href = file.url;
    } else if (file) {
      window.open(file.url, "_blank", "noopener,noreferrer");
    } else {
      tab?.close();
    }
    setStatus(file ? "idle" : "error");
  }

  return (
    // Inside a clickable table row, neither the link nor its window may also open the row.
    <span className="contents" onClick={(event) => event.stopPropagation()}>
      <button
        type="button"
        // Not `disabled`, which drops the keyboard focus the window must give back when it closes.
        aria-disabled={status === "loading"}
        aria-label={accessibleName}
        onClick={(event) => {
          if (status === "loading") return;
          if (download) save();
          else show(event.currentTarget.closest(".app-scale") ?? document.body);
        }}
        className={className}
      >
        {status === "loading" ? "Opening…" : status === "error" ? "Retry" : label}
      </button>
      {/* Moved out of the page: a container-query ancestor would trap a fixed window inside itself. */}
      {preview && createPortal(
        <Modal wide title={preview.file.name} onClose={() => setPreview(null)}>
          <FileView file={preview.file} />
          <div className="mt-4 flex flex-wrap items-center gap-x-5">
            {preview.file.shownAs && (
              <a href={preview.file.url} target="_blank" rel="noopener noreferrer" className={LINK}>
                Open in new tab<LinkArrow out />
              </a>
            )}
            <ViewFileLink documentId={documentId} label="Download" download />
          </div>
        </Modal>,
        preview.host,
      )}
    </span>
  );
}

function FileView({ file }: { file: ArtifactLink }) {
  const [failed, setFailed] = useState(false);
  if (!file.shownAs || failed) {
    return (
      <p className="border border-line bg-surface-2 p-6 text-body text-muted">
        {failed ? "This image could not be shown." : "This type of file cannot be shown here."} Download it to open it on your device.
      </p>
    );
  }
  if (file.shownAs.startsWith("image/")) {
    // eslint-disable-next-line @next/next/no-img-element -- a private link that lasts an hour, nothing to optimise
    return <img src={file.url} alt={file.name} onError={() => setFailed(true)} className="mx-auto max-h-[72dvh] max-w-full border border-line" />;
  }
  // White in both themes: the browser draws the file as black text on nothing. `navpanes=0` starts
  // a PDF without the strip of page thumbnails.
  return <iframe src={`${file.url}#navpanes=0`} title={file.name} className="h-[72dvh] w-full border border-line bg-white scheme-light" />;
}
