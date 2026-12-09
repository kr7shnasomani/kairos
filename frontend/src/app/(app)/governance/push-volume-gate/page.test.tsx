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
    expect(screen.getByText("Asha Rao")).toBeInTheDocument();
    expect(screen.getByText("Last 30 days, 12 exempt")).toBeInTheDocument();
    expect(screen.getByText("2026-07-14 10:00")).toBeInTheDocument();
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
