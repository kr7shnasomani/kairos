import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import MocDetailPage from "./page";

const mocks = vi.hoisted(() => ({ getMoc: vi.fn(), approveMoc: vi.fn(), rejectMoc: vi.fn(), draftMoc: vi.fn(), role: "engineer" }));

vi.mock("next/navigation", () => ({ useParams: () => ({ id: "MOC-2024-001" }), usePathname: () => "/governance/moc/MOC-2024-001" }));
vi.mock("next/dynamic", () => ({ default: () => () => <div data-testid="blast-radius" /> }));
vi.mock("@/lib/api", () => ({
  ApiError: class ApiError extends Error {
    constructor(public status: number, message: string) { super(message); }
  },
  getToken: () => null, getMoc: mocks.getMoc, approveMoc: mocks.approveMoc, rejectMoc: mocks.rejectMoc, draftMoc: mocks.draftMoc,
}));
vi.mock("@/components/use-role", () => ({
  useIsDemo: () => false,
  useRole: () => mocks.role,
  visibleTo: (roles: string[], role: string) => role === "demo" || roles.includes(role),
}));

const moc = {
  moc_id: "MOC-2024-001",
  asset_id: "P-101",
  parameter: "operating_pressure",
  conflict_id: "CONF-1",
  kind: "conflict",
  source_a: { value: "12.5 bar", document_id: "DOC-OEM-001", file_name: "oem-manual.pdf" },
  source_b: { value: "14.0 bar", document_id: "DOC-INSP-007" },
  authority_a: 1,
  authority_b: 4,
  blast_document_id: "DOC-OEM-001",
  blast_radius_count: 7,
  status: "draft",
  created_at: "2026-07-14T10:00:00Z",
  draft_content: "Engineering review draft.",
};

