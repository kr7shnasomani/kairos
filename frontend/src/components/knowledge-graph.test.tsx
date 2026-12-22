import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { KnowledgeGraph, buildRFEdges, buildRFNodes } from "./knowledge-graph";

const mocks = vi.hoisted(() => ({ getKnowledgeGraph: vi.fn(), getOtCoverage: vi.fn(), role: "engineer" as string }));

vi.mock("@/lib/api", () => ({
  getKnowledgeGraph: mocks.getKnowledgeGraph,
  getOtCoverage: mocks.getOtCoverage,
  isNotFound: (e: unknown) => (e as { status?: number })?.status === 404,
}));
vi.mock("@/components/use-role", async () => {
  const real = await vi.importActual<typeof import("@/components/use-role")>("@/components/use-role");
  return { routeAllowed: real.routeAllowed, useRole: () => mocks.role };
});

vi.mock("@/lib/graph-theme", () => {
  const tokens = {
    "--accent": "#2563eb",
    "--danger": "#dc2626",
    "--caution": "#d97706",
    "--muted": "#64748b",
    "--info": "#0284c7",
    "--verified": "#16a34a",
    "--surface": "#fff",
    "--line": "#e2e8f0",
  };
  return {
    arrowMarker: vi.fn(() => undefined),
    useCanvasTokens: () => tokens,
    CanvasGrid: () => null,
  };
});

vi.mock("@xyflow/react", async () => {
  const React = await import("react");
  return {
    ReactFlow: ({ nodes, onNodeClick, children }: { nodes: Array<{ id: string; data: unknown }>; onNodeClick: (event: unknown, node: unknown) => void; children: React.ReactNode }) => (
      <div>
        {nodes[0] && <button onClick={() => onNodeClick({}, nodes[0])}>Select graph node</button>}
        {nodes.map((n) => <div key={n.id} className="react-flow__node" data-id={n.id} tabIndex={0}>{n.id}</div>)}
        {children}
      </div>
    ),
    Background: () => null,
    Controls: () => null,
    Panel: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
    useReactFlow: () => ({ fitView: vi.fn(), getInternalNode: vi.fn(), getViewport: vi.fn(), setViewport: vi.fn() }),
    useNodesInitialized: () => true,
    Handle: () => null,
    Position: { Top: "top", Bottom: "bottom" },
    useNodesState: (initial: unknown[]) => {
      const [nodes, setNodes] = React.useState(initial);
      return [nodes, setNodes, vi.fn()];
    },
    useEdgesState: (initial: unknown[]) => {
      const [edges, setEdges] = React.useState(initial);
      return [edges, setEdges, vi.fn()];
    },
  };
});

