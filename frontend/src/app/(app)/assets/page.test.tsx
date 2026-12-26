import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { AssetSummary } from "@/lib/types";
import AssetsPage from "./page";

const mocks = vi.hoisted(() => ({ getAssets: vi.fn(), push: vi.fn(), replace: vi.fn() }));

// getToken is pulled in transitively (useRole -> getMe -> getToken). A whole-module mock that
// omits it leaves it undefined, and the effect throws as an unhandled rejection — the tests still
// pass, which is exactly what makes it dangerous: a real failure in the same effect would be
// invisible for the same reason.
vi.mock("@/lib/api", () => ({ getAssets: mocks.getAssets, getToken: vi.fn(() => null) }));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: mocks.push, replace: mocks.replace }),
  usePathname: () => "/assets",
  useSearchParams: () => new URLSearchParams(),
}));

function asset(i: number, over: Partial<AssetSummary> = {}): AssetSummary {
  return {
    asset_id: `A-${i}`, name: `Asset ${i}`, equipment_class: "Rotating equipment",
    criticality: "critical", site_id: "SITE-A",
    // GET /assets/ returns these on every row now (0 when the asset has none), so the
    // fixture carries them too — a factory that omits them stops matching the API.
    open_work_orders_count: 0, compliance_gap_count: 0,
    ...over,
  };
}

function respond(items: AssetSummary[]) {
  mocks.getAssets.mockResolvedValue({ data: { items, total: items.length, limit: 100, offset: 0 }, source: "live" });
}

/** The page, once its read has answered. */
async function open() {
  render(<AssetsPage />);
  await screen.findByTestId("assets-workspace");
}

describe("AssetsPage", () => {
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it("paginates a 10k registry to at most 25 rendered rows with class pills", async () => {
    respond(Array.from({ length: 10_000 }, (_, i) => asset(i)));

    await open();

    expect(document.querySelectorAll("tbody tr").length).toBeLessThanOrEqual(25);
    expect(screen.getByText(/Showing 1–25 of 10,000/)).toBeInTheDocument();
    expect(screen.getByTestId("assets-summary")).toHaveTextContent("Rotating equipment");
  });

  it("shows open work orders and compliance gaps per asset, muting zeroes", async () => {
    respond([asset(1, { asset_id: "P-101", open_work_orders_count: 3, compliance_gap_count: 2 }), asset(2, { asset_id: "V-247" })]);

    await open();

    expect(screen.getByRole("columnheader", { name: /Open WOs/ })).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: /Compliance gaps/ })).toBeInTheDocument();
    const row = screen.getByText("P-101").closest("tr")!;
    expect(row).toHaveTextContent("3");
    expect([...row.querySelectorAll("td")].at(-1)).toHaveClass("text-right");
    expect(row.querySelector(".text-danger")).toHaveTextContent("2");
    expect(screen.getByText("V-247").closest("tr")!.querySelector(".text-danger")).toBeNull();
  });

  it("filters the registry and routes row clicks to the asset detail", async () => {
    respond([
      asset(1, { asset_id: "P-101", name: "Feed pump", criticality: "safety_critical" }),
      asset(2, { asset_id: "V-247", name: "Isolation valve", equipment_class: "Valve" }),
    ]);

    await open();

    fireEvent.change(screen.getByRole("searchbox", { name: "Search assets" }), { target: { value: "valve" } });
    await waitFor(() => expect(screen.queryByText("Feed pump")).not.toBeInTheDocument());
    expect(screen.getByText("Isolation valve")).toBeInTheDocument();
    expect(screen.getByText("1 of 2 assets")).toBeInTheDocument();

    fireEvent.click(screen.getByText("Isolation valve").closest("tr")!);
    expect(mocks.push).toHaveBeenCalledWith("/assets/V-247");
  });

  it("humanises equipment class rather than printing the raw key", async () => {
    respond([asset(1, { equipment_class: "he-3xx_series" })]);

    await open();

    expect(screen.queryByText(/he-3xx_series/)).not.toBeInTheDocument();
    expect(screen.getAllByText("HE-3xx series").length).toBeGreaterThan(0);
  });

  it("renders the asset id as a link colour, not the brand accent", async () => {
    respond([asset(1, { asset_id: "HE-301" })]);

    await open();

    expect(screen.getByText("HE-301")).toHaveClass("text-link");
    expect(screen.getByText("HE-301")).not.toHaveClass("text-accent");
  });

  it("separates the registered total from the per-class breakdown", async () => {
    respond([asset(1), asset(2, { equipment_class: "Valve" })]);

    await open();

    expect(screen.getByTestId("kpi-total")).toHaveTextContent("Registered assets");
    expect(screen.getByTestId("kpi-total")).toHaveTextContent("2");
    expect(screen.getByTestId("kpi-total")).not.toHaveTextContent("By equipment class");
  });

  it("does not render a single-value Site column", async () => {
    respond([asset(1)]);

    await open();

    expect(screen.queryByRole("columnheader", { name: /^site$/i })).not.toBeInTheDocument();
  });

  it("shows the tailored empty state", async () => {
    respond([]);
    await open();
    expect(screen.getByText("No assets registered yet")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Register assets" })).toHaveAttribute("href", "/assets/register");
    // Register and identity confirmation are separate pages; register must not land on the review queues.
    expect(await screen.findByRole("link", { name: "Register asset" })).toHaveAttribute("href", "/assets/register");
  });

  // The only way out of a no-match search used to be a small "Clear" in the toolbar.
  it("offers Clear filters when nothing matches", async () => {
    respond([asset(1, { asset_id: "P-101" })]);
    await open();

    fireEvent.change(screen.getByRole("searchbox", { name: "Search assets" }), { target: { value: "zzz" } });
    expect(await screen.findByText("No assets match these filters.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Clear filters" }));
    expect(mocks.replace).toHaveBeenLastCalledWith("/assets", { scroll: false });
    expect(await screen.findByText("P-101")).toBeInTheDocument();
  });

  it("searches the labels users see and keeps the query in the URL", async () => {
    respond([
      asset(1, { asset_id: "V-1", equipment_class: "pressure_vessel" }),
      asset(2, { asset_id: "P-1", equipment_class: "pump", criticality: "safety_critical" }),
    ]);
    await open();

    fireEvent.change(screen.getByRole("searchbox", { name: "Search assets" }), { target: { value: "pressure vessel" } });
    await waitFor(() => expect(screen.getByText("1 of 2 assets")).toBeInTheDocument());
    expect(mocks.replace).toHaveBeenLastCalledWith("/assets?q=pressure+vessel", { scroll: false });
    // The asset id is a real link, reachable by keyboard.
    expect(screen.getByRole("link", { name: "V-1" })).toHaveAttribute("href", "/assets/V-1");
  });
});
