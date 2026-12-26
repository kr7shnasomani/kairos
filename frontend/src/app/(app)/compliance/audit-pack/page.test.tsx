import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { AuditPackClause } from "@/lib/types";
import { urlState } from "@/test/url-state";
import AuditPackPage from "./page";

const mocks = vi.hoisted(() => ({ getAuditPack: vi.fn() }));

vi.mock("@/lib/api", () => ({ getAuditPack: mocks.getAuditPack }));
vi.mock("next/navigation", async () => (await import("@/test/url-state")).urlState.navigation("/compliance/audit-pack"));

function clause(i: number, over: Partial<AuditPackClause> = {}): AuditPackClause {
  return {
    clause_id: `6.${i}`, requirement_text: `Requirement ${i}`, applies_to: "Rotating equipment",
    authority_level: 1, severity: "critical",
    evidence: [{ document_id: `DOC-${i}`, document_type: "procedure", confidence: 0.96, verification_status: "verified" }],
    verified_evidence_count: 1, applicable_assets: 1, assets_with_evidence: 1, assets_verified: 1,
    clearance_blocked: false, blocked_reason: null, ...over,
  };
}

function respond(clauses: AuditPackClause[]) {
  mocks.getAuditPack.mockResolvedValue({
    data: {
      framework: "OISD-117", clauses, total_clauses: clauses.length,
      total_evidence_docs: clauses.length, human_review_required: [],
      note: "Human sign-off required for all clearances.", status: "draft",
    },
    source: "live",
  });
}

describe("AuditPackPage", () => {
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
    urlState.set("");
  });

  it("paginates a 10k clause register to at most 25 rendered rows", async () => {
    respond(Array.from({ length: 10_000 }, (_, i) => clause(i)));

    render(<AuditPackPage />);

    await waitFor(() => expect(screen.getByText("PNGRB 2023 §6.0")).toBeInTheDocument());
    expect(document.querySelectorAll("tbody tr").length).toBeLessThanOrEqual(25);
    expect(screen.getByText(/Showing 1–25 of 10,000/)).toBeInTheDocument();
  });

  it("keeps evidence links, confidence, and clearance status per clause", async () => {
    respond([clause(4), clause(5, { clearance_blocked: true, evidence: [], verified_evidence_count: 0 })]);

    render(<AuditPackPage />);

    await waitFor(() => expect(screen.getByTestId("audit-pack-summary")).toHaveTextContent("Human review"));
    expect(screen.getByRole("link", { name: "DOC-4" })).toHaveAttribute("href", "/documents/DOC-4");
    expect(screen.getByText("96%")).toBeInTheDocument();
    expect(screen.getByText("Requires human review")).toBeInTheDocument();
    expect(screen.getByText("No supporting evidence")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Print / export PDF" })).toBeInTheDocument();
  });

  it("says no clauses are configured, without an ingest call to action", async () => {
    respond([]);

    render(<AuditPackPage />);

    await waitFor(() => expect(screen.getByText("No PNGRB 2023 clauses are configured.")).toBeInTheDocument());
    expect(screen.queryByRole("link", { name: "Ingest a document" })).not.toBeInTheDocument();
  });

  // Every applicable asset needs verified evidence; the page shows coverage and the reason.
  it("shows per-clause coverage and why a clause still needs review", async () => {
    respond([clause(1, {
      applicable_assets: 47, assets_with_evidence: 3, assets_verified: 0, verified_evidence_count: 0,
      clearance_blocked: true, blocked_reason: "44 of 47 applicable assets have no evidence.",
    })]);

    render(<AuditPackPage />);

    expect(await screen.findByText("0 of 47 assets verified")).toBeInTheDocument();
    expect(screen.getByText("44 of 47 applicable assets have no evidence.")).toBeInTheDocument();
    expect(screen.getByText("Requires human review")).toBeInTheDocument();
  });

  it("lists every evidence document on request, and keeps the framework in the URL", async () => {
    const docs = Array.from({ length: 9 }, (_, i) => ({ document_id: `DOC-E${i}`, title: `file-${i}.pdf`, document_type: "procedure", confidence: 0.95, verification_status: "unverified" }));
    respond([clause(1, { evidence: docs })]);

    render(<AuditPackPage />);
    await screen.findByText("file-0.pdf");
    // The rest are in the page (they print) but hidden until asked for.
    expect(screen.getByText("file-8.pdf").closest("ul")).toHaveClass("hidden", "print:block");
    fireEvent.click(screen.getByRole("button", { name: "Show all 9" }));
    expect(screen.getByText("file-8.pdf").closest("ul")).not.toHaveClass("hidden");

    fireEvent.click(screen.getByRole("button", { name: "ISO 45001" }));
    await waitFor(() => expect(mocks.getAuditPack).toHaveBeenLastCalledWith("ISO_45001"));
    expect(urlState.get()).toBe("framework=ISO_45001");
  });

  it("shows no counts or print action when the pack fails to load", async () => {
    mocks.getAuditPack.mockRejectedValue(new Error("boom"));

    render(<AuditPackPage />);

    expect(await screen.findByText("Could not assemble the audit pack.")).toBeInTheDocument();
    expect(screen.queryByTestId("audit-pack-summary")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Print / export PDF" })).not.toBeInTheDocument();
  });
});
