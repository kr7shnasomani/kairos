import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { getPlantState } from "@/lib/api";
import { getMe } from "@/lib/auth";
import PlantStatePage from "./page";

vi.mock("@/lib/auth", () => ({ getMe: vi.fn().mockResolvedValue({ user_id: "U-1", email: "admin@kairos.test", role: "admin", site_id: "SITE-A" }) }));
vi.mock("@/lib/api", () => ({
  getPlantState: vi.fn().mockResolvedValue({ data: { site_id: "SITE-A", state: "normal", set_by: "admin@kairos.test", set_at: "2026-07-15T08:00:00Z" }, source: "live" }),
  setPlantState: vi.fn(),
}));

describe("PlantStatePage", () => {
  afterEach(cleanup);

  it("uses a responsive operating-state control workspace", async () => {
    render(<PlantStatePage />);
    await waitFor(() => expect(screen.getAllByText(/Every brief is delivered, up to six per operator an hour/).length).toBeGreaterThan(0));

    expect(screen.getByTestId("plant-state-workspace")).toHaveClass("max-w-[1400px]");
    expect(screen.getByTestId("plant-state-layout")).toHaveClass("lg:grid-cols-[minmax(0,1fr)_300px]");
    expect(screen.getByTestId("plant-state-control")).toHaveTextContent("Transition to");
    // The page sits inside the shell's <main>; a second one is invalid.
    expect(screen.getByTestId("plant-state-control").tagName).toBe("DIV");
    expect(screen.getByTestId("plant-state-context")).toHaveTextContent("SITE-A");
    expect(screen.getByRole("button", { name: /Turnaround/ })).toHaveClass("min-h-[96px]");
    // The copy says what the state does to briefs and nothing it does not do.
    expect(screen.getByRole("button", { name: /Turnaround/ })).toHaveTextContent("Only critical and permit-to-work briefs are delivered.");
    expect(document.body).not.toHaveTextContent(/automation|ingestion|interlock/i);
  });

  it("names the site, and offers no transitions while the current state is unknown", async () => {
    vi.mocked(getPlantState).mockResolvedValueOnce({ data: { site_id: "SITE_DEMO", site_name: "Bharuch Complex", state: "shutdown" }, source: "live" });
    vi.mocked(getMe).mockResolvedValueOnce({ user_id: "U-1", role: "admin", site_id: "SITE_DEMO" } as never);
    render(<PlantStatePage />);
    await waitFor(() => expect(screen.getByTestId("plant-state-context")).toHaveTextContent("Bharuch Complex"));
    cleanup();

    vi.mocked(getPlantState).mockRejectedValueOnce(new Error("down"));
    render(<PlantStatePage />);
    await screen.findByText("Couldn't load the current state.");
    expect(screen.queryByText("Transition to")).toBeNull();
    expect(screen.queryByText(/require the/)).toBeNull();
  });
});
