"use client";

// Custom React Flow node + color mapping for P&ID topology elements.
import { memo } from "react";
import {
  Handle,
  Position,
  useInternalNode,
  getStraightPath,
  BaseEdge,
  type NodeProps,
  type EdgeProps,
} from "@xyflow/react";
import type { TopologyNode } from "@/lib/types";
import { cn } from "@/lib/utils";
import { useCanvasTokens, type CanvasTokens } from "@/lib/graph-theme";

// Colour means verification status only, the same as the legend beside the canvas. Colouring
// verified nodes by type drew a verified instrument in caution, the legend's "unverified" colour.
// The type is printed on the node instead. Canvas colours are resolved tokens (lib/graph-theme.tsx):
// React Flow cannot resolve CSS custom properties at paint time.
export function nodeColor(_type: string, status: TopologyNode["verification_status"], tokens: CanvasTokens): string {
  if (status === "disputed") return tokens["--danger"];
  if (status === "unverified") return tokens["--caution"];
  return tokens["--verified"];
}

// DOM vars: outside canvas, must use CSS variables
export function nodeVar(_type: string, status: TopologyNode["verification_status"]): string {
  if (status === "disputed") return "var(--danger)";
  if (status === "unverified") return "var(--caution)";
  return "var(--verified)";
}

const TopoNode = memo(function TopoNode({ data, selected }: NodeProps) {
  const n = data as unknown as TopologyNode;
  const tokens = useCanvasTokens();
  const color = nodeColor(n.node_type, n.verification_status, tokens);
  const dashed = n.verification_status === "unverified";
  // Single centered handles — position is irrelevant for floating edges.
  const h: React.CSSProperties = { opacity: 0, pointerEvents: "none", top: "50%", left: "50%" };
  return (
    <>
      <Handle type="target" position={Position.Left} style={h} />
      <div
        style={{ borderColor: color, borderStyle: dashed ? "dashed" : "solid" }}
        className={cn(
          "min-w-[90px] max-w-[150px] rounded-xl border-2 px-3 py-2 text-center shadow-sm",
          n.verification_status === "unverified" && "bg-[color-mix(in_srgb,var(--caution)_8%,var(--surface))]",
          n.verification_status === "disputed"   && "bg-[color-mix(in_srgb,var(--danger)_8%,var(--surface))]",
          n.verification_status === "verified"   && "bg-surface",
          selected && "ring-2 ring-accent ring-offset-1 ring-offset-surface"
        )}
      >
        <p className="text-micro font-bold uppercase tracking-[0.1em] text-muted">
          {n.node_type}
        </p>
        <p className="mt-0.5 truncate text-label font-semibold leading-snug text-ink">
          {n.label}
        </p>
        {n.verification_status !== "verified" && (
          <p className="mt-0.5 text-micro capitalize" style={{ color }}>
            {n.verification_status}
          </p>
        )}
      </div>
      <Handle type="source" position={Position.Right} style={h} />
    </>
  );
});

// ── Floating edge — nearest-border intersection routing ───────────────────────

function topoNodeCenter(node: ReturnType<typeof useInternalNode>) {
  const x = node?.internals.positionAbsolute.x ?? 0;
  const y = node?.internals.positionAbsolute.y ?? 0;
  const hw = (node?.measured?.width  ?? 120) / 2;
  const hh = (node?.measured?.height ??  50) / 2;
  return { cx: x + hw, cy: y + hh, hw, hh };
}

function topoBorderIntersect(
  { cx, cy, hw, hh }: ReturnType<typeof topoNodeCenter>,
  other: { cx: number; cy: number },
) {
  const dx = other.cx - cx;
  const dy = other.cy - cy;
  if (!dx && !dy) return { x: cx, y: cy };
  const s = Math.min(hw / Math.abs(dx || 1e-9), hh / Math.abs(dy || 1e-9));
  return { x: cx + dx * s, y: cy + dy * s };
}

export function TopoFloatingEdge({ id, source, target, style, markerEnd, label }: EdgeProps) {
  const srcNode = useInternalNode(source);
  const tgtNode = useInternalNode(target);
  if (!srcNode || !tgtNode) return null;
  const sc = topoNodeCenter(srcNode);
  const tc = topoNodeCenter(tgtNode);
  const sp = topoBorderIntersect(sc, tc);
  const tp = topoBorderIntersect(tc, sc);
  const [path, lx, ly] = getStraightPath({ sourceX: sp.x, sourceY: sp.y, targetX: tp.x, targetY: tp.y });
  return <BaseEdge id={id} path={path} style={style} markerEnd={markerEnd} label={label} labelX={lx} labelY={ly} />;
}

export const nodeTypes = { topo: TopoNode };
export const edgeTypes = { floating: TopoFloatingEdge };
