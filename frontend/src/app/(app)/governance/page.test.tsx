import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import GovernancePage from "./page";

const mocks = vi.hoisted(() => ({
  totals: { "status=open": 2, "overdue=true": 1 } as Record<string, number>,
  moc: {
    data: { total: 3, items: [
      { moc_id: "M-1", status: "draft" },
      { moc_id: "M-2", status: "approved" },
      { moc_id: "M-3", status: "pending_approval" },
    ] },
    source: "live",
  },
  quarantine: {
    data: { total: 2, items: [
      { item_id: "Q-1", review_status: "pending", is_overdue: true },
      { item_id: "Q-2", review_status: "pending", is_overdue: false },
    ] },
    source: "live",
  },
  fail: false,
}));

// Conflict counts are server totals per filter; the MoC count is drafts plus those awaiting approval.
vi.mock("@/lib/api", () => ({
  getConflictTotal: vi.fn(async (filter: string) => {
    if (mocks.fail) throw new Error("down");
    return mocks.totals[filter];
  }),
  getMocList: vi.fn(async () => mocks.moc),
  getPendingQuarantine: vi.fn(async () => mocks.quarantine),
  // Overdue is the SLA report's two totals, the same rows the lists count.
  getSlaReport: vi.fn(async () => ({ data: { overdue_conflicts_total: 1, overdue_quarantine_total: 1 }, source: "live" })),
}));

// Reduced motion, so the tiles show their number at once instead of counting up to it.
window.matchMedia = ((query: string) => ({
  matches: true, media: query, addEventListener: () => {}, removeEventListener: () => {},
})) as unknown as typeof window.matchMedia;

describe("GovernancePage", () => {
  afterEach(cleanup);

  it("uses a responsive operational overview with data-driven queue status", async () => {
    render(<GovernancePage />);

    expect(screen.getByTestId("governance-workspace")).toHaveClass("max-w-[1400px]");
    expect(screen.getByTestId("governance-summary")).toHaveClass("mesh", "lg:grid-cols-4");
    expect(screen.getByTestId("governance-surfaces")).toHaveClass("md:grid-cols-2", "xl:grid-cols-4");

    await waitFor(() => expect(screen.getByTestId("governance-summary")).toHaveTextContent(/Open conflicts2.*Pending quarantine2.*Pending MoC2.*Overdue2/));
    // Each count is said once, on the tiles; the cards under them only name the page.
    expect(screen.getByTestId("governance-surfaces")).not.toHaveTextContent(/2 (open|pending|overdue)/);

    expect(screen.getByTestId("governance-surface-moc")).toHaveAttribute("href", "/governance/moc");
    expect(screen.getByTestId("governance-surface-model-gate")).toHaveAttribute("href", "/governance/model-gate");
  });

  it("names each card's destination without nesting another interactive control", async () => {
    render(<GovernancePage />);
    await waitFor(() => expect(screen.getByTestId("governance-summary")).toHaveTextContent("Open conflicts2"));

    const surfaces = [
      "conflicts",
      "quarantine",
      "moc",
      "sla",
      "circuit-breaker",
      "model-gate",
    ].map((key) => screen.getByTestId(`governance-surface-${key}`));
    const ctas = surfaces.map((surface) => surface.lastElementChild?.textContent?.trim());

    expect(ctas).toEqual([
      "Review conflicts",
      "Review inputs",
      "Review changes",
      "Inspect decisions",
      "Inspect the breaker",
      "Review model validation",
    ]);
    expect(new Set(ctas).size).toBe(surfaces.length);
    for (const surface of surfaces) {
      expect(surface).toHaveProperty("tagName", "A");
      expect(surface).not.toHaveAttribute("tabindex", "-1");
      expect(surface.querySelectorAll("a, button")).toHaveLength(0);
    }
  });

  it("shows the query total, not the page length, when the queue is longer than one page", async () => {
    mocks.totals["status=open"] = 250;
    render(<GovernancePage />);
    await waitFor(() => expect(screen.getByTestId("governance-summary")).toHaveTextContent("Open conflicts250"));
    mocks.totals["status=open"] = 2;
  });

  it("shows no counts and offers a retry when the live counts fail", async () => {
    mocks.fail = true;
    render(<GovernancePage />);
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("Could not load the live counts"));
    expect(screen.getByRole("button", { name: "Retry" })).toBeInTheDocument();
    expect(screen.getByTestId("governance-surface-conflicts")).toHaveTextContent("Review conflicts");
    expect(screen.getByTestId("governance-surface-conflicts")).not.toHaveTextContent(/\d/);
    mocks.fail = false;
  });
});
