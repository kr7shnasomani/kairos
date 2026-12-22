import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { BlastRadiusPanel } from "./blast-radius-panel";

const mocks = vi.hoisted(() => ({ getBlastRadius: vi.fn() }));
vi.mock("@/lib/api", () => ({ getBlastRadius: mocks.getBlastRadius }));
vi.mock("@/components/use-role", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/components/use-role")>()),
  useRole: () => "engineer",
}));

describe("BlastRadiusPanel", () => {
  // The canvas still observes its size while it unmounts, so the stand-in goes last.
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it("lists what relies on the document, with the same controls as the knowledge graph", async () => {
    vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
    const items = ["Pump A", "Halden"].map((description, i) => ({
      item_id: `i${i}`, item_type: "asset", description, asset_id: null, flagged_for_review: i === 1,
    }));
    mocks.getBlastRadius.mockResolvedValue({ data: { document_id: "DOC-1", affected_count: 2, items, generated_at: "" } });
    render(<BlastRadiusPanel documentId="DOC-1" />);

    expect(await screen.findAllByRole("listitem")).toHaveLength(2);
    for (const name of ["Zoom In", "Zoom Out", "Fit", "Rearrange", "Full screen"]) {
      expect(screen.getByRole("button", { name })).toBeInTheDocument();
    }
    expect(screen.getAllByText("Unverified")).toHaveLength(1);
  });
});
