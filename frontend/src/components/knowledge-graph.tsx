"use client";

import { memo, useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { createPortal } from "react-dom";
import {
  ReactFlow,
  Controls,
  Handle,
  Panel,
  Position,
  useNodesState,
  useNodesInitialized,
  useReactFlow,
  useInternalNode,
  getStraightPath,
  BaseEdge,
  type Node,
  type Edge,
  type NodeProps,
  type EdgeProps,
  type NodeMouseHandler,
  type EdgeMouseHandler,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { getKnowledgeGraph, getOtCoverage, isNotFound } from "@/lib/api";
import type { GraphNodeData, GraphEdgeData, KnowledgeGraphData, OtCoverage, AuthorityLevel } from "@/lib/types";
import { AuthorityBadge, Button, EmptyState, StatusBadge } from "@/components/ui";
import { cn, plainError } from "@/lib/utils";
import { label } from "@/lib/labels";
import { useFetch, type FetchState } from "@/lib/use-fetch";
import { routeAllowed, useRole } from "@/components/use-role";
import { CanvasGrid, useCanvasTokens, arrowMarker, type CanvasTokens } from "@/lib/graph-theme";

import { Icon, type IconName } from "@/components/icon";
import { SpinnerPanel } from "@/components/skeleton";

// ── Color helpers ─────────────────────────────────────────────────────────────
// Colors are resolved Paper design tokens (see lib/graph-theme.tsx), not hardcoded
// hex — this canvas now recolors with the rest of the UI on theme/contrast toggle.
// Colour on this canvas means one thing: a line's authority level. A node says what it is with an
// icon and a word, so an Event no longer looks like an Asset and a Person no longer shares the L3 blue.
// The centre's own kind, Asset, keeps the accent border so the selected equipment stands out.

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

function kindColor(kind: string, tokens: CanvasTokens) {
  return (KIND_ALIAS[kind] ?? kind) === "Asset" ? tokens["--accent"] : tokens["--muted"];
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

// ── Floating edge — draws straight line between node border intersection points ─
// Computes the exact point where the line between two node centers crosses each
// node's rectangular border, so edges always attach to the nearest side.


function nodeCenter(node: ReturnType<typeof useInternalNode>) {
  const x = node?.internals.positionAbsolute.x ?? 0;
  const y = node?.internals.positionAbsolute.y ?? 0;
  const hw = (node?.measured?.width  ?? 120) / 2;
  const hh = (node?.measured?.height ??  50) / 2;
  return { cx: x + hw, cy: y + hh, hw, hh };
}

function borderIntersect(
  { cx, cy, hw, hh }: ReturnType<typeof nodeCenter>,
  other: { cx: number; cy: number },
) {
  const dx = other.cx - cx;
  const dy = other.cy - cy;
  if (!dx && !dy) return { x: cx, y: cy };
  const sx = hw / Math.abs(dx || 1e-9);
  const sy = hh / Math.abs(dy || 1e-9);
  const s  = Math.min(sx, sy);
  return { x: cx + dx * s, y: cy + dy * s };
}

function FloatingEdge({ id, source, target, style, markerEnd, label }: EdgeProps) {
  const srcNode = useInternalNode(source);
  const tgtNode = useInternalNode(target);
  if (!srcNode || !tgtNode) return null;
  const sc = nodeCenter(srcNode);
  const tc = nodeCenter(tgtNode);
  const sp = borderIntersect(sc, tc);
  const tp = borderIntersect(tc, sc);
  const [path, lx, ly] = getStraightPath({ sourceX: sp.x, sourceY: sp.y, targetX: tp.x, targetY: tp.y });
  return <BaseEdge id={id} path={path} style={style} markerEnd={markerEnd} label={label} labelX={lx} labelY={ly} />;
}

// ── Custom node — MUST be at module scope + wrapped in memo ──────────────────

const NODE_W = 132; // fixed card size: the layout below places nodes by these numbers
const NODE_H = 50;

const KairosNode = memo(function KairosNode({ data, selected }: NodeProps) {
  const nd = data as unknown as GraphNodeData;
  const tokens = useCanvasTokens();
  const color = kindColor(nd.kind, tokens);
  // Single centered handles — position is irrelevant for floating edges.
  const h: React.CSSProperties = { opacity: 0, pointerEvents: "none", top: "50%", left: "50%" };
  return (
    <>
      <Handle type="target" position={Position.Left} style={h} />
      <div
        style={{ width: NODE_W, minHeight: NODE_H, borderColor: color }}
        title={nd.label}
        className={cn(
          "rounded-md border bg-surface px-2.5 py-1.5",
          selected && "ring-2 ring-accent ring-offset-1 ring-offset-surface"
        )}
      >
        <p className="flex items-center gap-1 text-micro font-semibold uppercase tracking-[0.08em]" style={{ color }}>
          <Icon name={kindIcon(nd.kind)} size={12} />
          {nd.kind}
        </p>
        <p className="line-clamp-2 break-words text-caption font-semibold leading-tight text-ink">
          {nd.label}
        </p>
      </div>
      <Handle type="source" position={Position.Right} style={h} />
    </>
  );
});

// Module-scope type maps — never define inside a component (causes remount).
const nodeTypes = { kairos: KairosNode };
// A wide graph needs to zoom out further than React Flow's default floor of 0.5, or "fit" and the
// zoom-out button stop working once the network is bigger than the canvas.
const MIN_ZOOM = 0.05;
const MAX_ZOOM = 2.5;
const FIT_PADDING = 0.12;
// Outside full screen the canvas fits within readable zoom only: fitting a big network at 0.23 to 0.6
// drew 2 to 7 px labels, and a lone node filled the card at 2.5x. Pan, or open full screen, for the rest.
const READABLE_FIT = { padding: FIT_PADDING, minZoom: 0.75, maxZoom: 1 };
const FULL_FIT = { padding: FIT_PADDING, minZoom: MIN_ZOOM };
const edgeTypes = { floating: FloatingEdge };

// ── Layout — two elliptical rings around the centre asset ───────────────────
// Ring one is everything the asset touches directly (the unit above and the instruments below, its
// documents, its events). Ring two is what only those reach: the people and organisations a document
// mentions and the other assets it covers, each placed at the average angle of the ring-one nodes it
// connects to, so a shared person sits between its documents and the lines stay short.
// The rings are ellipses (the canvas is wider than it is tall) and alternate ring-one nodes sit a little
// further out, so neighbours never overlap at the top and bottom where the ring runs horizontally.

const ASPECT = 1.75; // ellipse width over height
const STAGGER = 1.3; // every second ring-one node sits this much further out
const RING_GAP = 150;
const ARC = NODE_W + 6; // px of ring one node needs along the ring
const KIND_ORDER = ["Asset", "Document", "Event"];

function circularMean(angles: number[]): number {
  return Math.atan2(
    angles.reduce((s, a) => s + Math.sin(a), 0),
    angles.reduce((s, a) => s + Math.cos(a), 0),
  );
}

/** Spread desired angles so neighbours keep `minGap` radians apart; order is preserved. */
function spreadAngles(desired: number[], minGap: number): number[] {
  const order = desired.map((a, i) => [a, i] as const).sort((x, y) => x[0] - y[0]);
  const out = new Array<number>(desired.length);
  let prev = -Infinity;
  for (const [a, i] of order) {
    const placed = Math.max(a, prev + minGap);
    out[i] = placed;
    prev = placed;
  }
  return out;
}

export function buildRFNodes(graph: KnowledgeGraphData): Node[] {
  const center = graph.nodes.find((n) => n.id === graph.asset_id) ?? graph.nodes[0];
  const direct = new Set<string>();
  for (const e of graph.edges) {
    if (e.source === center.id) direct.add(e.target);
    if (e.target === center.id) direct.add(e.source);
  }
  const ringOne = graph.nodes
    .filter((n) => n.id !== center.id && direct.has(n.id))
    .sort((a, b) => KIND_ORDER.indexOf(a.kind) - KIND_ORDER.indexOf(b.kind));
  const ringTwo = graph.nodes.filter((n) => n.id !== center.id && !direct.has(n.id));

  // Semi-height of ring one: enough perimeter for one card per node, with the stagger doing the rest.
  const b1 = Math.max(150, ringOne.length * 14);
  const b2 = b1 * STAGGER + RING_GAP;
  const angleOf = new Map<string, number>();
  ringOne.forEach((n, i) => angleOf.set(n.id, (i / (ringOne.length || 1)) * 2 * Math.PI - Math.PI / 2));

  // Ring two: the mean angle of whatever it is linked to in ring one, then spread apart.
  const desired = ringTwo.map((n) => {
    const linked = graph.edges
      .filter((e) => e.source === n.id || e.target === n.id)
      .flatMap((e) => [angleOf.get(e.source), angleOf.get(e.target)])
      .filter((a): a is number => a !== undefined);
    return linked.length ? circularMean(linked) : -Math.PI / 2;
  });
  const meanR2 = b2 * Math.sqrt((ASPECT * ASPECT + 1) / 2);
  const spread = spreadAngles(desired, ARC / meanR2);
  ringTwo.forEach((n, i) => angleOf.set(n.id, spread[i]));

  // Positions are card centres on the ellipse; React Flow positions the top-left corner.
  const at = (n: GraphNodeData, b: number) => {
    const angle = angleOf.get(n.id) ?? 0;
    return { x: Math.cos(angle) * b * ASPECT - NODE_W / 2, y: Math.sin(angle) * b - NODE_H / 2 };
  };
  const make = (n: GraphNodeData, position: { x: number; y: number }): Node => ({
    id: n.id,
    type: "kairos",
    position,
    data: n as unknown as Record<string, unknown>,
    draggable: true,
    focusable: true,
    ariaLabel: `${n.kind}: ${n.label}`,
  });
  return [
    make(center, { x: -NODE_W / 2, y: -NODE_H / 2 }),
    ...ringOne.map((n, i) => make(n, at(n, i % 2 ? b1 * STAGGER : b1))),
    ...ringTwo.map((n) => make(n, at(n, b2))),
  ];
}

function buildRFEdges(graph: KnowledgeGraphData, tokens: CanvasTokens, focusId: string | null): Edge[] {
  return graph.edges.map((e) => ({
    id: e.id,
    type: "floating",
    source: e.source,
    target: e.target,
    // No label on the line: the same few relationship names repeated on every edge were clutter.
    // The relationship is in the panel that opens on click, and node colours are in the legend.
    // With a node selected, only its own lines stay at full strength.
    style: focusId && e.source !== focusId && e.target !== focusId
      ? { ...edgeStyle(e, tokens), opacity: 0.12 }
      : edgeStyle(e, tokens),
    markerEnd: arrowMarker(e.structural ? tokens["--muted"] : e.verification_status === "disputed" ? tokens["--danger"] : authorityStrokeColor(e.authority_level, tokens)),
    data: e as unknown as Record<string, unknown>,
    // Not a tab stop: 32 lines before the toolbar made the canvas a keyboard trap. Every relationship
    // is listed in words under the canvas, and a node's panel opens from the keyboard.
    focusable: false,
  }));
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
        <p className="min-w-0 break-words pt-2.5 text-body font-semibold text-ink">{title}</p>
        <button
          type="button"
          onClick={onClose}
          aria-label="Close panel"
          className="nodrag grid min-h-11 min-w-11 shrink-0 place-items-center rounded-lg text-muted transition-colors hover:bg-surface-2 hover:text-ink"
        >
          <Icon name="x" size={14} />
        </button>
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
    <div className="absolute top-4 left-4 z-10">
      <StatusBadge tone={tone}>{text}</StatusBadge>
    </div>
  );
}

/** Keeps the selected node out from under the side panel, which sits over the canvas's right edge. */
function KeepClearOfPanel({ nodeId }: { nodeId: string | null }) {
  const { getInternalNode, getViewport, setViewport } = useReactFlow();
  useEffect(() => {
    if (!nodeId || typeof window === "undefined" || window.innerWidth < 640) return; // the phone panel sits at the bottom
    const node = getInternalNode(nodeId);
    const pane = document.querySelector(".react-flow");
    if (!node || !pane) return;
    const { x, y, zoom } = getViewport();
    const right = (node.internals.positionAbsolute.x + (node.measured.width ?? NODE_W)) * zoom + x;
    const panelLeft = pane.clientWidth - 300; // w-72 plus its inset
    if (right > panelLeft) void setViewport({ x: x - (right - panelLeft) - 16, y, zoom }, { duration: 200 });
  }, [nodeId, getInternalNode, getViewport, setViewport]);
  return null;
}

// ── Canvas toolbar — lives inside <ReactFlow> so it can fit the view ──────────

const TOOL_BTN =
  "inline-flex h-11 items-center gap-1.5 rounded-lg border border-line bg-surface px-2.5 text-label font-semibold text-muted shadow-sm transition-colors hover:bg-surface-2 hover:text-ink focus-visible:outline-2 focus-visible:outline-accent sm:h-8";

function GraphToolbar({ full, layoutKey, fitOptions, onToggleFull, onRearrange }: { full: boolean; layoutKey: number; fitOptions: typeof FULL_FIT | typeof READABLE_FIT; onToggleFull: () => void; onRearrange: () => void }) {
  const { fitView } = useReactFlow();
  const measured = useNodesInitialized();
  const fit = useCallback(() => void fitView({ ...fitOptions, duration: 250 }), [fitView, fitOptions]);
  // Fit once every card has been measured (fitting earlier works from zero-sized cards and zooms far
  // too wide), and again whenever the canvas changes size or the layout is reset.
  useEffect(() => {
    if (!measured) return;
    const t = window.setTimeout(fit, 120);
    return () => window.clearTimeout(t);
  }, [measured, full, layoutKey, fit]);
  return (
    <Panel position="bottom-right" className="flex gap-2">
      <button type="button" onClick={fit} title="Fit the whole graph in view" className={TOOL_BTN}>Fit</button>
      <button type="button" onClick={onRearrange} title="Put every node back where it started" className={TOOL_BTN}>Rearrange</button>
      <button type="button" onClick={onToggleFull} title={full ? "Exit full screen (Esc)" : "Full screen"} className={TOOL_BTN}>
        <Icon name={full ? "arrows-in" : "arrows-out"} size={14} />
        {full ? "Exit full screen" : "Full screen"}
      </button>
    </Panel>
  );
}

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
  const [full, setFull] = useState(false);
  const [layoutKey, setLayoutKey] = useState(0);
  const frameRef = useRef<HTMLDivElement>(null);

  // A new graph replaces the layout and drops the old selection (adjusted during render, not in an effect).
  if (graphData !== shown) {
    setShown(graphData);
    setNodes(graphData ? buildRFNodes(graphData) : []);
    setSelection(null);
  }

  const selectedNode = selection?.kind === "node" ? graphData?.nodes.find((n) => n.id === selection.id) ?? null : null;
  const selectedEdge = selection?.kind === "edge" ? graphData?.edges.find((e) => e.id === selection.id) ?? null : null;
  // Edge colors are baked-in token strings (see lib/graph-theme.tsx), so rebuild
  // whenever the graph data, the resolved theme tokens or the focused node change.
  const edges = useMemo(
    () => (graphData ? buildRFEdges(graphData, tokens, selectedNode?.id ?? null) : []),
    [graphData, tokens, selectedNode],
  );
  const nodeLabel = useCallback((id: string) => graphData?.nodes.find((n) => n.id === id)?.label ?? id, [graphData]);

  // Full screen: the browser's own when it allows it, else the canvas fills the window. Esc leaves either.
  useEffect(() => {
    const sync = () => setFull(document.fullscreenElement === frameRef.current);
    document.addEventListener("fullscreenchange", sync);
    return () => document.removeEventListener("fullscreenchange", sync);
  }, []);
  useEffect(() => {
    if (!full) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape" && !document.fullscreenElement) setFull(false); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [full]);
  const toggleFull = useCallback(async () => {
    const el = frameRef.current;
    if (!el) return;
    try {
      if (document.fullscreenElement) await document.exitFullscreen();
      else if (full) setFull(false);
      else await el.requestFullscreen();
    } catch {
      setFull((f) => !f);
    }
  }, [full]);

  const rearrange = useCallback(() => {
    if (!graphData) return;
    setNodes(buildRFNodes(graphData));
    setLayoutKey((k) => k + 1);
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

  const fitOptions = full ? FULL_FIT : READABLE_FIT;
  const frame = (
    <div
      ref={frameRef}
      onKeyDown={onKeyDown}
      // w-full: without an explicit width React Flow warned (#004) and laid nodes off to the right on phones.
      // bg-surface, like the loading, empty and error boxes above and the P&ID canvas: bg-canvas is the page
      // ground, so the loaded graph read as a hole in the page and changed colour when it finished loading.
      className={cn("w-full overflow-hidden border border-line bg-surface", full ? "fixed inset-0 z-50 h-dvh rounded-none" : "relative rounded-xl")}
      style={full ? undefined : box}
    >
      <ReactFlow
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        edgeTypes={edgeTypes}
        onNodesChange={onNodesChange}
        onNodeClick={onNodeClick}
        onEdgeClick={onEdgeClick}
        onPaneClick={onPaneClick}
        fitView
        fitViewOptions={fitOptions}
        minZoom={MIN_ZOOM}
        maxZoom={MAX_ZOOM}
        nodesFocusable
        edgesFocusable={false}
        proOptions={{ hideAttribution: true }}
      >
        <CanvasGrid />
        {/* The +/- buttons are 26 px by default; 44 px on touch screens. */}
        <Controls showInteractive={false} showFitView={false} className="[&_button]:size-11! sm:[&_button]:size-[26px]!" />
        <GraphToolbar full={full} layoutKey={layoutKey} fitOptions={fitOptions} onToggleFull={() => void toggleFull()} onRearrange={rearrange} />
        <KeepClearOfPanel nodeId={selectedNode?.id ?? null} />
      </ReactFlow>
      {/* Instrumentation is today's state: a past snapshot would wear it as if it held then. */}
      {graphData.as_of === "now" && <CoverageIndicator assetId={graphData.asset_id} />}
      {selectedNode && <NodePanel node={selectedNode} onClose={() => setSelection(null)} />}
      {selectedEdge && <EdgePanel edge={selectedEdge} nodeLabel={nodeLabel} onClose={() => setSelection(null)} />}
    </div>
  );

  // The window-filling fallback goes through a portal: inside the page, an ancestor with a transform
  // (the route transition) would make `fixed` fill that ancestor instead of the window.
  return full && !document.fullscreenElement ? createPortal(frame, document.body) : frame;
}

/** The graph around one asset, fetched here: the asset page's embedded preview. */
export function KnowledgeGraph({ assetId, asOf, height = 480 }: { assetId: string; asOf?: string; height?: number | string }) {
  const state = useFetch(() => getKnowledgeGraph(assetId, asOf), [assetId, asOf]);
  return <GraphCanvas state={state} assetId={assetId} height={height} />;
}
