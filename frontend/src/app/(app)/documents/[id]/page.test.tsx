import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { getDocument, getDocumentStatus, getOldValues } from "@/lib/api";
import DocumentDetailPage from "./page";

vi.mock("next/navigation", () => ({ notFound: () => { throw new Error("NEXT_NOT_FOUND"); } }));

vi.mock("@/lib/api", () => ({
  isForbidden: () => false,
  isNotFound: (e: unknown) => e instanceof Error && e.message.endsWith("HTTP 404"),
  getDocumentStatus: vi.fn().mockResolvedValue({
    data: { document_id: "DOC-1", stage: "complete", updated_at: "2026-07-15T08:00:00Z", details: null },
    source: "live",
  }),
  getOldValues: vi.fn().mockResolvedValue({ data: [], source: "live" }),
  getDocument: vi.fn().mockResolvedValue({
    data: {
      document_id: "DOC-1", file_name: "P-101 inspection.pdf", document_type: "inspection_report",
      authority_level: 2, source_system: "SAP PM", vault_url: null, status: "active",
      ingested_at: "2026-07-15T08:00:00Z", ingested_by: "engineer@kairos.test",
      file_size_bytes: 2048, mime_type: "application/pdf", sha256_hash: "abc123",
      version_chain: null, asset_links: ["P-101"],
    },
    source: "api",
  }),
}));

vi.mock("./extraction-panel", () => ({ ExtractionPanel: () => <div>Extraction</div> }));
vi.mock("./ocr-review-actions", () => ({ OcrReviewActions: () => <div>Review actions</div> }));
vi.mock("./redacted-export", () => ({ RedactedExport: () => <div>Redacted export</div> }));
vi.mock("@/components/use-role", () => ({ useRole: () => "engineer", routeAllowed: () => true }));
vi.mock("@/components/demo-fence", () => ({ DemoFence: ({ children }: { children: React.ReactNode }) => <>{children}</> }));
vi.mock("./extract-form-action", () => ({ ExtractFormAction: () => <button>Read form fields</button> }));
vi.mock("@/components/lazy", () => ({
  BlastRadiusPanel: () => <div>Blast radius</div>,
  SupersedeAction: () => <button>Supersede</button>,
}));

