"use client";

import { BaseEdge, getBezierPath, getStraightPath, Position, useInternalNode, type EdgeProps } from "@xyflow/react";

/** A straight edge that meets each node where the line between their centres crosses its border, so it
 *  always attaches to the nearest side. For the P&ID; the knowledge graph and the blast radius use `ColumnEdge` below. */

function nodeCenter(node: ReturnType<typeof useInternalNode>) {
  const x = node?.internals.positionAbsolute.x ?? 0;
  const y = node?.internals.positionAbsolute.y ?? 0;
  const hw = (node?.measured?.width ?? 120) / 2;
  const hh = (node?.measured?.height ?? 50) / 2;
  return { cx: x + hw, cy: y + hh, hw, hh };
}

function borderIntersect(
  { cx, cy, hw, hh }: ReturnType<typeof nodeCenter>,
  other: { cx: number; cy: number },
) {
  const dx = other.cx - cx;
  const dy = other.cy - cy;
  if (!dx && !dy) return { x: cx, y: cy };
  const s = Math.min(hw / Math.abs(dx || 1e-9), hh / Math.abs(dy || 1e-9));
  return { x: cx + dx * s, y: cy + dy * s };
}

export function FloatingEdge({ id, source, target, style, markerEnd, label }: EdgeProps) {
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

/** A curve between the facing sides of two boxes laid out in columns. It leaves and arrives sideways, so
 *  it stays in the gap between columns instead of running behind the boxes stacked above and below. */
export function ColumnEdge({ id, source, target, style, markerEnd }: EdgeProps) {
  const srcNode = useInternalNode(source);
  const tgtNode = useInternalNode(target);
  if (!srcNode || !tgtNode) return null;
  const s = nodeCenter(srcNode);
  const t = nodeCenter(tgtNode);
  const beside = Math.abs(t.cx - s.cx) > s.hw + t.hw;
  const dir = Math.sign(beside ? t.cx - s.cx : t.cy - s.cy) || 1;
  const [path] = beside
    ? getBezierPath({
        sourceX: s.cx + dir * s.hw, sourceY: s.cy, sourcePosition: dir > 0 ? Position.Right : Position.Left,
        targetX: t.cx - dir * t.hw, targetY: t.cy, targetPosition: dir > 0 ? Position.Left : Position.Right,
      })
    : getBezierPath({
        sourceX: s.cx, sourceY: s.cy + dir * s.hh, sourcePosition: dir > 0 ? Position.Bottom : Position.Top,
        targetX: t.cx, targetY: t.cy - dir * t.hh, targetPosition: dir > 0 ? Position.Top : Position.Bottom,
      });
  return <BaseEdge id={id} path={path} style={style} markerEnd={markerEnd} />;
}