describe("KnowledgeGraph", () => {
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it("uses a mobile-safe inspection panel with an accessible close target", async () => {
    mocks.getKnowledgeGraph.mockResolvedValue({
      source: "live",
      data: {
        asset_id: "P-101",
        as_of: "2026-07-15T00:00:00Z",
        nodes: [{ id: "P-101", label: "Pump P-101", kind: "Asset", properties: { site: "SITE-A" } }],
        edges: [],
      },
    });
    mocks.getOtCoverage.mockResolvedValue({ data: null, source: "live" });

    render(<KnowledgeGraph assetId="P-101" />);
    fireEvent.click(await screen.findByRole("button", { name: "Select graph node" }));

    const panel = screen.getByText("Pump P-101").closest("div.absolute");
    expect(panel).toHaveClass("inset-x-3", "bottom-3", "sm:right-3", "sm:top-3", "sm:w-72");
    expect(screen.getByRole("button", { name: "Close panel" })).toHaveClass("size-7", "pointer-coarse:before:-inset-2");
  });

  it("says instrumentation is not verified, never that the asset has no sensors", async () => {
    mocks.getKnowledgeGraph.mockResolvedValue({
      source: "live",
      data: {
        asset_id: "EQ-101",
        as_of: "now",
        nodes: [{ id: "EQ-101", label: "Pump EQ-101", kind: "Asset", properties: {} }],
        edges: [],
      },
    });
    mocks.getOtCoverage.mockResolvedValue({ source: "live", data: { coverage_type: "none", sensor_tags: [] } });

    // Typed as a tag: the badge asks about the canonical asset the graph resolved to.
    render(<KnowledgeGraph assetId="P-101" />);

    const badge = await screen.findByText("Instrumentation not verified");
    expect(badge.parentElement).toHaveClass("top-4", "left-4");
    expect(screen.queryByText("No sensor coverage")).not.toBeInTheDocument();
    expect(mocks.getOtCoverage).toHaveBeenCalledWith("EQ-101");
  });

  it("shows a node's details in words, links it where the role may go, and opens and closes from the keyboard", async () => {
    mocks.getKnowledgeGraph.mockResolvedValue({
      source: "live",
      data: {
        asset_id: "EV-1",
        as_of: "now",
        nodes: [{ id: "EV-1", label: "ptw generated", kind: "Event", properties: { event_type: "ptw_generated", occurred_at: "2026-11-22T02:42:35+00:00", created_at: "2026-10-03T16:54:54+00:00", event_id: "EV-1" } }],
        edges: [],
      },
    });
    mocks.getOtCoverage.mockResolvedValue({ data: null, source: "live" });

    render(<KnowledgeGraph assetId="EV-1" />);
    const node = await screen.findByText("EV-1", { selector: ".react-flow__node" });
    fireEvent.keyDown(node, { key: "Enter" });

    const panel = screen.getByRole("dialog", { name: "ptw generated" });
    expect(panel).toHaveTextContent("PTW generated");
    expect(panel).toHaveTextContent("2026-11-22 02:42 UTC");
    expect(panel).not.toHaveTextContent("event_id");
    expect(panel).not.toHaveTextContent("created_at");
    expect(screen.getByRole("link", { name: "Open event" })).toHaveAttribute("href", "/events/EV-1");

    fireEvent.keyDown(node, { key: "Escape" });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("offers no link to a page the role cannot open", async () => {
    mocks.role = "field_worker";
    mocks.getKnowledgeGraph.mockResolvedValue({
      source: "live",
      data: { asset_id: "EV-1", as_of: "now", nodes: [{ id: "EV-1", label: "Seal alarm", kind: "Event", properties: {} }], edges: [] },
    });
    mocks.getOtCoverage.mockResolvedValue({ data: null, source: "live" });

    render(<KnowledgeGraph assetId="EV-1" />);
    fireEvent.click(await screen.findByRole("button", { name: "Select graph node" }));
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Open event" })).not.toBeInTheDocument();
    mocks.role = "engineer";
  });

  it("says an unknown asset is not there, with no retry", async () => {
    mocks.getKnowledgeGraph.mockRejectedValue(Object.assign(new Error("not found"), { status: 404 }));
    render(<KnowledgeGraph assetId="NOPE-999" />);

    expect(await screen.findByText(/No asset with the ID NOPE-999/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Retry" })).not.toBeInTheDocument();
  });

  it("offers one retry when the graph fails to load", async () => {
    mocks.getKnowledgeGraph.mockRejectedValue(new Error("backend unreachable"));
    render(<KnowledgeGraph assetId="EQ-101" />);

    expect(await screen.findByRole("alert")).toHaveTextContent("Couldn't load the graph for EQ-101.");
    expect(screen.getAllByRole("button", { name: "Retry" })).toHaveLength(1);
  });
});

describe("buildRFNodes layout", () => {
  const edge = (id: string, source: string, target: string) => ({
    id, source, target, label: "X", structural: false as const, authority_level: 3, verification_status: "verified" as const,
    valid_from: "2025-01-01T00:00:00Z", valid_to: "9999-12-31T23:59:59Z", document_id: "", confidence: 1,
  });
  const node = (id: string, kind: string) => ({ id, label: id, kind, properties: {} });
  const docs = Array.from({ length: 12 }, (_, i) => node(`D${i}`, "Document"));
  const graph = {
    asset_id: "A", requested_id: "A", as_of: "now", excluded_test_documents: 0,
    nodes: [node("A", "Asset"), node("U", "Asset"), ...docs, node("P1", "Person"), node("O1", "Organisation"), node("A2", "Asset")],
    edges: [
      edge("u", "U", "A"),
      ...docs.map((d) => edge(`d-${d.id}`, "A", d.id)),
      edge("p1a", "D0", "P1"), edge("p1b", "D1", "P1"), edge("o1", "D6", "O1"), edge("a2", "A2", "D6"),
    ],
  };
  const pos = (nodes: ReturnType<typeof buildRFNodes>, id: string) => nodes.find((n) => n.id === id)!.position;

  const column = (nodes: ReturnType<typeof buildRFNodes>, id: string) => pos(nodes, id).x;
  // Each card is 196 by 68; the layout is built on those numbers.
  const overlaps = (a: { x: number; y: number }, b: { x: number; y: number }) => Math.abs(a.x - b.x) < 196 && Math.abs(a.y - b.y) < 68;

  it("reads left to right: events and equipment, the asset, its documents, then what those reach", () => {
    const nodes = buildRFNodes({
      ...graph,
      nodes: [...graph.nodes, node("E1", "Event"), node("V1", "Valve")],
      edges: [...graph.edges, edge("e1", "A", "E1"), edge("v1", "A", "V1")],
    });
    expect(pos(nodes, "A")).toEqual({ x: -98, y: -34 });
    expect(column(nodes, "E1")).toBeLessThan(column(nodes, "A"));
    expect(column(nodes, "V1")).toBe(column(nodes, "E1"));
    expect(column(nodes, "D0")).toBeGreaterThan(column(nodes, "A"));
    for (const id of ["P1", "O1", "A2"]) expect(column(nodes, id)).toBeGreaterThan(column(nodes, "D0"));
    // The unit the asset belongs to sits above it.
    expect(column(nodes, "U")).toBe(column(nodes, "A"));
    expect(pos(nodes, "U").y).toBeLessThan(pos(nodes, "A").y);
  });

  it("never lets two cards overlap, however many documents an asset has", () => {
    const many = Array.from({ length: 30 }, (_, i) => node(`M${i}`, "Document"));
    const big = { ...graph, nodes: [...graph.nodes, ...many], edges: [...graph.edges, ...many.map((d) => edge(`m-${d.id}`, "A", d.id))] };
    for (const g of [graph, big]) {
      const nodes = buildRFNodes(g);
      for (const a of nodes) for (const b of nodes) {
        if (a.id < b.id) expect(overlaps(a.position, b.position), `${a.id} overlaps ${b.id}`).toBe(false);
      }
    }
  });

  it("orders the last column by the documents that reach each card, so lines do not cross", () => {
    const nodes = buildRFNodes(graph);
    // P1 is named by the first two documents, O1 and A2 by the seventh.
    expect(pos(nodes, "P1").y).toBeLessThan(pos(nodes, "O1").y);
    expect(pos(nodes, "P1").y).toBeLessThan(pos(nodes, "A2").y);
  });

  it("draws a selection's lines thick and on top, keeps their dash, and fades the rest", () => {
    const lines = buildRFEdges(graph, {} as never, new Set([graph.edges[0].id]));
    const last = lines[lines.length - 1];
    expect(last.id).toBe(graph.edges[0].id);
    expect(last.style).toMatchObject({ strokeWidth: 3, opacity: 1 });
    for (const line of lines.slice(0, -1)) expect(line.style?.opacity).toBe(0.1);
    // Nothing selected: nothing fades.
    for (const line of buildRFEdges(graph, {} as never, null)) expect(line.style?.opacity).toBeGreaterThan(0.1);
  });
});
