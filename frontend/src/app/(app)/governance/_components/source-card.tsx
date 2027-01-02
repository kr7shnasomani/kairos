import Link from "next/link";
import { AuthorityBadge } from "@/components/ui";
import type { AuthorityLevel, ConflictSource } from "@/lib/types";
import { capitalize } from "@/lib/utils";

const SHOWN = 5;

/** One side of a conflict or MoC: the value it asserts, its authority, and the document it came from.
 *  Shared by the conflict and MoC detail pages so the same source reads the same way on both. */
export function SourceCard({ label, source, authority }: { label: string; source: ConflictSource; authority?: number | null }) {
  const level = (authority ?? source.authority_level) as AuthorityLevel | undefined;
  const confidence = typeof source.confidence === "number" ? source.confidence : null;
  const fileName = typeof source.file_name === "string" ? source.file_name : null;
  const provenance = typeof source.source === "string" ? source.source : typeof source.origin === "string" ? capitalize(source.origin) : null;
  return (
    <div className="flex min-w-0 flex-col gap-2 p-4 sm:px-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="text-micro font-semibold uppercase tracking-[0.1em] text-muted">{label}</span>
        {typeof level === "number" && <AuthorityBadge level={level} />}
      </div>
      {source.value != null && <p className="tabular text-title font-semibold text-ink">{String(source.value)}</p>}
      {typeof source.quote === "string" && <p className="text-caption text-pretty text-ink [overflow-wrap:anywhere]">{source.quote}</p>}
      {provenance && <p className="text-caption text-muted">{provenance}</p>}
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 pt-2 text-caption">
        {source.document_id
          ? <Link href={`/documents/${encodeURIComponent(source.document_id)}`} className="break-all font-semibold text-link hover:underline">{fileName ?? source.document_id}</Link>
          : <span className="text-muted">No source document recorded</span>}
        {confidence !== null && <span className="tabular text-muted">Confidence {Math.round(confidence * 100)}%</span>}
      </div>
      {!!source.also?.length && (
        <p className="text-caption text-muted">
          Also stated by{" "}
          {source.also.slice(0, SHOWN).map((d, i) => (
            <span key={d.document_id}>
              {i > 0 && ", "}
              <Link href={`/documents/${encodeURIComponent(d.document_id)}`} className="break-all text-link hover:underline">{d.file_name}</Link>
            </span>
          ))}
          {source.also.length > SHOWN && ` and ${source.also.length - SHOWN} more`}
        </p>
      )}
    </div>
  );
}
