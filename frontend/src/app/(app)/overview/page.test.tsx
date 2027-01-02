import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { getComplianceDashboard, getEventSummary, getEvents, getPendingConflictTotal, getPendingQuarantineTotal, getPlantState, getSlaReport } from "@/lib/api";
import ManagementPage from "./page";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));

vi.mock("@/lib/auth", () => ({
  getMe: vi.fn().mockResolvedValue({ user_id: "u1", role: "engineer", site_id: "SITE_001" }),
}));

vi.mock("@/lib/api", () => ({
  getPendingConflictTotal: vi.fn().mockResolvedValue({ data: { total: 3 }, source: "live" }),
  getComplianceDashboard: vi.fn().mockResolvedValue({
    data: { total_gaps: { critical: 2, major: 1, minor: 0 }, by_framework: {}, by_asset_class: {} },
    source: "live",
  }),
  getSlaReport: vi.fn().mockResolvedValue({
    data: {
      checked_at: "2026-07-15T08:00:00Z",
      escalated: { conflicts: 0, quarantine_items: 0 },
      overdue_conflicts: [{ conflict_id: "c1", track: "technical", asset_id: "P-101", sla_deadline: "2026-07-14T08:00:00Z", escalated_at: null, status: "open" }],
      overdue_conflicts_total: 1,
      overdue_quarantine_items: [{ item_id: "q1", asset_id: null, input_type: "field_note", sla_due_at: "2026-07-13T08:00:00Z", escalated_at: null }],
      overdue_quarantine_total: 1,
    },
    source: "live",
  }),
  getPendingQuarantineTotal: vi.fn().mockResolvedValue({ data: { total: 5 }, source: "live" }),
  getEvents: vi.fn().mockResolvedValue({
    data: {
      items: [{ event_id: "e1", event_type: "work_order_created", occurred_at: "2026-07-15T07:00:00Z", priority: "high", payload: {}, acknowledged: false }],
      total: 1,
    },
    source: "live",
  }),
  getEventSummary: vi.fn().mockResolvedValue({
    data: { total: 1, by_priority: {}, by_type: {}, daily: [{ day: "2026-07-14" }, { day: "2026-07-15", high: 2, low: 1 }] },
    source: "live",
  }),
  getPlantState: vi.fn().mockResolvedValue({ data: { site_id: "SITE_001", state: "shutdown" }, source: "live" }),
  getHealthDetailed: vi.fn().mockResolvedValue({
    data: {
      overall: "degraded",
      checked_at: "2026-07-15T08:00:00Z",
      services: [{ name: "Neo4j", status: "healthy", latency_ms: 12 }, { name: "Qdrant", status: "degraded" }],
    },
    source: "live",
  }),
}));

