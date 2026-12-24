import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import CoveragePage from "./page";

const mocks = vi.hoisted(() => ({ role: "engineer" as string, excluded: 0 }));

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }), usePathname: () => "/overview/coverage" }));

vi.mock("@/lib/api", () => {
  const rows = [
    // Already weakest-first, as the fetcher sorts them.
    { asset_id: "XV-204", name: "Secondary Bleed Valve", equipment_class: "valve_isolation", criticality: "non_critical", facts: 0, authoritative_facts: 0, verified_facts: 0, documents: 0, pending_quarantine: 0 },
    { asset_id: "EQ-101", name: "Centrifugal Feed Pump", equipment_class: "rotating_centrifugal_pump", criticality: "critical", facts: 1, authoritative_facts: 2, verified_facts: 0, documents: 4, pending_quarantine: 21 },
    { asset_id: "HE-301", name: "Shell and Tube Heat Exchanger", equipment_class: "he-3xx_series", criticality: "critical", facts: 0, authoritative_facts: 2, verified_facts: 0, documents: 5, pending_quarantine: 4 },
  ];
  return {
    getAssetCoverage: vi.fn(async () => ({ data: { items: rows, excluded_test_assets: mocks.excluded }, source: "live" })),
  };
});
vi.mock("@/components/use-role", async () => {
  const real = await vi.importActual<typeof import("@/components/use-role")>("@/components/use-role");
  return { routeAllowed: real.routeAllowed, useRole: () => mocks.role };
});

describe("CoveragePage", () => {
  afterEach(() => {
    cleanup();
    mocks.role = "engineer";
    mocks.excluded = 0;
  });

  it("renders a row per asset in the order the fetcher sorted, weakest first", async () => {
    render(<CoveragePage />);
    // Scope to the table: asset ids also appear as chips in the blind-spot panel above it.
    const table = await screen.findByRole("table");
    const rows = within(table).getAllByRole("row").slice(1); // drop the header
    expect(rows).toHaveLength(3);
    expect(rows[0]).toHaveTextContent("XV-204");
    expect(rows[2]).toHaveTextContent("HE-301");
  });

  it("calls out blind spots: an asset with no documents or no authoritative source", async () => {
    render(<CoveragePage />);
    const panel = await screen.findByTestId("coverage-blind-spots");
    // HE-301 has no facts but has documents and an authoritative source, so it is not blind.
    expect(panel).toHaveTextContent("XV-204");
    expect(panel).not.toHaveTextContent("HE-301");
    expect(within(panel).getByRole("link", { name: "XV-204" })).toHaveClass("min-h-8", "text-link");
  });

  it("keeps the Verified column visible even though it reads zero everywhere", async () => {
    // Hiding it would hide the finding: promotion through the quarantine gate is human-only,
    // and nothing has been promoted. A missing column would read as "not measured".
    render(<CoveragePage />);
    const table = await screen.findByRole("table");
    expect(within(table).getByRole("columnheader", { name: /Verified/i })).toBeInTheDocument();
  });

  it("finds an asset by ID or name", async () => {
    render(<CoveragePage />);
    const table = await screen.findByRole("table");
    fireEvent.change(screen.getByRole("textbox", { name: "Find an asset" }), { target: { value: "heat exchanger" } });
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows).toHaveLength(1);
    expect(rows[0]).toHaveTextContent("HE-301");
  });

  it("says how many test assets it left out", async () => {
    mocks.excluded = 2;
    render(<CoveragePage />);
    expect(await screen.findByText(/and so are 2 test assets/)).toBeInTheDocument();
  });

  it("links back to Overview only for a role that can open it", async () => {
    mocks.role = "field_worker";
    render(<CoveragePage />);
    await screen.findByRole("table");
    expect(screen.queryByRole("link", { name: "Overview" })).not.toBeInTheDocument();
  });
});
