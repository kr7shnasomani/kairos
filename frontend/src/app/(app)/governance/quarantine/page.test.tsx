import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { QuarantineItem } from "@/lib/types";
import QuarantinePage from "./page";

const mocks = vi.hoisted(() => ({
  getQuarantine: vi.fn(),
  promoteQuarantine: vi.fn(),
  getItemPhoto: vi.fn(),
}));

const search = vi.hoisted(() => ({ value: "" }));
const demo = vi.hoisted(() => ({ on: false }));
vi.mock("next/navigation", () => ({ useSearchParams: () => new URLSearchParams(search.value) }));
vi.mock("@/lib/api", () => ({
  getQuarantine: mocks.getQuarantine,
  getItemPhoto: mocks.getItemPhoto,
  promoteQuarantine: mocks.promoteQuarantine,
  disputeQuarantine: vi.fn(),
  requestQuarantineInfo: vi.fn(),
}));
vi.mock("@/components/use-role", () => ({
  useIsDemo: () => demo.on,
  visibleTo: (roles: string[], role: string) => role === "demo" || roles.includes(role),
  useRole: () => "engineer",
  PROMOTE_ROLES: ["engineer"],
}));

function item(i: number, over: Partial<QuarantineItem> = {}): QuarantineItem {
  return {
    item_id: `q-${i}`,
    asset_id: null,
    content: `Observation ${i}`,
    input_type: "field_observation",
    submitted_by: "op-1",
    submitted_at: "2026-07-01T00:00:00Z",
    reviewer_id: null,
    review_status: "pending",
    work_order_id: null,
    session_context: null,
    sla_due_at: null,
    is_overdue: false,
    ...over,
  };
}

function respond(items: QuarantineItem[], total = items.length) {
  mocks.getQuarantine.mockResolvedValue({
    data: { items, total, limit: 100, offset: 0, note: "" },
    source: "live",
  });
}

