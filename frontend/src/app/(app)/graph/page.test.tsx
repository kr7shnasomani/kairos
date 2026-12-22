import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import GraphPage from "./page";

const mocks = vi.hoisted(() => ({ getKnowledgeGraph: vi.fn(), replace: vi.fn(), demo: false }));

// A URL the page can change and re-read, so asset and date changes go through the address bar as in the app.
const nav = vi.hoisted(() => {
  let qs = new URLSearchParams();
  const subs = new Set<() => void>();
  return {
    get: () => qs,
    set: (s: string) => { qs = new URLSearchParams(s); subs.forEach((f) => f()); },
    subscribe: (f: () => void) => { subs.add(f); return () => { subs.delete(f); }; },
  };
});

vi.mock("@/lib/api", () => ({
  getKnowledgeGraph: mocks.getKnowledgeGraph,
  isNotFound: (e: unknown) => (e as { status?: number })?.status === 404,
}));
vi.mock("@/components/use-role", () => ({ useIsDemo: () => mocks.demo }));
vi.mock("@/components/knowledge-graph", () => ({
  GraphCanvas: ({ assetId, state }: { assetId: string; state: { status: string } }) => (
    <div data-testid="knowledge-graph" data-asset={assetId} data-status={state.status} />
  ),
  GRAPH_KINDS: [{ kind: "Asset", icon: "cube" }],
  relationshipLabel: (s: string) => s.toLowerCase(),
  utcDay: (s: string | null) => (s ? s.slice(0, 10) : "Not recorded"),
}));
vi.mock("next/navigation", async () => {
  const React = await import("react");
  return {
    useRouter: () => ({ replace: (url: string) => { mocks.replace(url); nav.set(url.split("?")[1] ?? ""); } }),
    usePathname: () => "/graph",
    useSearchParams: () => React.useSyncExternalStore(nav.subscribe, nav.get),
  };
});

const fact = { structural: false as const, authority_level: 2, verification_status: "verified" as const, valid_from: "2024-01-01T00:00:00Z", valid_to: "9999-12-31T23:59:59Z", document_id: "DOC-1", confidence: 0.94 };
const graph = {
  asset_id: "EQ-101",
  requested_id: "P-101",
  as_of: "now",
  excluded_test_documents: 0,
  nodes: [
    { id: "EQ-101", label: "EQ-101", kind: "Asset", properties: {} },
    { id: "DOC-1", label: "Seal procedure", kind: "Document", properties: {} },
    { id: "EV-1", label: "Seal alarm", kind: "Event", properties: {} },
  ],
  edges: [
    { id: "E-1", source: "EQ-101", target: "DOC-1", label: "DOCUMENTED_BY", ...fact },
    { id: "E-2", source: "EQ-101", target: "EV-1", label: "OCCURRED_ON", structural: true as const, authority_level: null, verification_status: null, valid_from: null, valid_to: null, document_id: null, confidence: null },
  ],
};

describe("GraphPage", () => {
  beforeEach(() => nav.set(""));
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
    mocks.demo = false;
  });

  it("fetches the graph once and shares it with the tiles, the canvas and the relationship list", async () => {
    nav.set("asset=DEMO-P-1101A");
    mocks.getKnowledgeGraph.mockResolvedValue({ data: { ...graph, asset_id: "DEMO-P-1101A", requested_id: "DEMO-P-1101A" }, source: "live" });
    render(<GraphPage />);

    expect(await screen.findByTestId("graph-workspace")).toHaveClass("max-w-[1400px]");
    await waitFor(() => expect(screen.getByTestId("graph-summary")).toHaveTextContent("3 nodes"));
    expect(screen.getByTestId("graph-summary")).toHaveTextContent("2 relationships");
    expect(screen.getByTestId("knowledge-graph")).toHaveAttribute("data-asset", "DEMO-P-1101A");
    expect(mocks.getKnowledgeGraph).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("table")).toHaveTextContent("Seal procedure");
  });

  it("opens empty and fetches nothing until an asset is chosen", async () => {
    render(<GraphPage />);

    expect(await screen.findByText("Enter an asset ID, or pick a quick view, to load its graph.")).toBeInTheDocument();
    expect(screen.getByTestId("graph-summary")).toHaveTextContent("Pick an asset below");
    expect(screen.queryByTestId("knowledge-graph")).not.toBeInTheDocument();
    expect(mocks.getKnowledgeGraph).not.toHaveBeenCalled();
  });

  it("opens the demo on an asset with a full graph, unless the URL names another", async () => {
    mocks.demo = true;
    mocks.getKnowledgeGraph.mockResolvedValue({ data: { ...graph, asset_id: "DEMO-P-1101A", requested_id: "DEMO-P-1101A" }, source: "live" });
    render(<GraphPage />);
    await waitFor(() => expect(mocks.getKnowledgeGraph).toHaveBeenCalledWith("DEMO-P-1101A", undefined));

    nav.set("asset=V-247");
    await waitFor(() => expect(mocks.getKnowledgeGraph).toHaveBeenLastCalledWith("V-247", undefined));
  });

  it("opens the asset and date named in the URL, as the asset page's Open full graph link does", async () => {
    nav.set("asset=PG-18&as_of=2025-06-01");
    mocks.getKnowledgeGraph.mockResolvedValue({ data: { ...graph, asset_id: "PG-18", requested_id: "PG-18" }, source: "live" });
    render(<GraphPage />);

    await waitFor(() => expect(mocks.getKnowledgeGraph).toHaveBeenCalledWith("PG-18", "2025-06-01"));
    expect(screen.getByLabelText("Asset ID")).toHaveValue("PG-18");
    expect(screen.getByTestId("graph-summary")).toHaveTextContent("As known on 2025-06-01");
  });

  it("writes a new asset and date back to the URL", async () => {
    mocks.getKnowledgeGraph.mockResolvedValue({ data: graph, source: "live" });
    render(<GraphPage />);

    fireEvent.click(await screen.findByRole("button", { name: "V-247" }));
    expect(mocks.replace).toHaveBeenLastCalledWith("/graph?asset=V-247");
    fireEvent.change(screen.getByLabelText("As of (time travel)"), { target: { value: "2010-01-01" } });
    expect(mocks.replace).toHaveBeenLastCalledWith("/graph?asset=V-247&as_of=2010-01-01");
    await waitFor(() => expect(mocks.getKnowledgeGraph).toHaveBeenLastCalledWith("V-247", "2010-01-01"));
  });

  it("names the asset a typed tag resolved to", async () => {
    nav.set("asset=P-101");
    mocks.getKnowledgeGraph.mockResolvedValue({ data: graph, source: "live" });
    render(<GraphPage />);

    expect(await screen.findByText("P-101 is a tag for EQ-101")).toBeInTheDocument();
  });

  it("says an unknown asset was not found, with no retry", async () => {
    nav.set("asset=NOPE-999");
    mocks.getKnowledgeGraph.mockRejectedValue(Object.assign(new Error("Asset 'NOPE-999' not found"), { status: 404 }));
    render(<GraphPage />);

    expect(await screen.findByText("Not found")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Retry" })).not.toBeInTheDocument();
  });

  it("says when nothing was known about the asset on the chosen date", async () => {
    nav.set("asset=EQ-101&as_of=2010-01-01");
    mocks.getKnowledgeGraph.mockResolvedValue({ data: { ...graph, requested_id: "EQ-101", nodes: graph.nodes.slice(0, 1), edges: [] }, source: "live" });
    render(<GraphPage />);

    expect(await screen.findByText("Nothing was recorded about EQ-101 by 2010-01-01.")).toBeInTheDocument();
  });
});
