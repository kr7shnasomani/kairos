import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import ConflictDetailPage from "./page";

const mocks = vi.hoisted(() => ({ getConflictDetail: vi.fn(), resolveConflict: vi.fn(), role: "engineer" }));

vi.mock("@/lib/api", () => ({
  getConflictDetail: mocks.getConflictDetail,
  resolveConflict: mocks.resolveConflict,
  getMocList: vi.fn(async () => ({ data: { items: [{ moc_id: "MOC-1", conflict_id: "c-2", status: "draft" }, { moc_id: "MOC-3", conflict_id: "c-3", status: "rejected" }], total: 2 }, source: "live" })),
}));
vi.mock("next/navigation", () => ({ useParams: () => ({ id: "c-1" }), usePathname: () => "/governance/conflicts/c-1" }));
vi.mock("@/components/lazy", () => ({ BlastRadiusPanel: ({ documentId }: { documentId: string }) => <div>Blast radius {documentId}</div> }));
vi.mock("@/components/use-role", () => ({ useIsDemo: () => false, visibleTo: (roles: string[], role: string) => role === "demo" || roles.includes(role), useRole: () => mocks.role, RESOLVE_ROLES: ["engineer", "reliability", "admin"] }));

window.matchMedia = ((query: string) => ({
  matches: false, media: query, addEventListener: () => {}, removeEventListener: () => {},
})) as unknown as typeof window.matchMedia;

function conflict(over: Record<string, unknown> = {}) {
  return {
    conflict_id: "c-1", track: "administrative", asset_id: "HE-301", parameter: "max_operating_pressure",
    source_a: { document_id: "DOC-OEM", value: "18.5 bar", source: "OEM manual", authority_level: 1 },
    source_b: { document_id: "DOC-LOG", value: "16.2 bar", quote: "The limit is lowered to 16.2 bar.", authority_level: 4, confidence: 0.8 },
    authority_a: 1, authority_b: 4, severity: "major", status: "open",
    sla_due_at: new Date(Date.now() + 48 * 3_600_000).toISOString(), is_overdue: false,
    created_at: new Date().toISOString(), ...over,
  };
}

