"use client";

import { ColumnEdge } from "@/components/floating-edge";
import { GraphFrame } from "@/components/graph-canvas-frame";
import { CARD_H, CARD_W, GraphCard } from "@/components/graph-card";
import { memo, useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import {
  Handle,
  Position,
  useNodesState,
  type Node,
  type Edge,
  type NodeProps,
  type NodeMouseHandler,
  type EdgeMouseHandler,
} from "@xyflow/react";
import { getKnowledgeGraph, getOtCoverage, isNotFound } from "@/lib/api";
import type { GraphNodeData, GraphEdgeData, KnowledgeGraphData, OtCoverage, AuthorityLevel } from "@/lib/types";
import { AuthorityBadge, Button, CloseButton, EmptyState, StatusBadge } from "@/components/ui";
import { plainError } from "@/lib/utils";
import { label } from "@/lib/labels";
import { useFetch, type FetchState } from "@/lib/use-fetch";
import { routeAllowed, useRole } from "@/components/use-role";
import { useCanvasTokens, arrowMarker, type CanvasTokens } from "@/lib/graph-theme";

import { Icon, type IconName } from "@/components/icon";
import { SpinnerPanel } from "@/components/skeleton";

// ── Color helpers ─────────────────────────────────────────────────────────────
// Colors are resolved Paper design tokens (see lib/graph-theme.tsx), not hardcoded
// hex — this canvas now recolors with the rest of the UI on theme/contrast toggle.
// Colour on this canvas means one thing: a line's authority level. A node says what it is with an
// icon and a word, so an Event no longer looks like an Asset and a Person no longer shares the L3 blue.

export const GRAPH_KINDS: ReadonlyArray<{ kind: string; icon: IconName }> = [
  { kind: "Asset", icon: "cube" },
  { kind: "Document", icon: "file-text" },
  { kind: "Event", icon: "pulse" },
  { kind: "Person", icon: "user" },
  { kind: "Organisation", icon: "buildings" },
  { kind: "Concept", icon: "lightbulb" },
  { kind: "Procedure", icon: "clipboard-text" },
];
// Equipment sub-kinds the extractor can emit draw as assets.
const KIND_ALIAS: Record<string, string> = { Valve: "Asset", Instrument: "Asset" };

function kindIcon(kind: string): IconName {
  const k = KIND_ALIAS[kind] ?? kind;
  return GRAPH_KINDS.find((g) => g.kind === k)?.icon ?? "lightbulb";
}

function authorityStrokeColor(level: number, tokens: CanvasTokens): string {
  if (level <= 2) return tokens["--verified"];
  if (level === 3) return tokens["--info"];
  return tokens["--caution"];
}

function edgeStyle(e: GraphEdgeData, tokens: CanvasTokens): React.CSSProperties {
  // Position in the plant (the unit above, an event on the asset): a quiet solid line, no authority colour.
  if (e.structural) return { stroke: tokens["--muted"], strokeWidth: 1.2, opacity: 0.6 };
  const color = e.verification_status === "disputed" ? tokens["--danger"] : authorityStrokeColor(e.authority_level, tokens);
  return {
    stroke: color,
    strokeWidth: 1.2,
    strokeDasharray: e.verification_status === "unverified" ? "5,4" : e.verification_status === "superseded" ? "2,8" : undefined,
    opacity: e.verification_status === "superseded" ? 0.3 : 0.7,
  };
}

// ── Custom node — MUST be at module scope + wrapped in memo ──────────────────

/** What a card says under its name. An event adds its day, or three "Work order created" look the same. */
function nodeCaption(nd: GraphNodeData): string {
  const at = nd.kind === "Event" ? new Date(String(nd.properties.occurred_at ?? "")) : null;
  if (!at || Number.isNaN(at.getTime())) return nd.kind;
  return `Event, ${at.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" })}`;
}

const KairosNode = memo(function KairosNode({ data, selected }: NodeProps) {
  const nd = data as unknown as GraphNodeData & { centre: boolean };
  const isAsset = (KIND_ALIAS[nd.kind] ?? nd.kind) === "Asset";
  // Single centered handles: ColumnEdge works out where each line meets the card.
  const h: React.CSSProperties = { opacity: 0, pointerEvents: "none", top: "50%", left: "50%" };
  return (
    <>
      <Handle type="target" position={Position.Left} style={h} />
      <GraphCard icon={kindIcon(nd.kind)} name={nd.label} caption={nodeCaption(nd)} centre={nd.centre} equipment={isAsset} selected={selected} />
      <Handle type="source" position={Position.Right} style={h} />
    </>
  );
});

// Module-scope type maps — never define inside a component (causes remount).
const nodeTypes = { kairos: KairosNode };
const edgeTypes = { column: ColumnEdge };

// ── Layout: columns ──────────────────────────────────────────────────────────
// Read from left to right: what happened to the asset and the equipment inside it, the asset itself with
// the unit it belongs to above, the documents about it, then what only those documents reach (the people
// and organisations they name, the other assets they cover). Lines stay in the gaps between columns.

const COL = CARD_W + 96; // the gap is where the lines run
const ROW = CARD_H + 16;

export function buildRFNodes(graph: KnowledgeGraphData): Node[] {
  const center = graph.nodes.find((n) => n.id === graph.asset_id) ?? graph.nodes[0];
  const above = new Set(graph.edges.filter((e) => e.target === center.id).map((e) => e.source));
  const below = new Set(graph.edges.filter((e) => e.source === center.id).map((e) => e.target));
  const isAsset = (n: GraphNodeData) => (KIND_ALIAS[n.kind] ?? n.kind) === "Asset";

  const parents: GraphNodeData[] = [], left: GraphNodeData[] = [], direct: GraphNodeData[] = [], outer: GraphNodeData[] = [];
  for (const n of graph.nodes) {
    if (n.id === center.id) continue;
    if (above.has(n.id) && isAsset(n)) parents.push(n);
    else if (below.has(n.id) && (isAsset(n) || n.kind === "Event")) left.push(n);
    else if (above.has(n.id) || below.has(n.id)) direct.push(n);
    else outer.push(n);
  }
  // Equipment first, then events with the newest on top.
  const when = (n: GraphNodeData) => String(n.properties.occurred_at ?? "");
  left.sort((a, b) => Number(isAsset(b)) - Number(isAsset(a)) || when(b).localeCompare(when(a)));
  // Each outer card as close as it can be to the documents that reach it, so few lines cross.
  const rowOf = new Map(direct.map((n, i) => [n.id, i]));
  const reach = (n: GraphNodeData) => {
    const rows = graph.edges.flatMap((e) => (e.source === n.id ? [rowOf.get(e.target)] : e.target === n.id ? [rowOf.get(e.source)] : [])).filter((r) => r !== undefined);
    return rows.length ? rows.reduce((sum, r) => sum + r, 0) / rows.length : direct.length;
  };
  const reached = new Map(outer.map((n) => [n.id, reach(n)]));
  outer.sort((a, b) => reached.get(a.id)! - reached.get(b.id)!);

  // Positions are card centres; React Flow positions the top-left corner.
  const make = (n: GraphNodeData, x: number, y: number): Node => ({
    id: n.id,
    type: "kairos",
    position: { x: x - CARD_W / 2, y: y - CARD_H / 2 },
    data: { ...n, centre: n.id === center.id },
    draggable: true,
    focusable: true,
    ariaLabel: `${n.kind}: ${n.label}`,
  });
  const column = (list: GraphNodeData[], x: number) => list.map((n, i) => make(n, x, (i - (list.length - 1) / 2) * ROW));
  return [
    make(center, 0, 0),
    ...parents.map((n, i) => make(n, 0, -(i + 1) * ROW * 1.5)),
    ...column(left, -COL),
    ...column(direct, COL),
    ...column(outer, 2 * COL),
  ];
}

/** With something selected, `active` holds the ids of its lines: they are drawn thick, at full strength
 *  and on top, and the rest fade. The dash stays, because it says the fact is not verified. */
export function buildRFEdges(graph: KnowledgeGraphData, tokens: CanvasTokens, active: ReadonlySet<string> | null): Edge[] {
  const drawn = active ? [...graph.edges].sort((a, b) => Number(active.has(a.id)) - Number(active.has(b.id))) : graph.edges;
  return drawn.map((e) => {
    const style = edgeStyle(e, tokens);
    const on = active?.has(e.id);
    return {
      id: e.id,
      source: e.source,
      target: e.target,
      type: "column",
      // No label on the line: the same few relationship names repeated on every edge were clutter.
      // The relationship is in the panel that opens on click, and what the colours mean is in the legend.
      style: !active ? style
        : on ? { ...style, strokeWidth: 3, strokeDasharray: style.strokeDasharray && "9,5", opacity: 1 }
        : { ...style, opacity: 0.1 },
      // An arrowhead grows with its line's width, so a thick line takes a smaller one.
      markerEnd: arrowMarker(String(style.stroke), on ? 7 : 14),
      data: e as unknown as Record<string, unknown>,
      // Not a tab stop: 32 lines before the toolbar made the canvas a keyboard trap. Every relationship
      // is listed in words under the canvas, and a node's panel opens from the keyboard.
      focusable: false,
    };
  });
}

// ── Selection panels ─────────────────────────────────────────────────────────

const VERIF_TONE: Record<string, "verified" | "caution" | "danger" | "neutral"> = {
  verified: "verified",
  unverified: "caution",
  disputed: "danger",
  superseded: "neutral",
};

const ISO_TIME = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/;
const CODED = /^[a-z]+(_[a-z0-9]+)*$/;

/** A relationship name in words: DOCUMENTED_BY reads "Documented by". */
export function relationshipLabel(name: string): string {
  return label(name.toLowerCase());
}

/** A UTC calendar day, the date part of the exact time `Timestamp` shows. */
export function utcDay(iso: string | null): string {
  if (!iso) return "Not recorded";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "Not recorded" : d.toISOString().slice(0, 10);
}

// What each kind of node is worth showing, in order. Anything else on the node is an internal key.
const NODE_FIELDS: Record<string, ReadonlyArray<[key: string, title: string]>> = {
  Asset: [["name", "Name"], ["equipment_class", "Class"], ["criticality", "Criticality"], ["site_id", "Site"], ["created_at", "Registered"]],
  Document: [["title", "File"], ["document_type", "Type"], ["authority_level", "Authority"], ["created_at", "Added"]],
  Event: [["event_type", "Type"], ["occurred_at", "Occurred"], ["asset_id", "Asset"]],
  Person: [["name", "Name"], ["role", "Role"]],
  Organisation: [["name", "Name"], ["type", "Type"]],
};
const FALLBACK_FIELDS: ReadonlyArray<[string, string]> = [["name", "Name"], ["description", "Description"], ["created_at", "Added"]];

function FieldValue({ field, value }: { field: string; value: unknown }) {
  if (field === "authority_level" && typeof value === "number" && value >= 1 && value <= 5) {
    return <AuthorityBadge level={value as AuthorityLevel} />;
  }
  const text = String(value);
  // A narrow panel: minutes are enough, and unlike `Timestamp` this may wrap.
  if (ISO_TIME.test(text) && !Number.isNaN(new Date(text).getTime())) {
    return <span className="tabular" title={text}>{new Date(text).toISOString().slice(0, 16).replace("T", " ")} UTC</span>;
  }
  if (CODED.test(text)) return <>{label(text)}</>;
  return <>{text}</>;
}

/** Where a node opens in the app, when the signed-in role can open that page. */
function useNodeHref(node: GraphNodeData): string | null {
  const role = useRole();
  const kind = KIND_ALIAS[node.kind] ?? node.kind;
  const href =
    kind === "Asset" ? `/assets/${encodeURIComponent(node.id)}`
    : kind === "Document" ? `/documents/${encodeURIComponent(node.id)}`
    : kind === "Event" ? `/events/${encodeURIComponent(node.id)}`
    : null;
  return href && role && routeAllowed(href, role) ? href : null;
}

function SidePanel({ title, children, onClose }: { title: string; children: React.ReactNode; onClose: () => void }) {
  return (
    <div
      role="dialog"
      aria-label={title}
      className="absolute inset-x-3 bottom-3 z-10 max-h-[55%] overflow-y-auto rounded-xl border border-line bg-surface shadow-lg sm:inset-x-auto sm:bottom-auto sm:right-3 sm:top-3 sm:w-72"
    >
      <div className="flex items-start justify-between gap-2 border-b border-line px-4 py-3">
        <p className="min-w-0 break-words text-body font-semibold text-ink">{title}</p>
        <CloseButton onClick={onClose} label="Close panel" />
      </div>
      <div className="p-4">{children}</div>
    </div>
  );
}

function Row({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="flex gap-2 text-label">
      <dt className="w-24 shrink-0 font-medium text-muted">{title}</dt>
      <dd className="min-w-0 break-words text-ink">{children}</dd>
    </div>
  );
}

function NodePanel({ node, onClose }: { node: GraphNodeData; onClose: () => void }) {
  const href = useNodeHref(node);
  const fields = (NODE_FIELDS[KIND_ALIAS[node.kind] ?? node.kind] ?? FALLBACK_FIELDS).filter(
    ([key]) => node.properties[key] != null && node.properties[key] !== "",
  );
  return (
    <SidePanel title={node.label} onClose={onClose}>
      <p className="flex items-center gap-1 text-micro font-bold uppercase tracking-[0.1em] text-muted">
        <Icon name={kindIcon(node.kind)} size={12} />
        {node.kind}
      </p>
      {fields.length > 0 && (
        <dl className="mt-2.5 space-y-1.5">
          {fields.map(([key, title]) => (
            <Row key={key} title={title}><FieldValue field={key} value={node.properties[key]} /></Row>
          ))}
        </dl>
      )}
      {href && (
        <Link href={href} className="mt-3 inline-flex min-h-11 items-center text-label font-semibold text-link hover:underline sm:min-h-0">
          Open {node.kind.toLowerCase()}
        </Link>
      )}
    </SidePanel>
  );
}

function EdgePanel({ edge, nodeLabel, onClose }: { edge: GraphEdgeData; nodeLabel: (id: string) => string; onClose: () => void }) {
  const role = useRole();
  if (edge.structural) {
    return (
      <SidePanel title={relationshipLabel(edge.label)} onClose={onClose}>
        <p className="text-label text-muted">
          {edge.label === "PARENT_OF" ? "Where the asset sits in the plant hierarchy." : "An event recorded against the asset."}{" "}
          It is not a knowledge fact, so it has no authority level or validity window.
        </p>
      </SidePanel>
    );
  }
  const docHref = edge.document_id ? `/documents/${encodeURIComponent(edge.document_id)}` : null;
  return (
    <SidePanel title={relationshipLabel(edge.label)} onClose={onClose}>
      <p className="mb-2.5 text-label text-muted">{nodeLabel(edge.source)} to {nodeLabel(edge.target)}</p>
      <dl className="space-y-2">
        <Row title="Authority"><AuthorityBadge level={edge.authority_level as AuthorityLevel} /></Row>
        <Row title="Verification">
          <StatusBadge tone={VERIF_TONE[edge.verification_status] ?? "neutral"}>{label(edge.verification_status)}</StatusBadge>
        </Row>
        <Row title="Source">
          {!edge.document_id ? "Not recorded"
            : docHref && role && routeAllowed(docHref, role)
              ? <Link href={docHref} className="text-link hover:underline">{nodeLabel(edge.document_id)}</Link>
              : nodeLabel(edge.document_id)}
        </Row>
        <Row title="Confidence">{edge.confidence == null ? "Not recorded" : `${Math.round(edge.confidence * 100)}%`}</Row>
        <Row title="Valid from">{utcDay(edge.valid_from)}</Row>
        <Row title="Valid to">{edge.valid_to.startsWith("9999") ? "Current" : utcDay(edge.valid_to)}</Row>
      </dl>
    </SidePanel>
  );
}

// ── Instrumentation indicator ────────────────────────────────────────────────

function CoverageIndicator({ assetId }: { assetId: string }) {
  const [cov, setCov] = useState<OtCoverage | null>(null);
  useEffect(() => {
    let alive = true;
    // getOtCoverage throws on failure (live-only). Without this catch the rejection was
    // unhandled and the indicator silently never appeared.
    getOtCoverage(assetId)
      .then(({ data }) => { if (alive) setCov(data); })
      .catch(() => { if (alive) setCov(null); });
    return () => { alive = false; };
  }, [assetId]);
  if (!cov) return null;

  // Coverage is read from engineer-verified P&ID topology only, so "none" means nothing has been
  // verified yet, never that the asset has no sensors. A danger "No sensor coverage" said the opposite.
  const tone: "verified" | "caution" | "neutral" =
    cov.coverage_type === "direct" ? "verified" : cov.coverage_type === "macro" ? "caution" : "neutral";
  const text =
    cov.coverage_type === "direct"
      ? `Direct sensors, ${cov.sensor_tags.slice(0, 2).join(", ")}${cov.sensor_tags.length > 2 ? "…" : ""}`
      : cov.coverage_type === "macro"
      ? "Macro monitoring only"
      : "Instrumentation not verified";

  return (
    // White behind the tint, or the canvas dots show through the words. `flex`, so it is exactly the badge's size.
    <div className="absolute top-4 left-4 z-10 flex bg-surface">
      <StatusBadge tone={tone}>{text}</StatusBadge>
    </div>
  );
}

// ── Canvas toolbar — lives inside <ReactFlow> so it can fit the view ──────────

// ── Public component ─────────────────────────────────────────────────────────

type Selection = { kind: "node"; id: string } | { kind: "edge"; id: string } | null;

/** The canvas for an already-fetched graph. The graph page fetches once and shares the result with its
 *  summary tiles and relationship list; `KnowledgeGraph` below fetches for itself. */
export function GraphCanvas({
  state,
  assetId,
  height = 480,
}: {
  state: FetchState<KnowledgeGraphData>;
  /** The id as asked for, for the not-found and failure messages. */
  assetId: string;
  /** Pixels, or any CSS length (`min(640px, 70dvh)`). The canvas fits within readable zoom; full
   *  screen fits everything. */
  height?: number | string;
}) {
  const tokens = useCanvasTokens();
  const graphData = state.status === "live" ? state.data : null;
  const [nodes, setNodes, onNodesChange] = useNodesState<Node>([]);
  const [shown, setShown] = useState<KnowledgeGraphData | null>(null);
  const [selection, setSelection] = useState<Selection>(null);

  // A new graph replaces the layout and drops the old selection (adjusted during render, not in an effect).
  if (graphData !== shown) {
    setShown(graphData);
    setNodes(graphData ? buildRFNodes(graphData) : []);
    setSelection(null);
  }

  const selectedNode = selection?.kind === "node" ? graphData?.nodes.find((n) => n.id === selection.id) ?? null : null;
  const selectedEdge = selection?.kind === "edge" ? graphData?.edges.find((e) => e.id === selection.id) ?? null : null;
  // What the selection touches: its lines, and the boxes at their ends. Null with nothing selected.
  const active = useMemo(() => {
    if (!graphData || !selection) return null;
    const lines = graphData.edges.filter((e) => (selection.kind === "edge" ? e.id === selection.id : e.source === selection.id || e.target === selection.id));
    return {
      lines: new Set(lines.map((e) => e.id)),
      boxes: new Set([...(selection.kind === "node" ? [selection.id] : []), ...lines.flatMap((e) => [e.source, e.target])]),
    };
  }, [graphData, selection]);
  // Edge colors are baked-in token strings (see lib/graph-theme.tsx), so rebuild
  // whenever the graph data, the resolved theme tokens or the selection change.
  const edges = useMemo(() => (graphData ? buildRFEdges(graphData, tokens, active?.lines ?? null) : []), [graphData, tokens, active]);
  const drawnNodes = useMemo(
    () => (active ? nodes.map((n) => (active.boxes.has(n.id) ? n : { ...n, className: "opacity-30" })) : nodes),
    [nodes, active],
  );
  const nodeLabel = useCallback((id: string) => graphData?.nodes.find((n) => n.id === id)?.label ?? id, [graphData]);

  const rearrange = useCallback(() => {
    if (!graphData) return;
    setNodes(buildRFNodes(graphData));
  }, [graphData, setNodes]);

  const onNodeClick = useCallback<NodeMouseHandler>((_evt, node) => setSelection({ kind: "node", id: node.id }), []);
  const onEdgeClick = useCallback<EdgeMouseHandler>((_evt, edge) => setSelection({ kind: "edge", id: edge.id }), []);
  const onPaneClick = useCallback(() => setSelection(null), []);

  // Keyboard: Enter or Space on a focused node opens its panel; Escape closes an open panel first
  // (full screen's own Escape handler only acts once no panel is open).
  const onKeyDown = useCallback((e: React.KeyboardEvent) => {
    if (e.key === "Escape" && selection) {
      e.stopPropagation();
      e.nativeEvent.stopImmediatePropagation();
      setSelection(null);
      return;
    }
    if (e.key !== "Enter" && e.key !== " ") return;
    const id = (e.target as HTMLElement).closest(".react-flow__node")?.getAttribute("data-id");
    if (id) {
      e.preventDefault();
      setSelection({ kind: "node", id });
    }
  }, [selection]);

  const box = { height };

  if (state.status === "loading") {
    return (
      <SpinnerPanel style={box} label="Loading the graph" />
    );
  }

  if (state.status === "error") {
    if (isNotFound(state.error)) {
      return (
        <div className="flex items-center justify-center rounded-xl border border-line bg-surface" style={box}>
          <EmptyState message={`No asset with the ID ${assetId}. Check the tag, or pick one of the quick views.`} />
        </div>
      );
    }
    return (
      <div role="alert" className="flex flex-col items-center justify-center gap-3 rounded-xl border border-line bg-surface px-6 text-center" style={box}>
        <p className="text-body font-medium text-ink">Couldn&apos;t load the graph for {assetId}.</p>
        <p className="max-w-sm text-caption text-muted">{plainError(state.error)}</p>
        <Button onClick={state.retry}>Retry</Button>
      </div>
    );
  }

  if (!graphData || graphData.nodes.length === 0) {
    return (
      <div className="flex items-center justify-center rounded-xl border border-line bg-surface" style={box}>
        <EmptyState message="No knowledge graph data for this asset." />
      </div>
    );
  }

  return (
    <GraphFrame
      height={height}
      onRearrange={rearrange}
      onKeyDown={onKeyDown}
      nodes={drawnNodes}
      edges={edges}
      nodeTypes={nodeTypes}
      edgeTypes={edgeTypes}
      onNodesChange={onNodesChange}
      onNodeClick={onNodeClick}
      onEdgeClick={onEdgeClick}
      onPaneClick={onPaneClick}
    >
      {/* Instrumentation is today's state: a past snapshot would wear it as if it held then. */}
      {graphData.as_of === "now" && <CoverageIndicator assetId={graphData.asset_id} />}
      {selectedNode && <NodePanel node={selectedNode} onClose={() => setSelection(null)} />}
      {selectedEdge && <EdgePanel edge={selectedEdge} nodeLabel={nodeLabel} onClose={() => setSelection(null)} />}
    </GraphFrame>
  );
}

/** The graph around one asset, fetched here: the asset page's embedded preview. */
export function KnowledgeGraph({ assetId, asOf, height = 480 }: { assetId: string; asOf?: string; height?: number | string }) {
  const state = useFetch(() => getKnowledgeGraph(assetId, asOf), [assetId, asOf], "asset-graph");
  return <GraphCanvas state={state} assetId={assetId} height={height} />;
}