describe("QuarantinePage", () => {
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it("paginates a 10k queue to at most 25 rendered rows", async () => {
    respond(Array.from({ length: 10_000 }, (_, i) => item(i)));

    render(<QuarantinePage />);

    await waitFor(() => expect(screen.getByText("Observation 0")).toBeInTheDocument());
    expect(document.querySelectorAll("tbody tr").length).toBeLessThanOrEqual(25);
    expect(screen.getByText(/Showing 1–25 of 10,000/)).toBeInTheDocument();
  });

  it("shows the cleared empty state and zeroed pills when the queue is empty", async () => {
    respond([]);

    render(<QuarantinePage />);

    await waitFor(() => expect(screen.getByText("Quarantine is clear.")).toBeInTheDocument());
    expect(screen.getByTestId("quarantine-workspace")).toHaveClass("max-w-[1400px]");
    expect(screen.getByTestId("quarantine-summary")).toHaveTextContent("Overdue0");
  });

  it("offers the demo account no actions on a real item, and its own on a showcase one", async () => {
    demo.on = true;
    respond([item(0), item(1, { asset_id: "DEMO-P-101", content: "Showcase 1" })]);

    render(<QuarantinePage />);

    await waitFor(() => expect(screen.getByText("Observation 0")).toBeInTheDocument());
    fireEvent.click(screen.getByText("Observation 0"));
    expect(screen.queryByRole("button", { name: "Promote" })).not.toBeInTheDocument();
    expect(screen.getByText(/can review only showcase items/)).toBeInTheDocument();
    fireEvent.keyDown(document, { key: "Escape" });
    fireEvent.click(screen.getByText("Showcase 1"));
    expect(screen.getByRole("button", { name: "Promote" })).toBeInTheDocument();
    demo.on = false;
  });

  it("opens the item panel on row click and closes it on Escape", async () => {
    respond([item(0)]);

    render(<QuarantinePage />);

    await waitFor(() => expect(screen.getByText("Observation 0")).toBeInTheDocument());
    fireEvent.click(screen.getByText("Observation 0"));
    expect(screen.getByTestId("quarantine-panel")).toBeInTheDocument();

    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByTestId("quarantine-panel")).not.toBeInTheDocument();
  });

  // `document_type` is `field_observation`: typed as `procedure`, a promoted field input satisfied
  // compliance clauses that require a documented procedure.
  it("promotes through the panel as a field observation and refetches", async () => {
    respond([item(0)]);
    mocks.promoteQuarantine.mockResolvedValue({});

    render(<QuarantinePage />);

    await waitFor(() => expect(screen.getByText("Observation 0")).toBeInTheDocument());
    fireEvent.click(screen.getByText("Observation 0"));
    fireEvent.click(screen.getByRole("button", { name: "Promote" }));
    fireEvent.click(screen.getByRole("button", { name: "Confirm promote" }));

    await waitFor(() =>
      expect(mocks.promoteQuarantine).toHaveBeenCalledWith("q-0", {
        authority_level: 4,
        relationship_type: "DOCUMENTED_BY",
        document_type: "field_observation",
        notes: undefined,
      }),
    );
    await waitFor(() =>
      expect(screen.getByText("Promoted to the canonical graph.")).toBeInTheDocument(),
    );
    expect(mocks.getQuarantine).toHaveBeenCalledTimes(2);
    expect(screen.queryByTestId("quarantine-panel")).not.toBeInTheDocument();
  });

  it("says when a promoted note is not searchable yet and lets the reviewer finish it", async () => {
    respond([item(0, { review_status: "promoted", session_context: { promotion: { searchable: false } } })]);
    mocks.promoteQuarantine.mockResolvedValueOnce({ searchable: false }).mockResolvedValueOnce({ searchable: true });
    render(<QuarantinePage />);
    fireEvent.click(await screen.findByRole("button", { name: /^Resolved/ }));

    for (const says of [/could not be added to search/, /can now find it/]) {
      fireEvent.click(await screen.findByText("Observation 0"));
      fireEvent.click(screen.getByRole("button", { name: "Add to search" }));
      expect(await screen.findByText(says)).toBeInTheDocument();
    }
  });

  it("lets a reviewer finish a promotion that stopped halfway, with or without words to index", async () => {
    respond([item(0, { review_status: "promoted", session_context: { promotion: { searchable: null, recorded: false } } })]);
    mocks.promoteQuarantine.mockResolvedValueOnce({ searchable: null });
    render(<QuarantinePage />);
    fireEvent.click(await screen.findByRole("button", { name: /^Resolved/ }));
    fireEvent.click(await screen.findByText("Observation 0"));
    expect(screen.getByText("This promotion stopped before it was complete.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Finish the promotion" }));
    await waitFor(() => expect(mocks.promoteQuarantine).toHaveBeenCalled());
  });

  // The API refuses Promote and Dispute on a deviation a person raised (409); only the pipeline's rows take them.
  it("offers a raised deviation only its own resolution, and a pipeline row the review actions", async () => {
    respond([
      item(0, { input_type: "deviation_flag", content: "Isolation valve XV-110 passing", session_context: { reason: "Valve passes when shut" } }),
      item(1, { input_type: "deviation_flag", submitted_by: "extraction_pipeline", content: "Unresolved asset tag: HX-301", session_context: { document_id: "DOC-1", entity: { text: "HX-301", confidence: 0.95 } } }),
    ]);
    render(<QuarantinePage />);

    await waitFor(() => expect(screen.getByText("Isolation valve XV-110 passing")).toBeInTheDocument());
    expect(screen.getByText("Unresolved Tag")).toBeInTheDocument();
    expect(screen.getByText("Document extraction")).toBeInTheDocument();

    fireEvent.click(screen.getByText("Isolation valve XV-110 passing"));
    expect(screen.getByText("Valve passes when shut")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Resolve deviation" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Promote" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Dispute" })).not.toBeInTheDocument();
    fireEvent.keyDown(document, { key: "Escape" });

    fireEvent.click(screen.getByText("Unresolved asset tag: HX-301"));
    expect(screen.getByRole("button", { name: "Promote" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Dispute" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Resolve deviation" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "DOC-1" })).toHaveAttribute("href", "/documents/DOC-1");
    expect(screen.getByText("95%")).toBeInTheDocument();
  });

  it("shows no counts when the queue fails to load", async () => {
    mocks.getQuarantine.mockRejectedValue(new Error("offline"));
    render(<QuarantinePage />);
    await waitFor(() => expect(screen.getByText("Could not load the quarantine queue.")).toBeInTheDocument());
    expect(screen.getByTestId("quarantine-summary")).toBeEmptyDOMElement();
    expect(screen.getByRole("group", { name: "Review status" })).not.toHaveTextContent(/\d/);
  });

  it("opens on the tab a link names, such as a completed handover session's", async () => {
    search.value = "type=offboarding_response";
    render(<QuarantinePage />);
    // Seven input types collapse into a dropdown (FilterTabs past five options).
    await waitFor(() => expect(screen.getByRole("combobox", { name: "Input type" })).toHaveValue("offboarding_response"));
    search.value = "";
  });

  it("shows the photo sent with a deviation flag, and asks for a new link when the first one fails", async () => {
    respond([item(0, { input_type: "deviation_flag", session_context: { affected_topology_path: "L-1 to V-2", flagged_at: "2026-07-01T00:00:00Z", photo: { storage_path: "x" } } })]);
    mocks.getItemPhoto.mockRejectedValueOnce(new Error("no")).mockResolvedValueOnce("https://files.test/p.jpg");
    render(<QuarantinePage />);
    fireEvent.click(await screen.findByText("Observation 0"));
    expect(await screen.findByRole("alert")).toHaveTextContent("The photo could not be shown.");
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    const photo = await screen.findByRole("img", { name: /Photo of the deviation/ });
    expect(photo).toHaveAttribute("src", "https://files.test/p.jpg");
    expect(mocks.getItemPhoto).toHaveBeenCalledWith("q-0");
    expect(screen.getByText("Flagged (phone clock)")).toBeInTheDocument();
    fireEvent.error(photo);
    expect(await screen.findByRole("alert")).toHaveTextContent("The photo could not be shown.");
  });

  it("shows a reported brief with its documents, and the sender's answer, and offers no promote", async () => {
    respond([item(0, {
      content: "Brief reported as incorrect: P-101",
      session_context: {
        kind: "brief_recheck", brief_id: "B-1", headline: "P-101: 2 records", reports: [{ by: "u", note: "Wrong seal", at: "" }],
        sources: [{ document_id: "DOC-A", title: "Seal bulletin" }],
        info_requests: [{ question: "Which seal?", asked_at: "", answer: "The outer one" }],
      },
    })]);
    render(<QuarantinePage />);
    fireEvent.click(await screen.findByRole("button", { name: /Brief reported as incorrect/ }));

    expect(screen.getByRole("link", { name: "Open the brief" })).toHaveAttribute("href", "/briefs/B-1");
    expect(screen.getByRole("link", { name: "Seal bulletin" })).toHaveAttribute("href", "/documents/DOC-A");
    expect(screen.getByText("Wrong seal")).toBeInTheDocument();
    expect(screen.getByText("The outer one")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Settle recheck" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Promote" })).not.toBeInTheDocument();
  });
});