describe("ConflictDetailPage", () => {
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
    mocks.role = "engineer";
  });

  it("shows both sources with provenance links and the blast radius of source A", async () => {
    mocks.getConflictDetail.mockResolvedValue({ data: conflict(), source: "live" });
    render(<ConflictDetailPage />);

    expect(await screen.findByText("18.5 bar")).toBeInTheDocument();
    expect(screen.getByText("16.2 bar")).toBeInTheDocument();
    expect(screen.getByText("The limit is lowered to 16.2 bar.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "DOC-OEM" })).toHaveAttribute("href", "/documents/DOC-OEM");
    expect(screen.getByRole("link", { name: "HE-301" })).toHaveAttribute("href", "/assets/HE-301");
    expect(screen.getByText("Blast radius DOC-OEM")).toBeInTheDocument();
    expect(mocks.getConflictDetail).toHaveBeenCalledWith("c-1");
  });

  it("names the other documents that give the same value", async () => {
    const also = Array.from({ length: 6 }, (_, i) => ({ document_id: `DOC-${i}`, file_name: `sop_${i}.pdf` }));
    mocks.getConflictDetail.mockResolvedValue({ data: conflict({ source_a: { document_id: "DOC-OEM", value: "18.5 bar", also }, source_b: { document_id: "DOC-LOG", value: "16.2 bar", also: [] } }), source: "live" });
    render(<ConflictDetailPage />);

    expect(await screen.findByText(/^Also stated by/)).toHaveTextContent("Also stated by sop_0.pdf, sop_1.pdf, sop_2.pdf, sop_3.pdf, sop_4.pdf and 1 more");
    expect(screen.getByRole("link", { name: "sop_0.pdf" })).toHaveAttribute("href", "/documents/DOC-0");
  });

  it("lists the documents that still give the old value, the first six until asked", async () => {
    const documents = Array.from({ length: 7 }, (_, i) => ({ document_id: `DOC-${i}`, file_name: `sop_${i}.pdf`, document_type: "procedure", quote: `Limit ${i} is 18.5 bar` }));
    mocks.getConflictDetail.mockResolvedValue({ data: conflict({ still_stated: { value: "18.5 bar", documents, unread: ["scan.pdf"] } }), source: "live" });
    render(<ConflictDetailPage />);

    expect(await screen.findByRole("link", { name: "sop_0.pdf" })).toHaveAttribute("href", "/documents/DOC-0");
    expect(screen.getByText("Limit 0 is 18.5 bar")).toBeInTheDocument();
    expect(screen.getByText(/holds no text for scan.pdf/)).toBeInTheDocument();
    expect(screen.queryByText("sop_6.pdf")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Show all 7" }));
    expect(screen.getByText("sop_6.pdf")).toBeInTheDocument();
  });

  it.each([
    [{ documents: null, unread: [] }, /Couldn't check the documents/],
    [{ documents: [], unread: [] }, "No current document still gives 18.5 bar."],
  ])("tells a failed check from an empty list", async (over, said) => {
    mocks.getConflictDetail.mockResolvedValue({ data: conflict({ still_stated: { value: "18.5 bar", ...over } }), source: "live" });
    render(<ConflictDetailPage />);
    expect(await screen.findByText(said)).toBeInTheDocument();
  });

  it("resolves an administrative conflict with the note", async () => {
    mocks.getConflictDetail.mockResolvedValue({ data: conflict(), source: "live" });
    mocks.resolveConflict.mockResolvedValue({});
    render(<ConflictDetailPage />);

    fireEvent.change(await screen.findByLabelText("Resolution note"), { target: { value: "OEM governs" } });
    fireEvent.click(screen.getByRole("button", { name: "Keep 18.5 bar" }));

    await waitFor(() => expect(mocks.resolveConflict).toHaveBeenCalledWith("c-1", { decision: "accept_higher_authority", note: "OEM governs" }));
    expect(await screen.findByRole("status")).toHaveTextContent("Resolved. 18.5 bar stands.");
  });

  it("routes an engineering conflict to MoC instead of offering a resolve button", async () => {
    mocks.getConflictDetail.mockResolvedValue({ data: conflict({ track: "engineering" }), source: "live" });
    render(<ConflictDetailPage />);

    expect(await screen.findByRole("link", { name: "Open MoC queue" })).toHaveAttribute("href", "/governance/moc");
    expect(screen.queryByRole("button", { name: /^Keep / })).not.toBeInTheDocument();
  });

  it("opens the conflict's own MoC when one exists", async () => {
    mocks.getConflictDetail.mockResolvedValue({ data: conflict({ conflict_id: "c-2", track: "engineering" }), source: "live" });
    render(<ConflictDetailPage />);

    expect(await screen.findByRole("link", { name: "Open the MoC" })).toHaveAttribute("href", "/governance/moc/MOC-1");
  });

  it("closes an engineering conflict here once its change was rejected", async () => {
    mocks.getConflictDetail.mockResolvedValue({ data: conflict({ conflict_id: "c-3", track: "engineering" }), source: "live" });
    mocks.resolveConflict.mockResolvedValue({});
    render(<ConflictDetailPage />);

    fireEvent.click(await screen.findByRole("button", { name: "Close the conflict" }));
    await waitFor(() => expect(mocks.resolveConflict).toHaveBeenCalledWith("c-3", { decision: "change_rejected", note: undefined }));
    expect(await screen.findByText("Resolved. The old value stands.")).toBeInTheDocument();
  });

  it("says that both limits stand when the two sides are different limits", async () => {
    mocks.getConflictDetail.mockResolvedValue({ data: conflict({ conflict_id: "c-3", track: "engineering", both_can_stand: true }), source: "live" });
    render(<ConflictDetailPage />);
    expect(await screen.findByText(/record that both limits stand/)).toBeInTheDocument();
  });

  it("does not offer resolution to a role that cannot resolve", async () => {
    mocks.role = "field_worker";
    mocks.getConflictDetail.mockResolvedValue({ data: conflict(), source: "live" });
    render(<ConflictDetailPage />);

    expect(await screen.findByText(/requires the engineer/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Keep / })).not.toBeInTheDocument();
  });

  it("shows who resolved a closed conflict", async () => {
    mocks.getConflictDetail.mockResolvedValue({ data: conflict({ status: "resolved", resolved_by_name: "Priya Rao", resolved_at: new Date().toISOString() }), source: "live" });
    render(<ConflictDetailPage />);

    // The loading skeleton is a status too, so wait for the resolution line rather than the first one.
    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("By Priya Rao"));
  });

  it("says plainly when the conflict does not exist", async () => {
    mocks.getConflictDetail.mockRejectedValue(new Error("HTTP 404"));
    render(<ConflictDetailPage />);

    expect(await screen.findByRole("heading", { level: 1, name: "No conflict matches “c-1”." })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Back to conflicts" })).toHaveAttribute("href", "/governance/conflicts");
  });

  it("shows an error with retry", async () => {
    mocks.getConflictDetail.mockRejectedValue(new Error("HTTP 500"));
    render(<ConflictDetailPage />);

    expect(await screen.findByText("Could not load this conflict")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Retry" })).toBeInTheDocument();
  });
});
