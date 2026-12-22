"use client";

// What extraction wrote for this document: entities linked into the graph, plus the
// low-confidence ones held in quarantine instead.
import Link from "next/link";
import { Button, StatusBadge } from "@/components/ui";
import { getDocumentExtraction } from "@/lib/api";
import { useFetch } from "@/lib/use-fetch";
import { Skeleton } from "@/components/skeleton";

const TYPE_LABEL: Record<string, string> = {
  asset_tag: "Asset",
  person: "Person",
  organisation: "Organisation",
  topology_element: "Topology element",
};

export function ExtractionPanel({ documentId }: { documentId: string }) {
  const state = useFetch(() => getDocumentExtraction(documentId), [documentId]);

  return (
    <section data-testid="document-extraction">
      <h2 className="text-xs font-bold uppercase tracking-[0.1em] text-muted">Extraction</h2>
      <div className={`mt-2.5 rounded-xl border border-line bg-surface ${state.status === "error" ? "px-4 py-3" : "p-4"}`}>
        {state.status === "loading" && <div className="space-y-3" aria-hidden="true"><Skeleton className="h-3 w-1/3" /><Skeleton className="h-3 w-full" /><Skeleton className="h-3 w-5/6" /></div>}
        {state.status === "error" && (
          <div className="flex flex-wrap items-center justify-between gap-2 text-caption">
            {/* A network failure reads "Failed to fetch"; only a server reason is worth showing. */}
            <span className="text-muted">Couldn&apos;t load extraction results.{state.error instanceof TypeError ? "" : ` ${state.error.message}`}</span>
            <Button onClick={state.retry}>Retry</Button>
          </div>
        )}
        {state.status === "live" && (() => {
          const x = state.data;
          const pending = x.review_items.filter((r) => r.review_status === "pending").length;
          return (
            <>
              <div className="flex flex-wrap items-center gap-2 text-caption text-muted">
                <StatusBadge tone="info">{x.extraction_path === "ocr" ? "Read from image (OCR)" : x.extraction_path === "pdf" ? "PDF, text layer or OCR" : "Native text"}</StatusBadge>
                <span className="tabular">{x.entities.length} entities, {x.graph_edges_created} graph edges written at extraction</span>
              </div>
              {x.characters_read != null && x.characters_total != null && x.characters_read < x.characters_total && (
                <p data-testid="read-in-part" className="mt-3 text-caption text-muted">
                  <span className="font-semibold text-caution-ink">Read in part.</span> Names and equipment tags were looked for in the first {x.characters_read.toLocaleString("en-GB")} of {x.characters_total.toLocaleString("en-GB")} characters. Search and the Copilot use the whole text.
                </p>
              )}
              {x.entities.length === 0 ? (
                <p className="mt-3 text-caption text-muted">Extraction found no entities in this document.</p>
              ) : (
                <div className="mt-3 overflow-x-auto">
                  <table className="w-full text-left text-caption">
                    <thead className="text-label uppercase tracking-[0.08em] text-muted">
                      {/* Type hides on a phone so the table fits a 316 px card without cutting the status. */}
                      <tr><th className="hidden py-1.5 pr-3 font-semibold sm:table-cell">Type</th><th className="py-1.5 pr-3 font-semibold">Value</th><th className="py-1.5 pr-3 text-right font-semibold"><span className="sm:hidden">Conf.</span><span className="hidden sm:inline">Confidence</span></th><th className="py-1.5 font-semibold">Status</th></tr>
                    </thead>
                    <tbody className="divide-y divide-line">
                      {x.entities.map((e) => (
                        <tr key={`${e.entity_type}-${e.value}`}>
                          <td className="hidden py-2 pr-3 text-muted sm:table-cell">{TYPE_LABEL[e.entity_type] ?? e.entity_type.replace(/_/g, " ")}</td>
                          <td className="py-2 pr-3 font-medium text-ink">
                            {e.linked_asset_id ? <Link href={`/assets/${encodeURIComponent(e.linked_asset_id)}`} className="tabular text-link hover:underline">{e.value}</Link> : e.value}
                          </td>
                          <td className="tabular py-2 pr-3 text-right">{Math.round(e.confidence * 100)}%</td>
                          <td className="whitespace-nowrap py-2"><StatusBadge tone={e.requires_review ? "caution" : "verified"}>{e.requires_review ? "Unverified" : "Verified"}</StatusBadge></td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
              {x.review_items.length > 0 && (
                <div className="mt-4 border-t border-line pt-3 text-caption">
                  <p className="font-semibold text-ink">Held in quarantine ({x.review_items.length}{pending ? `, ${pending} pending` : ""})</p>
                  <ul className="mt-1.5 space-y-1 text-muted">
                    {x.review_items.slice(0, 5).map((r) => <li key={r.item_id}>{r.content}</li>)}
                  </ul>
                  <Link href="/governance/quarantine" className="mt-2 inline-flex min-h-11 items-center font-semibold text-link hover:underline sm:min-h-0">Review in quarantine →</Link>
                </div>
              )}
            </>
          );
        })()}
      </div>
    </section>
  );
}