describe("ManagementPage", () => {
  afterEach(cleanup);

  it("keeps the overview decision flow responsive and data-driven", async () => {
    render(<ManagementPage />);

    expect(screen.getByTestId("overview-workspace")).toHaveClass("max-w-[1400px]");
    await waitFor(() => expect(screen.getByTestId("overview-health")).toHaveTextContent("Qdrant"));
    expect(screen.getByTestId("overview-kpis")).toHaveClass("grid-cols-2", "lg:grid-cols-4");
    expect(screen.getByTestId("overview-priority-layout")).toHaveClass("lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]");
    expect(screen.getByTestId("overview-health")).toHaveTextContent("Degraded");
    // The badge shows the plant operating state, not system health (health is "degraded" here).
    await waitFor(() =>
      expect(screen.getByRole("link", { name: /plant state.*shutdown/i })).toHaveAttribute("href", "/overview/plant-state"),
    );
    // A box like the button beside it, never a tinted tag with a dot.
    expect(screen.getByRole("link", { name: "Plant state: Shutdown" })).toHaveClass("bg-surface", "border-line");

    // KPI deep links (spec §4).
    expect(screen.getByRole("link", { name: /unresolved conflicts/i })).toHaveAttribute("href", "/governance/conflicts");
    expect(screen.getByRole("link", { name: /overdue sla items/i })).toHaveAttribute("href", "/governance/sla");
    expect(screen.getByRole("link", { name: /critical gaps/i })).toHaveAttribute("href", "/compliance");

    // Overdue items as one queue, most overdue first (the quarantine item is a day older), then gaps.
    const attention = screen.getByTestId("overview-needs-attention");
    expect([...attention.querySelectorAll("tbody a")].map((link) => link.textContent)).toEqual(["Field Note", "Technical", "2 critical compliance gaps"]);
    expect([...attention.querySelectorAll("tbody tr")].map((row) => row.children[1].textContent)).toEqual(["Quarantine", "Conflict", "Compliance"]);
    // Every overdue item is on screen, so there is no "View all".
    expect(screen.queryByRole("link", { name: /view all \d/i })).toBeNull();

    // Signals feed rows deep-link to the event.
    const signals = screen.getByTestId("overview-recent-signals");
    expect(signals.querySelector('a[href="/events/e1"]')).not.toBeNull();
    expect(signals.querySelector('a[href="/events/e1"] span[title="Work Order Created"]')).toHaveClass("whitespace-normal", "break-words");
  });

  it("keeps the other tiles when one source fails", async () => {
    vi.mocked(getPendingConflictTotal).mockRejectedValueOnce(new Error("conflicts down"));
    render(<ManagementPage />);

    await waitFor(() => expect(screen.getByTestId("overview-needs-attention")).toHaveTextContent("2 critical compliance gaps"));
    expect(screen.queryByTestId("overview-error")).toBeNull();
  });

  it("surfaces a retry-able error card when every source fails", async () => {
    for (const fn of [getPendingConflictTotal, getPendingQuarantineTotal, getSlaReport, getComplianceDashboard, getEvents, getEventSummary]) {
      vi.mocked(fn).mockRejectedValueOnce(new Error("backend unreachable"));
    }
    render(<ManagementPage />);

    await waitFor(() => expect(screen.getByTestId("overview-error")).toHaveTextContent("backend unreachable"));
    expect(screen.getByRole("button", { name: "Retry" })).toBeInTheDocument();
  });

  it("names the gaps, not the overdue items, when only the compliance dashboard fails", async () => {
    vi.mocked(getComplianceDashboard).mockRejectedValueOnce(new Error("compliance down"));
    render(<ManagementPage />);

    await waitFor(() => expect(screen.getByTestId("overview-needs-attention")).toHaveTextContent("Could not load compliance gaps"));
    expect(screen.getByTestId("overview-needs-attention")).not.toHaveTextContent("overdue items");
  });

  it("says which source failed instead of drawing a dash, a quiet chart or an empty queue", async () => {
    vi.mocked(getSlaReport).mockRejectedValueOnce(new Error("sla down"));
    vi.mocked(getEventSummary).mockRejectedValueOnce(new Error("summary down"));
    vi.mocked(getEvents).mockRejectedValueOnce(new TypeError("Failed to fetch"));
    render(<ManagementPage />);

    await waitFor(() => expect(screen.getByTestId("overview-needs-attention")).toHaveTextContent("Could not load overdue items"));
    expect(screen.getByTestId("overview-needs-attention")).not.toHaveTextContent("Nothing needs attention");
    expect(screen.getByRole("link", { name: /overdue sla items/i })).toHaveTextContent("Unavailable");
    expect(screen.getByText("Could not load the event counts")).toBeInTheDocument();
    expect(screen.getByTestId("overview-recent-signals")).toHaveTextContent("Could not load the recent events");
    expect(screen.getByTestId("overview-recent-signals")).not.toHaveTextContent("No recent events");
  });

  it("names a dropped connection in words when everything fails", async () => {
    for (const fn of [getPendingConflictTotal, getPendingQuarantineTotal, getSlaReport, getComplianceDashboard, getEvents, getEventSummary]) {
      vi.mocked(fn).mockRejectedValueOnce(new TypeError("Failed to fetch"));
    }
    render(<ManagementPage />);

    await waitFor(() => expect(screen.getByTestId("overview-error")).toHaveTextContent("The server could not be reached."));
  });

  it("offers View all with the SLA report's own total when the list is capped", async () => {
    vi.mocked(getSlaReport).mockResolvedValueOnce({
      data: {
        checked_at: "2026-07-15T08:00:00Z",
        escalated: { conflicts: 0, quarantine_items: 0 },
        overdue_conflicts: Array.from({ length: 9 }, (_, i) => ({ conflict_id: `c${i}`, track: "technical", parameter: "design_pressure", asset_id: null, sla_deadline: `2026-07-0${(i % 9) + 1}T08:00:00Z`, escalated_at: null, status: "open" })),
        overdue_conflicts_total: 40,
        overdue_quarantine_items: [],
        overdue_quarantine_total: 3,
      },
      source: "live",
    } as never);
    render(<ManagementPage />);

    await waitFor(() => expect(screen.getByRole("link", { name: "View all 43" })).toHaveAttribute("href", "/governance/sla"));
    // The conflict row names the parameter in dispute, not only the review track.
    expect(screen.getByTestId("overview-needs-attention")).toHaveTextContent("Design Pressure");
  });

  it("shows the plant state as unavailable when it cannot be read", async () => {
    vi.mocked(getPlantState).mockRejectedValueOnce(new Error("plant state unavailable"));
    render(<ManagementPage />);

    await waitFor(() => expect(screen.getByRole("link", { name: /plant state.*unavailable/i })).toBeInTheDocument());
  });

  it("fills the plant state box red in an emergency", async () => {
    vi.mocked(getPlantState).mockResolvedValueOnce({ data: { site_id: "SITE_001", state: "emergency" }, source: "live" } as Awaited<ReturnType<typeof getPlantState>>);
    render(<ManagementPage />);

    await waitFor(() => expect(screen.getByRole("link", { name: "Plant state: Emergency" })).toHaveClass("bg-danger"));
  });
});
