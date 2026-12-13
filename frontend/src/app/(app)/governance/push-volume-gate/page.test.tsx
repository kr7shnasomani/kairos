import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import PushVolumeGatePage from "./page";

const mocks = vi.hoisted(() => ({ getPushVolumeGate: vi.fn(), replace: vi.fn(), query: "" }));

vi.mock("@/lib/api", () => ({ getPushVolumeGate: mocks.getPushVolumeGate }));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: mocks.replace }),
  usePathname: () => "/governance/push-volume-gate",
  useSearchParams: () => new URLSearchParams(mocks.query),
}));

window.matchMedia = ((query: string) => ({
  matches: false, media: query, addEventListener: () => {}, removeEventListener: () => {},
})) as unknown as typeof window.matchMedia;

const gate = (over: Record<string, unknown> = {}) => ({
  source: "live",
  data: {
    window_days: 30, ceiling_per_operator_per_hour: 6, peak_per_operator_per_hour: 8, breach_count: 1,
    breaches: [{ recipient_user_id: "3f2504e0-4f89-11d3-9a0c-0305e82c3301", recipient_name: "Asha Rao", hour: "2026-07-14T10", count: 8 }],
    operators: [
      { recipient_user_id: "3f2504e0-4f89-11d3-9a0c-0305e82c3301", recipient_name: "Asha Rao", briefs: 31, exempt: 2, peak_per_hour: 8, busiest_hour: "2026-07-14T10" },
      { recipient_user_id: "unknown", recipient_name: null, briefs: 3, exempt: 3, peak_per_hour: 0, busiest_hour: null },
    ],
    operator_count: 2,
    briefs_delivered: 140, exempt_briefs: 12, within_eemua_norms: false, current_phase: 3, enforcement: "advisory_only", ...over,
  },
});

describe("PushVolumeGatePage", () => {
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
    mocks.query = "";
  });

  it("reports a breach with the operator-hour that caused it", async () => {
    mocks.getPushVolumeGate.mockResolvedValue(gate());
    render(<PushVolumeGatePage />);

    expect(await screen.findByText("Ceiling breached")).toBeInTheDocument();
    // A name, not the auth UUID.
    expect(screen.getAllByText("Asha Rao")).toHaveLength(2); // the breach row and her operator row
    expect(screen.getByText("Last 30 days, 12 exempt")).toBeInTheDocument();
    expect(screen.getAllByText("2026-07-14 10:00")).toHaveLength(2);
    expect(mocks.getPushVolumeGate).toHaveBeenCalledWith(30);
  });

  it("refetches when the window changes", async () => {
    mocks.getPushVolumeGate.mockResolvedValue(gate({ within_eemua_norms: true, breach_count: 0, breaches: [], peak_per_operator_per_hour: 3 }));
    render(<PushVolumeGatePage />);

    expect(await screen.findByText("Within EEMUA 191 norms")).toBeInTheDocument();
    fireEvent.change(screen.getByRole("combobox"), { target: { value: "7" } });
    // The window goes into the URL, so a reload keeps it.
    expect(mocks.replace).toHaveBeenCalledWith("/governance/push-volume-gate?days=7", { scroll: false });
  });

  it("lists each operator's real figures when the ceiling holds, with no empty breach table", async () => {
    mocks.getPushVolumeGate.mockResolvedValue(gate({ within_eemua_norms: true, breach_count: 0, breaches: [], peak_per_operator_per_hour: 2,
      operators: [{ recipient_user_id: "op-1", recipient_name: "Ravi Solanki", briefs: 9, exempt: 1, peak_per_hour: 2, busiest_hour: "2026-12-01T10" }] }));
    render(<PushVolumeGatePage />);

    expect(await screen.findByText("Ravi Solanki")).toBeInTheDocument();
    expect(screen.getByText("Briefs per operator")).toBeInTheDocument();
    expect(screen.getAllByText("2/h")).toHaveLength(2); // the peak KPI and his row
    expect(screen.getByText("2026-12-01 10:00")).toBeInTheDocument();
    expect(screen.queryByText("Operator-hours over the ceiling")).not.toBeInTheDocument();
  });

  it("names an operator with no account Unassigned and marks exempt-only operators", async () => {
    mocks.getPushVolumeGate.mockResolvedValue(gate());
    render(<PushVolumeGatePage />);

    expect(await screen.findByText("Unassigned")).toBeInTheDocument();
    expect(screen.getByText("Exempt briefs only")).toBeInTheDocument();
  });

  it("shows a site's shared queue as a queue, not as an operator", async () => {
    mocks.getPushVolumeGate.mockResolvedValue(gate({ breach_count: 0, breaches: [], operator_count: 1,
      operators: [{ recipient_user_id: "site-SITE_A", recipient_name: null, briefs: 4, exempt: 0, peak_per_hour: 2, busiest_hour: "2026-12-01T09" }] }));
    render(<PushVolumeGatePage />);

    expect(await screen.findByText("SITE_A site queue")).toBeInTheDocument();
    expect(screen.queryByText(/Operator site-/)).not.toBeInTheDocument();
  });

  it("reads the window from the URL", async () => {
    mocks.query = "days=90";
    mocks.getPushVolumeGate.mockResolvedValue(gate({ window_days: 90 }));
    render(<PushVolumeGatePage />);

    await waitFor(() => expect(mocks.getPushVolumeGate).toHaveBeenCalledWith(90));
  });

  it("says when the breach list is cut", async () => {
    mocks.getPushVolumeGate.mockResolvedValue(gate({ breach_count: 31 }));
    render(<PushVolumeGatePage />);

    expect(await screen.findByText("Showing the first 1 of 31 operator-hours.")).toBeInTheDocument();
  });
});
