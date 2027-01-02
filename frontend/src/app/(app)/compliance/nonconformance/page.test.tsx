import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import NonConformancePage from "./page";

const mocks = vi.hoisted(() => ({
  getPendingConflicts: vi.fn(),
  getQuarantine: vi.fn(),
  getAllEvents: vi.fn(),
  role: "engineer" as string | null,
  push: vi.fn(),
}));

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: mocks.push }) }));

vi.mock("@/lib/api", () => ({
  getPendingConflicts: mocks.getPendingConflicts,
  getQuarantine: mocks.getQuarantine,
  getAllEvents: mocks.getAllEvents,
}));
vi.mock("@/components/use-role", async (orig) => ({
  ...(await orig<typeof import("@/components/use-role")>()),
  useRole: () => mocks.role,
}));

function conflict(i: number) {
  return { conflict_id: `CON-${i}`, status: "open", asset_id: "P-101", parameter: "seal pressure", track: "engineering", severity: "safety_critical", is_overdue: true, created_at: "2026-07-14T00:00:00Z" };
}

function respond(conflicts: unknown[], quarantine: unknown[] = [], events: unknown[] = []) {
  mocks.getPendingConflicts.mockResolvedValue({ data: { items: conflicts }, source: "live" });
  mocks.getQuarantine.mockResolvedValue({ data: { items: quarantine }, source: "live" });
  mocks.getAllEvents.mockResolvedValue({ data: { items: events }, source: "live" });
}

describe("NonConformancePage", () => {
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it("paginates a 10k queue to at most 25 rendered rows", async () => {
    respond(Array.from({ length: 10_000 }, (_, i) => conflict(i)));

    render(<NonConformancePage />);

    await waitFor(() => expect(screen.getAllByText("Conflict on seal pressure").length).toBeGreaterThan(0));
    expect(document.querySelectorAll("tbody tr").length).toBeLessThanOrEqual(25);
    expect(screen.getByText(/Showing 1–25 of 10,000/)).toBeInTheDocument();
  });

  it("composes sources into pills, filters by source, and links to RCA", async () => {
    respond(
      [conflict(1)],
      [{ item_id: "Q-1", review_status: "disputed", asset_id: "V-247", content: "Field reading conflicts with the verified procedure", submitted_at: "2026-07-13T00:00:00Z" }],
      [{ event_id: "EV-1", event_type: "inspection_complete", asset_id: "HX-301", occurred_at: "2026-07-12T00:00:00Z", payload: { result: "failed", findings: "Tube wall loss above threshold" } }],
    );

    render(<NonConformancePage />);

    await waitFor(() => expect(screen.getByText("Conflict on seal pressure")).toBeInTheDocument());
    expect(screen.getByTestId("nonconformance-summary")).toHaveTextContent("Urgent");
    // Each row opens RCA on its own asset, not the page default.
    expect(screen.getByRole("link", { name: "Root-cause analysis for P-101" })).toHaveAttribute("href", "/rca?asset_id=P-101");
    expect(screen.getByRole("link", { name: "Root-cause analysis for V-247" })).toHaveAttribute("href", "/rca?asset_id=V-247");

    fireEvent.click(screen.getByRole("button", { name: /Inspections/ }));
    await waitFor(() => expect(screen.queryByText("Conflict on seal pressure")).not.toBeInTheDocument());
    expect(screen.getByText("Failed inspection")).toBeInTheDocument();
  });

  it("shows the tailored empty state when all sources are clear", async () => {
    respond([]);

    render(<NonConformancePage />);

    await waitFor(() => expect(screen.getByText("No open non-conformances")).toBeInTheDocument());
  });

  // The auditor reads this queue but cannot open /rca, so it gets no dead link.
  it("offers no Open RCA to the compliance auditor", async () => {
    mocks.role = "compliance";
    respond([conflict(1)]);

    render(<NonConformancePage />);

    await waitFor(() => expect(screen.getByText("Conflict on seal pressure")).toBeInTheDocument());
    expect(screen.queryByRole("link", { name: /Root-cause analysis/ })).not.toBeInTheDocument();
    mocks.role = "engineer";
  });

  // Its Source links all bounced back to /compliance: plain text for a role that cannot open them.
  it("gives the auditor the source as text, not a link it cannot follow", async () => {
    mocks.role = "compliance";
    respond([conflict(1)]);

    render(<NonConformancePage />);

    await screen.findByText("Conflict on seal pressure");
    expect(screen.queryByRole("link", { name: /Open conflict/ })).not.toBeInTheDocument();
    expect(screen.getByText("Conflict", { selector: "span" })).toBeInTheDocument();
    mocks.role = "engineer";
  });

  it("opens the asset for a role that cannot open the record, and nothing when there is no asset", async () => {
    mocks.role = "compliance";
    respond([conflict(1), { ...conflict(2), asset_id: null, parameter: "flow" }]);
    render(<NonConformancePage />);

    fireEvent.click(await screen.findByText("Conflict on seal pressure"));
    expect(mocks.push).toHaveBeenCalledExactlyOnceWith("/assets/P-101");
    fireEvent.click(screen.getByText("Conflict on flow"));
    expect(mocks.push).toHaveBeenCalledTimes(1);
    expect(screen.getByText("Conflict on flow").closest("tr")).not.toHaveClass("row-hover");
    mocks.role = "engineer";
  });

  it("asks for open conflicts and every inspection event, and says why a row is urgent", async () => {
    respond([conflict(1)]);

    render(<NonConformancePage />);

    await screen.findByText("Conflict on seal pressure");
    expect(mocks.getPendingConflicts).toHaveBeenCalled();
    expect(mocks.getAllEvents).toHaveBeenCalledWith("inspection_complete");
    expect(screen.getByText(/overdue$/)).toBeInTheDocument();
  });

  it("keeps the sources that loaded when one fails, and names the missing one", async () => {
    respond([conflict(1)]);
    mocks.getAllEvents.mockRejectedValueOnce(new Error("boom"));

    render(<NonConformancePage />);

    expect(await screen.findByText("Conflict on seal pressure")).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("Could not load inspections");
  });

  it("shows no counts when every source fails", async () => {
    mocks.getPendingConflicts.mockRejectedValueOnce(new Error("a"));
    mocks.getQuarantine.mockRejectedValueOnce(new Error("b"));
    mocks.getAllEvents.mockRejectedValueOnce(new Error("c"));

    render(<NonConformancePage />);

    expect(await screen.findByText("Could not load the non-conformances")).toBeInTheDocument();
    expect(screen.queryByTestId("nonconformance-summary")).not.toBeInTheDocument();
  });
});
