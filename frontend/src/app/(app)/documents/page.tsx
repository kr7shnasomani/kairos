"use client";

// Vault document list: every ingested source, active or superseded.
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect } from "react";
import { getDocuments } from "@/lib/api";
import { shownOrThrow, useFetch } from "@/lib/use-fetch";
import { RouteSkeleton } from "@/components/route-skeleton";
import { ButtonLink, EmptyState, PageHeader, Pager } from "@/components/ui";
import { DocumentsTable } from "./_components/documents-table";
import { IngestDocumentAction } from "./_components/ingest-action";

// 25, like every other table: 100 rows ran the page to about 6,000 px.
const PAGE_SIZE = 25;
const STATES = new Set(["active", "superseded"]);

async function loadVault(page: number, state?: string) {
  // Whole-vault counts and the page in view, in parallel.
  const [res, active, superseded, all] = await Promise.all([
    getDocuments({ limit: PAGE_SIZE, offset: (page - 1) * PAGE_SIZE, status: state }),
    getDocuments({ limit: 1, status: "active" }).catch(() => null),
    getDocuments({ limit: 1, status: "superseded" }).catch(() => null),
    state ? getDocuments({ limit: 1 }).catch(() => null) : null,
  ]);
  const { items = [], excluded_test_documents: hidden } = res.data;
  const total = res.data.total ?? items.length;
  return {
    data: {
      page, items, total, hidden,
      counts: {
        all: state ? (all?.data.total ?? total) : total,
        active: active?.data.total ?? items.filter((d) => d.status === "active").length,
        // Counted, not total minus active: disputed and archived are neither.
        superseded: superseded?.data.total ?? items.filter((d) => d.status === "superseded").length,
      },
    },
    source: "live" as const,
  };
}

export default function DocumentsPage() {
  // `useSearchParams` needs a Suspense boundary.
  return (
    <Suspense fallback={<RouteSkeleton />}>
      <Vault />
    </Suspense>
  );
}

function Vault() {
  const params = useSearchParams();
  const router = useRouter();
  const requested = Math.floor(Number(params.get("page")));
  const wanted = Number.isFinite(requested) && requested >= 1 ? requested : 1;
  const stateParam = params.get("state");
  const state = stateParam && STATES.has(stateParam) ? stateParam : undefined;
  const vault = shownOrThrow(useFetch(() => loadVault(wanted, state), [wanted, state], "documents"));
  const pages = Math.max(1, Math.ceil((vault?.total ?? 0) / PAGE_SIZE));
  const stateQs = state ? `&state=${state}` : "";
  // Past the last page: go to the last real one instead of an empty screen.
  const pastEnd = !!vault && vault.page === wanted && wanted > pages;
  useEffect(() => {
    if (pastEnd) router.replace(`/documents?page=${pages}${stateQs}`);
  }, [pastEnd, pages, stateQs, router]);
  if (!vault || pastEnd) return <RouteSkeleton />;
  const { page, items, total, counts, hidden } = vault;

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
      {counts.all === 0 ? (
        <div className="mt-4">
          <EmptyState message="No documents ingested" action={{ label: "Ingest a document", href: "/documents/ingest" }} />
        </div>
      ) : (
        <>
          <DocumentsTable items={items} counts={counts} />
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

      {!!hidden && (
        <p className="mt-4 border border-line bg-surface px-4 py-3 text-caption text-muted">
          {hidden} automated test document{hidden === 1 ? " is" : "s are"} hidden here (never deleted).
        </p>
      )}
    </div>
  );
}
