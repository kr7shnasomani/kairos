"use client";

import { label } from "@/lib/labels";

import { memo, useEffect, useMemo, useState } from "react";
import {
  Handle,
  Position,
  useNodesState,
  type Node,
  type Edge,
  type NodeProps,
} from "@xyflow/react";
import { getBlastRadius } from "@/lib/api";
import { routeAllowed, useRole } from "@/components/use-role";
import type { BlastRadiusReport } from "@/lib/types";
import { Button, StatusBadge, EmptyState } from "@/components/ui";
import Link from "next/link";
import { useCanvasTokens, arrowMarker, type CanvasTokens } from "@/lib/graph-theme";
import { ColumnEdge } from "@/components/floating-edge";
import { GraphFrame } from "@/components/graph-canvas-frame";
import { CARD_H, CARD_W, GraphCard } from "@/components/graph-card";
import type { IconName } from "@/components/icon";
import { SpinnerPanel } from "@/components/skeleton";

// ── Mini diagram ─────────────────────────────────────────────────────────────

/** By the item's own type: an asset, or the link that ties it to the document. */
const ITEM_ICONS: Record<string, IconName> = {
  asset: "cube",
  document: "file-text",
  documented_by: "file-text",
  mentions_person: "user",
  mentions_organisation: "buildings",
  procedure: "clipboard-text",
};

const BlastNode = memo(function BlastNode({ data }: NodeProps) {
  const d = data as { label: string; itemType: string; isCenter: boolean };
  const h: React.CSSProperties = { opacity: 0, pointerEvents: "none", top: "50%", left: "50%" };
  return (
    <>
      <Handle type="target" position={Position.Left} isConnectable={false} style={h} />
      <GraphCard
        icon={ITEM_ICONS[d.itemType.toLowerCase()] ?? "lightbulb"}
        name={d.label}
        caption={typeLabel(d.itemType)}
        centre={d.isCenter}
        equipment={d.itemType === "asset"}
      />
      <Handle type="source" position={Position.Right} isConnectable={false} style={h} />
    </>
  );
});

const blastNodeTypes = { blast: BlastNode };
const blastEdgeTypes = { column: ColumnEdge };
const SHOWN = 12;

/** What relies on the document stands to its right, and past six items on both sides of it: two columns
 *  on one side drew lines behind boxes, and a ring overlapped its boxes past about eight items. */
const rowCount = (items: number) => (items > 6 ? Math.ceil(items / 2) : items);

function buildBlastNodes(report: BlastRadiusReport): Node[] {
  const shown = report.items.slice(0, SHOWN);
  const rows = rowCount(shown.length);
  return [
    {
      id: "__doc__",
      type: "blast",
      position: { x: 0, y: 0 },
      data: { label: report.document_id, itemType: "document", isCenter: true },
    },
    ...shown.map((item, i) => ({
      id: item.item_id,
      type: "blast",
      position: { x: (i < rows ? 1 : -1) * (CARD_W + 96), y: ((i % rows) - (rows - 1) / 2) * (CARD_H + 16) },
      data: { label: item.description, itemType: item.item_type, isCenter: false },
    })),
  ];
}

/** Dashed until a person verifies the link, as on the knowledge graph. */
function buildBlastEdges(report: BlastRadiusReport, tokens: CanvasTokens): Edge[] {
  return report.items.slice(0, SHOWN).map((item) => {
    const color = item.flagged_for_review ? tokens["--caution"] : tokens["--muted"];
    return {
      id: `e-${item.item_id}`,
      type: "column",
      source: "__doc__",
      target: item.item_id,
      style: { stroke: color, strokeWidth: 1.2, opacity: 0.7, strokeDasharray: item.flagged_for_review ? "5,4" : undefined },
      markerEnd: arrowMarker(color, 14),
    };
  });
}

/** MENTIONS_PERSON reads as "Mentions person", not a raw relationship constant. */
function typeLabel(t: string): string {
  return label(t.toLowerCase());
}

// ── Panel ─────────────────────────────────────────────────────────────────────

