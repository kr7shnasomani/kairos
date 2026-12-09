"use client";

import { useState } from "react";
import { getArtifactUrl } from "@/lib/api";
import { routeAllowed, useRole } from "./use-role";

/** `vault_url` is Supabase's `/object/authenticated/` endpoint: a plain <a> click cannot send
 *  the Authorization header it requires, so the browser gets a 400 error page. Fetch a
 *  short-lived signed URL instead (the token rides in the query string) and open that.
 *  The one control for every "open the stored file" action: the Copilot sources, brief evidence,
 *  `EvidenceLineage`, the document registry's Download and the document page's Open artifact.
 *  Hidden from a role that cannot open documents (a field worker): the API refuses it the signed
 *  URL, so the link could only ever show "Retry". */
export function ViewFileLink({
  documentId,
  label = "View file ↗",
  accessibleName,
  download = false,
  // Link blue, like document links elsewhere (accent orange read as the id chips beside it), and
  // 44 px tall on touch screens.
  className = "inline-flex min-h-11 items-center text-label text-link underline hover:no-underline disabled:opacity-60 sm:min-h-0",
}: {
  documentId: string;
  label?: string;
  /** Names the document for screen readers when the visible label is generic ("Download"). */
  accessibleName?: string;
  /** Always download. Otherwise a PDF or image opens in the tab and anything else downloads. */
  download?: boolean;
  className?: string;
}) {
  const [status, setStatus] = useState<"idle" | "loading" | "error">("idle");
  const role = useRole();
  if (!role || !routeAllowed("/documents", role)) return null;
  return (
    <button
      type="button"
      disabled={status === "loading"}
      aria-label={accessibleName}
      onClick={async (event) => {
        // Inside a clickable table row this must not also open the row.
        event.stopPropagation();
        // Open the tab now, inside the click: Safari and iOS block a window.open that runs only
        // after an await. The signed URL is filled in once it arrives.
        const tab = window.open("about:blank", "_blank");
        setStatus("loading");
        const url = await getArtifactUrl(documentId, !download);
        if (url && tab) {
          tab.opener = null;
          tab.location.href = url;
          setStatus("idle");
        } else if (url) {
          window.open(url, "_blank", "noopener,noreferrer");
          setStatus("idle");
        } else {
          tab?.close();
          setStatus("error");
        }
      }}
      className={className}
    >
      {status === "loading" ? "Opening…" : status === "error" ? "Retry" : label}
    </button>
  );
}
