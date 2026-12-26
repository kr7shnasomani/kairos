import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { VaultDocument } from "@/lib/types";
import DocumentsPage from "./page";

const mocks = vi.hoisted(() => ({
  getDocuments: vi.fn(),
  params: "",
}));

vi.mock("@/lib/api", () => ({
  getDocuments: mocks.getDocuments,
  getArtifactLink: vi.fn(),
  getToken: () => null,
}));
// View file is offered only to roles that can open documents; the registry's own roles all can.
vi.mock("@/components/use-role", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/components/use-role")>()),
  useRole: () => "engineer",
}));
// One object, as Next gives: a new one each render would run the page's effect again.
const router = vi.hoisted(() => ({ push: vi.fn(), replace: vi.fn() }));
vi.mock("next/navigation", () => ({
  useRouter: () => router,
  usePathname: () => "/documents",
  useSearchParams: () => new URLSearchParams(mocks.params),
}));

function doc(i: number, over: Partial<VaultDocument> = {}): VaultDocument {
  return {
    document_id: `DOC-${i}`, file_name: `file-${i}.pdf`, document_type: "oem_manual",
    authority_level: 2, source_system: "manual_upload", vault_url: null, status: "active",
    ingested_at: "2026-07-12T10:00:00Z", ingested_by: "admin", asset_links: [], ...over,
  };
}

/** The page in view is `items`; the count queries (limit 1, by status) answer with whole-vault totals. */
function respond(items: VaultDocument[], totals = { all: items.length, active: items.filter((d) => d.status === "active").length, superseded: items.filter((d) => d.status === "superseded").length }) {
  mocks.getDocuments.mockImplementation(async (opts: { status?: string; limit?: number } = {}) => {
    const total = opts.status === "active" ? totals.active : opts.status === "superseded" ? totals.superseded : totals.all;
    const page = opts.status ? items.filter((d) => d.status === opts.status) : items;
    return { data: { items: opts.limit === 1 ? page.slice(0, 1) : page, total, limit: opts.limit ?? 100, offset: 0 }, source: "live" };
  });
}

/** The page at an address, once its read has answered. */
async function open(params = "") {
  mocks.params = params;
  render(<DocumentsPage />);
  await screen.findByTestId("documents-workspace");
}

describe("DocumentsPage", () => {
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it("renders the server page under one pager, with no second pager inside the table", async () => {
    respond(Array.from({ length: 25 }, (_, i) => doc(i)), { all: 10_000, active: 10_000, superseded: 0 });

    await open();

    expect(document.querySelectorAll("tbody tr").length).toBe(25);
    expect(screen.getAllByText(/^Showing/)).toHaveLength(1);
    expect(screen.getByText("Showing 1–25 of 10,000")).toBeInTheDocument();
  });

  it("counts the whole vault in the tabs, filters on the server, and links each document", async () => {
    respond([doc(1, { asset_links: ["P-101", "P-102"] }), doc(2, { status: "superseded", file_name: "old.pdf" })], { all: 497, active: 480, superseded: 17 });

    await open();

    // One set of counts, on the tabs (a pill strip above them repeated the same three numbers).
    expect(screen.getByRole("button", { name: /^All\s*497$/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^Active\s*480$/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^Superseded\s*17$/ })).toBeInTheDocument();
    expect(screen.queryByTestId("documents-summary")).not.toBeInTheDocument();
    expect(screen.getByText("2 linked assets")).toBeInTheDocument();
    expect(await screen.findByRole("link", { name: "Ingest document" })).toHaveAttribute("href", "/documents/ingest");

    fireEvent.click(screen.getByRole("button", { name: /Superseded/ }));
    expect(router.push).toHaveBeenCalledWith("/documents?state=superseded");

    // The file name is a real link, reachable by keyboard; the row click stays as a convenience.
    expect(screen.getByRole("link", { name: "old.pdf" })).toHaveAttribute("href", "/documents/DOC-2");
    fireEvent.click(screen.getByText("DOC-2").closest("tr")!);
    expect(router.push).toHaveBeenCalledWith("/documents/DOC-2");
  });

  it("shows the tailored empty state with an ingest CTA", async () => {
    respond([]);

    await open();

    expect(screen.getByText("No documents ingested")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Ingest a document" })).toHaveAttribute("href", "/documents/ingest");
  });

  it("renders document ids quietly, not in the brand accent", async () => {
    respond([doc(1)]);

    await open();

    expect(screen.getByText("DOC-1")).not.toHaveClass("text-accent");
    expect(screen.getByText("DOC-1")).toHaveClass("text-muted", "tabular");
  });

  // A signed URL through getArtifactLink(), never a link to the authenticated vault URL (400).
  it("gives each row a named download action that does not link straight to the vault URL", async () => {
    respond([doc(1, { vault_url: "https://vault.example/doc-1" })]);

    await open();

    expect(screen.getByRole("button", { name: "Download file-1.pdf" })).toBeInTheDocument();
    expect(document.querySelector('[href="https://vault.example/doc-1"]')).toBeNull();
  });

  it("omits the download action when there is no artifact", async () => {
    respond([doc(1, { vault_url: null })]);

    await open();

    expect(screen.queryByRole("button", { name: /download/i })).not.toBeInTheDocument();
  });

  it("shows the exact ingest timestamp", async () => {
    respond([doc(1)]);

    await open();

    expect(screen.getByText("2026-07-12 10:00:00 UTC")).toBeInTheDocument();
  });

  it("does not render the raw ingested_by UUID", async () => {
    respond([doc(1, { ingested_by: "123e4567-e89b-12d3-a456-426614174000" })]);

    await open();

    expect(screen.queryByText(/^[0-9a-f]{8}-/)).not.toBeInTheDocument();
  });

  it("pages the vault by query and keeps the counts on the whole vault", async () => {
    respond([doc(1)], { all: 70, active: 50, superseded: 20 });

    await open("page=2");

    expect(mocks.getDocuments).toHaveBeenCalledWith({ limit: 25, offset: 25, status: undefined });
    expect(screen.getByText("Showing 26–50 of 70")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Next" })).toHaveAttribute("href", "/documents?page=3");
    expect(screen.getByRole("link", { name: "Prev" })).toHaveAttribute("href", "/documents?page=1");
    expect(screen.getByRole("button", { name: /^All\s*70$/ })).toBeInTheDocument();
  });

  it("sends a page past the end to the last page instead of crashing", async () => {
    respond([], { all: 250, active: 250, superseded: 0 });

    mocks.params = "page=9999";
    render(<DocumentsPage />);
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/documents?page=10"));
    expect(screen.queryByTestId("documents-workspace")).not.toBeInTheDocument();
  });

  // A filter that matches nothing is not an empty vault: the tabs stay, with no ingest prompt.
  it("keeps the tabs on an empty filter result instead of calling the vault empty", async () => {
    respond([], { all: 497, active: 497, superseded: 0 });

    await open("state=superseded");

    expect(screen.getByRole("button", { name: /^Superseded\s*0$/ })).toBeInTheDocument();
    expect(screen.getByText("No documents match this filter.")).toBeInTheDocument();
    expect(screen.queryByText("No documents ingested")).not.toBeInTheDocument();
  });
});
