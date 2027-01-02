import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import AssetDetailPage from "./page";

const mocks = vi.hoisted(() => ({ getAssetDetail: vi.fn() }));

vi.mock("@/lib/api", () => ({ getAssetDetail: mocks.getAssetDetail }));
const auth = vi.hoisted(() => ({ getMe: vi.fn() }));
vi.mock("@/lib/auth", () => auth);
vi.mock("./asset-search", () => ({ AssetSearch: () => <div>Asset search</div> }));
vi.mock("./hierarchy-panel", () => ({ HierarchyPanel: () => <div>Hierarchy</div> }));
vi.mock("@/components/lazy", () => ({
  KnowledgeGraph: ({ assetId }: { assetId: string }) => <div data-testid="knowledge-graph">{assetId}</div>,
}));

describe("AssetDetailPage", () => {
  beforeEach(() => auth.getMe.mockResolvedValue({ user_id: "u", role: "engineer", site_id: "SITE_001" }));
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it("uses a responsive reference-style detail hierarchy", async () => {
    mocks.getAssetDetail.mockResolvedValue({
      source: "live",
      data: {
        asset_id: "P-207",
        name: "Primary feed pump",
        equipment_class: "centrifugal_pump",
        criticalityLabel: "Critical",
        criticalityTone: "caution",
        parent: "TRAIN-A",
        open_work_orders: 4,
        compliance_gaps: 1,
        last_inspection: "2026-06-18",
        aliases: ["Pump-207", "P207-A"],
        knowledge: [{
          claim: "Seal inspection is required every 90 days.",
          authority_level: 2,
          verification: "verified",
          source_doc: "SOP-PUMP-04",
          relationship: "HAS_REQUIREMENT",
          relationshipLabel: "Has requirement",
        }],
      },
    });

    render(await AssetDetailPage({ params: Promise.resolve({ id: "P-207" }) }));

    expect(mocks.getAssetDetail).toHaveBeenCalledWith("P-207");
    expect(screen.getByTestId("asset-detail-workspace")).toHaveClass("max-w-[1400px]");
    expect(screen.getByTestId("asset-summary")).toHaveClass("rounded-xl", "bg-surface");
    expect(screen.getByTestId("asset-detail-columns")).toHaveClass("fluid-tile-pair");
    expect(screen.getByTestId("asset-detail-columns")).not.toHaveClass("lg:items-start");
    expect(screen.getByRole("heading", { name: "Primary feed pump" })).toBeInTheDocument();
    expect(screen.getByText("Seal inspection is required every 90 days.")).toBeInTheDocument();
    expect(screen.getByText("Pump-207")).toBeInTheDocument();
    expect(screen.getByTestId("knowledge-graph")).toHaveTextContent("P-207");
  });

  it.each([["PUB-CINIZA-P-5A", 1], ["EQ-101", 0]])("labels a real plant's public record: %s", async (asset_id, labels) => {
    mocks.getAssetDetail.mockResolvedValue({
      source: "live",
      data: { asset_id, name: "Charge pump", equipment_class: "pump", criticalityLabel: "Critical", criticalityTone: "caution", aliases: [], knowledge: [] },
    });
    render(await AssetDetailPage({ params: Promise.resolve({ id: asset_id }) }));
    expect(screen.queryAllByText("Real public record")).toHaveLength(labels);
  });

  it("says a failed knowledge or alias lookup failed, instead of showing none", async () => {
    mocks.getAssetDetail.mockResolvedValue({
      source: "live",
      data: {
        asset_id: "P-207", name: "Primary feed pump", equipment_class: "centrifugal_pump",
        criticalityLabel: "Critical", criticalityTone: "caution", parent: null,
        open_work_orders: 0, compliance_gaps: 0, last_inspection: null,
        aliases: null, knowledge: null,
      },
    });

    render(await AssetDetailPage({ params: Promise.resolve({ id: "P-207" }) }));

    expect(screen.getByText("Could not load the knowledge for this asset")).toBeInTheDocument();
    expect(screen.getByText("Aliases could not be loaded")).toBeInTheDocument();
    expect(screen.queryByText(/Nothing is linked to this asset yet/)).not.toBeInTheDocument();
  });

  const withDocs = {
    source: "live",
    data: {
      asset_id: "P-207", name: "Primary feed pump", equipment_class: "centrifugal_pump",
      criticalityLabel: "Critical", criticalityTone: "caution", parent: null,
      open_work_orders: 0, compliance_gaps: 0, last_inspection: null, aliases: [],
      knowledge: [
        { claim: "pump-manual.pdf", authority_level: 3, verification: "unverified", source_doc: "DOC-1", relationship: "HAS_PROCEDURE", relationshipLabel: "Has procedure" },
        { claim: "Seal datasheet", authority_level: 3, verification: "verified", source_doc: "DOC-2", relationship: "DOCUMENTED_BY", relationshipLabel: "Documented by" },
      ],
    },
  };

  // A field worker cannot open /documents; the titles used to vanish with the links, leaving bare badges.
  it("keeps linked-document titles as text for a role that cannot open documents", async () => {
    auth.getMe.mockResolvedValue({ user_id: "u", role: "field_worker", site_id: "SITE_001" });
    mocks.getAssetDetail.mockResolvedValue(withDocs);

    render(await AssetDetailPage({ params: Promise.resolve({ id: "P-207" }) }));

    expect(await screen.findByText("Seal datasheet")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Seal datasheet" })).not.toBeInTheDocument();
  });

  const limit = (over: object, value: Partial<{ value: string; restated: boolean; differs: boolean }> = {}) => ({
    claim: "Max operating pressure", relationshipLabel: "Max operating pressure", relationship: "MAX_OPERATING_PRESSURE",
    authority_level: 3, verification: "unverified", source_doc: "DOC-2", ...over,
    limit: { value: "18.5 bar", restated: false, differs: false, ...value },
  });

  it("shows limits in a section of their own, disagreements first, and leaves them out of the facts", async () => {
    mocks.getAssetDetail.mockResolvedValue({ ...withDocs, data: { ...withDocs.data, knowledge: [
      ...withDocs.data.knowledge,
      limit({ relationshipLabel: "Design pressure" }, { value: "24 barg" }),
      limit({ source_doc: "DOC-9" }, { restated: true }),
      limit({}, { value: "16.2 bar", differs: true }),
    ] } });

    render(await AssetDetailPage({ params: Promise.resolve({ id: "P-207" }) }));

    const rows = within(screen.getByTestId("asset-limits")).getAllByRole("listitem");
    expect(rows).toHaveLength(3);
    expect(rows[0]).toHaveTextContent("Max operating pressure16.2 bar");
    expect(rows[0]).toHaveTextContent("Sources disagree");
    expect(rows[0]).not.toHaveTextContent("Unverified");
    // The title of a linked document when there is one, else its id.
    expect(await within(rows[0]).findByRole("link", { name: "Seal datasheet" })).toHaveAttribute("href", "/documents/DOC-2");
    expect(rows[1]).toHaveTextContent("Design pressure24 barg");
    expect(rows[2]).toHaveTextContent("Repeated by a report");
    expect(rows[2]).toHaveTextContent("DOC-9");
    expect(screen.getByText("1 fact, 1 document")).toBeInTheDocument();
  });

  it("caps a long list of limits, and has no section without one", async () => {
    mocks.getAssetDetail.mockResolvedValue({ ...withDocs, data: { ...withDocs.data, knowledge: Array.from({ length: 8 }, (_, i) => limit({}, { value: `${i} bar` })) } });
    render(await AssetDetailPage({ params: Promise.resolve({ id: "P-207" }) }));
    const panel = screen.getByTestId("asset-limits");
    expect(within(panel).getAllByRole("listitem")).toHaveLength(6);
    fireEvent.click(within(panel).getByRole("button", { name: "Show all 8" }));
    expect(within(panel).getAllByRole("listitem")).toHaveLength(8);
    cleanup();

    mocks.getAssetDetail.mockResolvedValue(withDocs);
    render(await AssetDetailPage({ params: Promise.resolve({ id: "P-207" }) }));
    expect(screen.queryByTestId("asset-limits")).not.toBeInTheDocument();
  });

  it("names a fact's relationship and links its source for a role that can open it", async () => {
    mocks.getAssetDetail.mockResolvedValue(withDocs);

    render(await AssetDetailPage({ params: Promise.resolve({ id: "P-207" }) }));

    const fact = screen.getByText("pump-manual.pdf").closest("article")!;
    expect(fact).toHaveTextContent("Has procedure: pump-manual.pdf");
    expect(await within(fact).findByRole("link", { name: "DOC-1" })).toHaveAttribute("href", "/documents/DOC-1");
    expect(await screen.findByRole("link", { name: "Seal datasheet" })).toHaveAttribute("href", "/documents/DOC-2");
  });
});