describe("DocumentDetailPage", () => {
  afterEach(cleanup);

  it("presents an immutable document case file with responsive context", async () => {
    render(await DocumentDetailPage({ params: Promise.resolve({ id: "DOC-1" }) }));

    expect(screen.getByTestId("document-detail-workspace")).toHaveClass("max-w-[1400px]");
    expect(screen.getByTestId("document-detail-summary")).toHaveClass("sm:grid-cols-2", "xl:grid-cols-4");
    expect(screen.getByTestId("document-detail-layout")).toHaveClass("lg:grid-cols-[minmax(0,1fr)_320px]");
    expect(screen.getByTestId("document-evidence")).toHaveTextContent("Provenance");
    expect(screen.getByTestId("document-context")).toHaveClass("lg:sticky");
    expect(screen.getByTestId("document-context")).toHaveTextContent("Linked assets");
    expect(screen.queryByTestId("ocr-review-held")).not.toBeInTheDocument();
  });

  it("says it needs review while it gives a replaced value, once for all the equipment", async () => {
    const value = { parameter: "MAX_OPERATING_PRESSURE", old_value: "18.5 bar", new_value: "16.2 bar", decided: true, quote: "Maximum operating pressure 18.5 bar" };
    vi.mocked(getOldValues).mockResolvedValueOnce({
      data: ["HE-301", "HE-302"].map((asset_id) => ({ ...value, asset_id, conflict_id: `c-${asset_id}` })), source: "live",
    });
    render(await DocumentDetailPage({ params: Promise.resolve({ id: "DOC-1" }) }));
    const notice = screen.getByTestId("old-values");
    expect(notice).toHaveTextContent("Max operating pressure 18.5 bar was replaced by 16.2 bar on HE-301 and HE-302.");
    expect(screen.getAllByText(/This document says/)).toHaveLength(1);
    expect(screen.getByRole("link", { name: "HE-302" })).toHaveAttribute("href", "/governance/conflicts/c-HE-302");
  });

  it("says that a reviewer refused a value, and links the equipment", async () => {
    vi.mocked(getOldValues).mockResolvedValueOnce({
      data: [{ conflict_id: null, asset_id: "HE-301", parameter: "MAX_OPERATING_PRESSURE", old_value: "88.8 bar", new_value: "16.2 bar", decided: true, refused: true, quote: "88.8 bar" }], source: "live",
    });
    render(await DocumentDetailPage({ params: Promise.resolve({ id: "DOC-1" }) }));
    expect(screen.getByTestId("old-values")).toHaveTextContent("Max operating pressure 88.8 bar was marked as wrong by a reviewer on HE-301. 16.2 bar applies.");
    expect(screen.getByRole("link", { name: "HE-301" })).toHaveAttribute("href", "/assets/HE-301");
  });

  it("never reads a failed check as nothing found", async () => {
    vi.mocked(getOldValues).mockRejectedValueOnce(new Error("HTTP 500"));
    render(await DocumentDetailPage({ params: Promise.resolve({ id: "DOC-1" }) }));
    expect(screen.getByTestId("old-values-unchecked")).toBeInTheDocument();
  });

  it("says plainly when the OCR gate held the document for review", async () => {
    vi.mocked(getDocumentStatus).mockResolvedValueOnce({
      data: {
        document_id: "DOC-1", stage: "review_required", updated_at: "2026-07-15T08:00:00Z",
        details: "OCR span-confidence gate: 4 span(s) below 0.7 (min=0.253, overall=0.719)",
      },
      source: "live",
    });
    render(await DocumentDetailPage({ params: Promise.resolve({ id: "DOC-1" }) }));

    const held = screen.getByTestId("ocr-review-held");
    expect(held).toHaveTextContent("Held for OCR review");
    expect(held).toHaveTextContent("4 span(s) below 0.7");
    expect(held).toHaveTextContent("has not been indexed or linked");
  });

  it("shows an approved field note as its words and who stands behind them, with no file actions", async () => {
    vi.mocked(getDocument).mockResolvedValueOnce({
      data: {
        document_id: "PROMOTED-1", file_name: "Voice note on EQ-101, 2026-12-03", document_type: "field_observation",
        authority_level: 4, source_system: "voice_note", vault_url: null, status: "active",
        ingested_at: "2026-12-04T09:00:00Z", ingested_by: "u-1", ingested_by_name: "Asha", asset_links: ["EQ-101"],
        field_note: { text: "The seal weeps.", recorded_at: "2026-12-03T21:10:00Z", approved_at: "2026-12-05T08:00:00Z", approved_by: "Ravi", work_order_id: null },
      },
      source: "live",
    });
    render(await DocumentDetailPage({ params: Promise.resolve({ id: "PROMOTED-1" }) }));
    expect(screen.getByRole("heading", { name: "Voice note on EQ-101, 2026-12-03" })).toBeInTheDocument();
    for (const said of ["The seal weeps.", "Asha", "Ravi"]) expect(screen.getByText(said)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Supersede" })).not.toBeInTheDocument();
  });

  it("lists what came of each file attached to an email, and links a file back to its email", async () => {
    const { data } = await getDocument("DOC-1");
    vi.mocked(getDocument).mockResolvedValueOnce({
      data: { ...data!, attached_to: "DOC-MAIL", attachments: [
        { name: "seal.pdf", document_id: "DOC-A", skipped: null },
        { name: "tool.exe", document_id: null, skipped: "this type of file is not read" },
      ] },
      source: "live",
    });
    render(await DocumentDetailPage({ params: Promise.resolve({ id: "DOC-1" }) }));
    expect(screen.getByRole("link", { name: "DOC-A" })).toHaveAttribute("href", "/documents/DOC-A");
    expect(screen.getByText("Not read: this type of file is not read.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Email DOC-MAIL" })).toHaveAttribute("href", "/documents/DOC-MAIL");
  });

  it("labels a real plant's public record and links the original it came from", async () => {
    const { data } = await getDocument("DOC-1");
    const source = { title: "Final report", publisher: "CSB", source_url: "https://example.org/r", licence: "Public domain" };
    vi.mocked(getDocument).mockResolvedValueOnce({ data: { ...data!, access_tags: { source } }, source: "live" });
    render(await DocumentDetailPage({ params: Promise.resolve({ id: "DOC-1" }) }));
    expect(screen.getByText("Real public record")).toBeInTheDocument();
    expect(screen.getByText("CSB. Licence: Public domain")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open the original" })).toHaveAttribute("href", "https://example.org/r");
    expect(screen.queryByRole("button", { name: /supersede|extract/i })).toBeNull(); // the API refuses both
  });

  it("sends an unknown document id to the not-found page instead of the error screen", async () => {
    vi.mocked(getDocument).mockRejectedValueOnce(new Error("/documents/DOC-GONE → HTTP 404"));
    await expect(DocumentDetailPage({ params: Promise.resolve({ id: "DOC-GONE" }) })).rejects.toThrow("NEXT_NOT_FOUND");
  });

  // `version_chain` points from the new version to the old one; the page read it the other way round,
  // so the new version showed as superseded and the old one never said what replaced it.
  it.each([
    ["DOC-NEW", { status: "active", version_chain: "DOC-OLD" }, { status: "superseded" }],
    ["DOC-OLD", { status: "superseded", superseded_by: "DOC-NEW" }, { status: "active", version_chain: "DOC-OLD" }],
  ])("puts the old version first when opened from %s", async (id, own, other) => {
    const { data } = await getDocument("DOC-1");
    vi.mocked(getDocument).mockImplementation(async (asked) => ({
      data: { ...data!, ...(asked === id ? own : other), document_id: asked } as NonNullable<typeof data>, source: "live",
    }));
    render(await DocumentDetailPage({ params: Promise.resolve({ id }) }));

    const chain = screen.getByRole("heading", { name: "Version chain" }).closest("section")!;
    expect(chain.textContent).toMatch(/DOC-OLD.*Superseded.*DOC-NEW.*Active/);
    expect(screen.queryAllByText(/^Superseded by/)).toHaveLength(id === "DOC-OLD" ? 1 : 0);
  });
});
