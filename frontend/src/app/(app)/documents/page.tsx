// Vault document list: every ingested source, active or superseded.
import { redirect } from "next/navigation";
import { Suspense } from "react";
import { getDocuments, isForbidden } from "@/lib/api";
import { ButtonLink, EmptyState, PageHeader, Pager } from "@/components/ui";
import { DocumentsTable } from "./_components/documents-table";
import { IngestDocumentAction } from "./_components/ingest-action";

// 25, like every other table: 100 rows ran the page to about 6,000 px.
const PAGE_SIZE = 25;
const STATES = new Set(["active", "superseded"]);

export default async function DocumentsPage({ searchParams }: { searchParams: Promise<{ page?: string; state?: string }> }) {
  const sp = await searchParams;
  const requested = Math.floor(Number(sp.page));
  const page = Number.isFinite(requested) && requested >= 1 ? requested : 1;
  const state = sp.state && STATES.has(sp.state) ? sp.state : undefined;
  // Whole-vault counts and the page in view, in parallel (they used to run one after the other).
  const [res, activeRes, supersededRes, allRes] = await Promise.all([
    getDocuments({ limit: PAGE_SIZE, offset: (page - 1) * PAGE_SIZE, status: state }).catch((e) => { if (isForbidden(e)) return null; throw e; }),
    getDocuments({ limit: 1, status: "active" }).catch(() => null),
    getDocuments({ limit: 1, status: "superseded" }).catch(() => null),
    state ? getDocuments({ limit: 1 }).catch(() => null) : Promise.resolve(null),
  ]);
  if (!res) return null;
  const { data } = res;
  const items = data.items ?? [];
  const total = data.total ?? items.length;
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const stateQs = state ? `&state=${state}` : "";
  // Past the last page: go to the last real one instead of an empty screen.
  if (page > pages) redirect(`/documents?page=${pages}${stateQs}`);
  const vaultTotal = state ? (allRes?.data.total ?? total) : total;
  const activeCount = activeRes?.data.total ?? items.filter((d) => d.status === "active").length;
  // Counted, not total minus active: disputed and archived are neither.
  const supersededCount = supersededRes?.data.total ?? items.filter((d) => d.status === "superseded").length;

  return (
    <div data-testid="documents-workspace" className="mx-auto max-w-[1400px]">
      <PageHeader
        title="Documents"
        info="The vault of every manual, bulletin, procedure, report and permit the system has read, each stored byte for byte with its authority level. Open one to see what was extracted from it, what relies on it, and its supersede history."
        actions={
          <>
            <ButtonLink href="/documents/compare">Compare</ButtonLink>
            <IngestDocumentAction />
          </>
        }
      />

      {/* The counts live on the filter tabs below; a pill strip above them repeated the same three numbers. */}

      {/* Only an empty vault is "no documents". An empty filter keeps its tabs and says so, instead of
          calling a 497-document vault empty and offering to ingest. */}
      {vaultTotal === 0 ? (
        <div className="mt-4">
          <EmptyState message="No documents ingested" action={{ label: "Ingest a document", href: "/documents/ingest" }} />
        </div>
      ) : (
        <>
          <Suspense>
            <DocumentsTable items={items} counts={{ all: vaultTotal, active: activeCount, superseded: supersededCount }} />
          </Suspense>
          {pages > 1 && (
            <Pager
              label="Document pages"
              start={(page - 1) * PAGE_SIZE + 1}
              end={Math.min(page * PAGE_SIZE, total)}
              total={total}
              prev={page > 1 ? `/documents?page=${page - 1}${stateQs}` : null}
              next={page < pages ? `/documents?page=${page + 1}${stateQs}` : null}
            />
          )}
        </>
      )}

      {!!data.excluded_test_documents && (
        <p className="mt-4 border border-line bg-surface px-4 py-3 text-caption text-muted">
          {data.excluded_test_documents} automated test document{data.excluded_test_documents === 1 ? " is" : "s are"} hidden here (never deleted).
        </p>
      )}
    </div>
  );
}
