"use client";

// Topology side panels: selected-node inspector + verification legend.
import type { TopologyNode } from "@/lib/types";
import { nodeVar } from "./topo-node";
import { label as humanLabel } from "@/lib/labels";

import { Icon } from "@/components/icon";
export function NodeDetail({ node, onClose }: { node: TopologyNode; onClose: () => void }) {
  const color = nodeVar(node.node_type, node.verification_status);
  return (
    <div className="absolute inset-x-3 bottom-3 z-10 rounded-xl border border-line bg-surface shadow-lg sm:inset-x-auto sm:bottom-auto sm:right-3 sm:top-3 sm:w-64">
      <div className="flex items-center justify-between border-b border-line px-4 py-3">
        <p className="truncate text-body font-semibold text-ink">{node.label}</p>
        <button
          onClick={onClose}
          aria-label="Close"
          className="nodrag grid size-11 shrink-0 place-items-center rounded-lg text-muted hover:bg-surface-2 hover:text-ink"
        >
          <Icon name="x" size={14} />
        </button>
      </div>
      <div className="p-4 space-y-2 text-label">
        <div className="flex gap-2">
          <span className="w-24 shrink-0 font-medium text-muted">Type</span>
          <span style={{ color }} className="font-semibold">{node.node_type}</span>
        </div>
        <div className="flex gap-2">
          <span className="w-24 shrink-0 font-medium text-muted">Verification</span>
          <span style={{ color }} className="capitalize">{node.verification_status}</span>
        </div>
        {Object.entries(node.properties ?? {})
          // The type is shown above; a second "Type" row repeated it as a raw code.
          .filter(([k]) => k !== "type" && k !== "node_type")
          .slice(0, 5)
          .map(([k, v]) => (
          <div key={k} className="flex gap-2">
            <span className="w-24 shrink-0 truncate font-medium text-muted">{humanLabel(k)}</span>
            <span className="min-w-0 break-words text-ink [overflow-wrap:anywhere]">{String(v ?? "—")}</span>
          </div>
        ))}
      </div>
    </div>
  );
}

// Elements are drawn as small node boxes, connections as lines, so "Unverified element" and
// "Instrumentation loop" no longer share one identical dashed swatch.
const TOPO_LEGEND = [
  { cssVar: "var(--verified)", kind: "node", label: "Verified element" },
  { cssVar: "var(--caution)", kind: "node", dashed: true, label: "Unverified element" },
  { cssVar: "var(--danger)", kind: "node", label: "Disputed element" },
  // Edge swatches match EDGE_TYPE_TOKENS in topo-data.ts.
  { cssVar: "var(--accent)", kind: "edge", label: "Flow connection" },
  { cssVar: "var(--caution)", kind: "edge", dashed: true, label: "Instrumentation loop" },
  { cssVar: "var(--muted)", kind: "edge", label: "Isolation link" },
] satisfies { cssVar: string; kind: "node" | "edge"; dashed?: boolean; label: string }[];

export function TopoLegend() {
  return (
    <div className="grid grid-cols-2 gap-x-5 gap-y-2 text-label text-muted lg:grid-cols-1">
      {TOPO_LEGEND.map(({ cssVar, kind, dashed, label }) => (
        <div key={label} className="flex items-center gap-2">
          {kind === "node"
            ? <span className={`inline-block size-3 shrink-0 rounded-sm border-2 ${dashed ? "border-dashed" : ""}`} style={{ borderColor: cssVar }} />
            : <span className={`inline-block h-0 w-6 shrink-0 self-center border-t-2 ${dashed ? "border-dashed" : ""}`} style={{ borderColor: cssVar }} />}
          {label}
        </div>
      ))}
    </div>
  );
}