describe("MocDetailPage", () => {
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
    mocks.role = "engineer";
  });

  it("lists the documents the change leaves with the old value", async () => {
    mocks.getMoc.mockResolvedValue({ data: { ...moc, still_stated: { value: "12.5 bar", documents: [{ document_id: "DOC-9", file_name: "sop_9.pdf", document_type: "procedure", quote: "12.5 bar" }], unread: [] } }, source: "live" });
    render(<MocDetailPage />);
    expect(await screen.findByRole("link", { name: "sop_9.pdf" })).toHaveAttribute("href", "/documents/DOC-9");
  });

  it("uses a case-file layout with a sticky engineering decision panel", async () => {
    mocks.getMoc.mockResolvedValue({ data: moc, source: "live" });

    render(<MocDetailPage />);

    await waitFor(() => expect(screen.getByText("Engineering review draft.")).toBeInTheDocument());
    expect(screen.getByTestId("moc-case-workspace")).toHaveClass("max-w-[1400px]");
    expect(screen.getByTestId("moc-case-layout")).toHaveClass("lg:grid-cols-[minmax(0,1fr)_320px]");
    expect(screen.getByTestId("moc-evidence")).toHaveTextContent("12.5 bar");
    expect(screen.getByTestId("moc-decision")).toHaveClass("lg:sticky", "lg:top-6");
    expect(screen.getByRole("button", { name: "Approve MoC" })).toHaveClass("button-size");
  });

  it("drafts the change on request and shows each edit with its citation", async () => {
    mocks.getMoc.mockResolvedValue({ data: { ...moc, draft: null }, source: "live" });
    mocks.draftMoc.mockResolvedValue({
      moc_id: moc.moc_id,
      draft_generated_at: "2026-10-18T10:00:00Z",
      draft: {
        summary: "Raise the minimum flow to 150 m3/h.",
        changes: [{ document_id: "DOC-SOP", title: "SOP-CDU-pump.pdf", location: "Step 4", current: "120 m3/h", proposed: "150 m3/h", reason: "Bulletin revision", cited: ["DOC-BUL"] }],
        open_questions: ["Re-issue the start-up checklist?"],
      },
    });
    render(<MocDetailPage />);
    fireEvent.click(await screen.findByRole("button", { name: "Draft the change" }));

    expect(await screen.findByText("150 m3/h")).toBeInTheDocument();
    expect(mocks.draftMoc).toHaveBeenCalledWith("MOC-2024-001");
    expect(screen.getByRole("link", { name: "SOP-CDU-pump.pdf" })).toHaveAttribute("href", "/documents/DOC-SOP");
    expect(screen.getByText("DOC-BUL")).toBeInTheDocument();
    expect(screen.getByText("Re-issue the start-up checklist?")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Redraft" })).toBeInTheDocument();
  });

  it("offers no drafting on a closed MoC", async () => {
    mocks.getMoc.mockResolvedValue({ data: { ...moc, status: "approved", draft: null }, source: "live" });
    render(<MocDetailPage />);
    await screen.findAllByText("Approved");
    expect(screen.queryByRole("button", { name: "Draft the change" })).not.toBeInTheDocument();
  });

  it("asks before approving, then approves with the note", async () => {
    mocks.getMoc.mockResolvedValue({ data: moc, source: "live" });
    mocks.approveMoc.mockResolvedValue(undefined);
    render(<MocDetailPage />);

    fireEvent.change(await screen.findByLabelText("Engineer note"), { target: { value: "Checked on site" } });
    fireEvent.click(screen.getByRole("button", { name: "Approve MoC" }));
    expect(mocks.approveMoc).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Approve" }));

    await waitFor(() => expect(mocks.approveMoc).toHaveBeenCalledWith("MOC-2024-001", "Checked on site"));
    expect(await screen.findByText("The new value is canonical and downstream facts are cleared.")).toBeInTheDocument();
  });

  it("rejects only with a reason, and shows it afterwards", async () => {
    mocks.getMoc.mockResolvedValue({ data: moc, source: "live" });
    mocks.rejectMoc.mockResolvedValue(undefined);
    render(<MocDetailPage />);

    fireEvent.click(await screen.findByRole("button", { name: "Reject" }));
    expect(screen.getByRole("button", { name: "Reject change" })).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Reason"), { target: { value: " Bulletin is for another model " } });
    fireEvent.click(screen.getByRole("button", { name: "Reject change" }));

    await waitFor(() => expect(mocks.rejectMoc).toHaveBeenCalledWith("MOC-2024-001", "Bulletin is for another model"));
    expect(await screen.findByText("Bulletin is for another model")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Approve MoC" })).not.toBeInTheDocument();
  });

  it("lets the person who asked for the change withdraw it, not approve it", async () => {
    mocks.role = "reliability";
    mocks.getMoc.mockResolvedValue({ data: { ...moc, requested_by_me: true }, source: "live" });
    render(<MocDetailPage />);

    expect(await screen.findByRole("button", { name: "Withdraw" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Approve MoC" })).not.toBeInTheDocument();
  });

  it("offers no approval to a role the API would refuse", async () => {
    mocks.role = "reliability";
    mocks.getMoc.mockResolvedValue({ data: moc, source: "live" });
    render(<MocDetailPage />);

    expect(await screen.findByText(/needs the engineer or admin role/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Approve MoC" })).not.toBeInTheDocument();
  });

  it("shows a supersession as the old and new document, with their file names", async () => {
    mocks.getMoc.mockResolvedValue({
      data: { ...moc, kind: "supersession", conflict_id: null, source_a: { document_id: "DOC-OLD", file_name: "sop-rev1.pdf" }, source_b: { document_id: "DOC-NEW", file_name: "sop-rev2.pdf" } },
      source: "live",
    });
    render(<MocDetailPage />);

    expect(await screen.findByText("Old document")).toBeInTheDocument();
    expect(screen.getByText("New document")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "sop-rev1.pdf" })).toHaveAttribute("href", "/documents/DOC-OLD");
    expect(screen.queryByRole("link", { name: "View conflict" })).not.toBeInTheDocument();
  });

  it("links to its conflict", async () => {
    mocks.getMoc.mockResolvedValue({ data: moc, source: "live" });
    render(<MocDetailPage />);

    expect(await screen.findByRole("link", { name: "View conflict" })).toHaveAttribute("href", "/governance/conflicts/CONF-1");
  });
});