export function BlastRadiusPanel(props: { documentId: string }) {
  // The report is a governance read (`read_governance`); the compliance auditor can open documents
  // but not governance, so for it the panel was a permanent "could not load". Not offered instead.
  const role = useRole();
  if (role === null || !routeAllowed("/governance", role)) return null;
  return <BlastRadiusPanelInner {...props} />;
}

function BlastRadiusPanelInner({ documentId }: { documentId: string }) {
  const tokens = useCanvasTokens();
  // undefined while loading, null when the request failed: the panel used to vanish in both cases.
  const [report, setReport] = useState<BlastRadiusReport | null | undefined>(undefined);
  const [attempt, setAttempt] = useState(0);
  const [nodes, setNodes, onNodesChange] = useNodesState<Node>([]);
  const edges = useMemo(() => (report ? buildBlastEdges(report, tokens) : []), [report, tokens]);

  useEffect(() => {
    let alive = true;
    getBlastRadius(documentId)
      .then(({ data }) => {
        if (!alive) return;
        setReport(data);
        setNodes(data ? buildBlastNodes(data) : []);
      })
      .catch(() => { if (alive) setReport(null); });
    return () => { alive = false; };
  }, [documentId, attempt, setNodes]);

  return (
    <section className="mt-6 overflow-hidden rounded-xl border border-line bg-surface shadow-sm">
      <div className="border-b border-line px-4 py-4 sm:px-5">
        <h2 className="flex items-center text-xs font-bold uppercase tracking-[0.1em] text-muted">
          Blast Radius
          {report && report.affected_count > 0 && (
            <span className="tabular ml-2 bg-surface-2 px-1.5 py-0.5 text-micro font-semibold text-ink">{report.affected_count}</span>
          )}
        </h2>
        <p className="mt-1.5 text-caption text-pretty text-muted">
          What relies on this document. Each item is sent for review if the document is superseded or disputed.
        </p>
      </div>

      {report === undefined ? (
        <div className="p-3 sm:p-4"><SpinnerPanel className="h-[300px]" label="Loading blast radius" /></div>
      ) : report === null ? (
        <div role="alert" className="flex flex-wrap items-center justify-between gap-2 px-4 py-3 text-caption sm:px-5">
          <span className="text-muted">Couldn&apos;t load what relies on this document.</span>
          <Button onClick={() => { setReport(undefined); setAttempt((n) => n + 1); }}>Retry</Button>
        </div>
      ) : report.items.length === 0 ? (
        <EmptyState message="No downstream items affected." />
      ) : (
        <>
          <div className="p-3 sm:p-4">
            <GraphFrame
              // As tall as its rows need, with room under them for the buttons.
              height={Math.max(300, rowCount(Math.min(report.items.length, SHOWN)) * 68 + 150)}
              onRearrange={() => setNodes(buildBlastNodes(report))}
              nodes={nodes}
              edges={edges}
              nodeTypes={blastNodeTypes}
              edgeTypes={blastEdgeTypes}
              onNodesChange={onNodesChange}
              // A box has no details to open: they are all in the list below.
              nodesFocusable={false}
              elementsSelectable={false}
            />
          </div>

          <ul className="divide-y divide-line border-t border-line">
            {report.items.map((item) => {
              const line = "flex items-start gap-3 px-4 py-3 sm:px-5";
              const body = (
                <>
                  <span className="min-w-0 flex-1">
                    <span className="block text-caption leading-snug text-ink">{item.description}</span>
                    <span className="mt-0.5 block text-label text-muted">{typeLabel(item.item_type)}</span>
                  </span>
                  <span className="flex shrink-0 items-center gap-2">
                    {item.asset_id && <span className="text-label text-link">{item.asset_id}</span>}
                    {item.flagged_for_review && <StatusBadge tone="caution">Unverified</StatusBadge>}
                  </span>
                </>
              );
              return (
                <li key={item.item_id}>
                  {item.asset_id
                    ? <Link href={`/assets/${encodeURIComponent(item.asset_id)}`} className={`row-hover ${line}`}>{body}</Link>
                    : <div className={line}>{body}</div>}
                </li>
              );
            })}
          </ul>

          {report.affected_count > report.items.length && (
            <p className="border-t border-line px-4 py-3 text-center text-label text-muted">
              + {report.affected_count - report.items.length} more items
            </p>
          )}
        </>
      )}
    </section>
  );
}
