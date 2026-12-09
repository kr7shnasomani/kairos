"use client";

// Interactive P&ID topology canvas for a vault document (React Flow).
import { useCallback, useEffect, useState } from "react";
import { useParams } from "next/navigation";
import Link from "next/link";
import {
  ReactFlow,
  Controls,
  useNodesState,
  useEdgesState,
  type Node,
  type Edge,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { getDocumentTopology, isNotFound, verifyTopologyElements } from "@/lib/api";
import type { TopologyNode } from "@/lib/types";
import { useFetch } from "@/lib/use-fetch";
import { CanvasGrid, useCanvasTokens } from "@/lib/graph-theme";
import { RESOLVE_ROLES, useRole, visibleTo } from "@/components/use-role";
import { Button, EmptyState, PageHeader } from "@/components/ui";
import { nodeTypes, edgeTypes, nodeVar } from "./_components/topo-node";
import { NodeDetail, TopoLegend } from "./_components/topo-panels";
import { buildLayout } from "./_components/topo-data";

import { Icon } from "@/components/icon";
import { Spinner } from "@/components/skeleton";

export default function TopologyPage() {
  return <TopologyPageInner />;
}

function TopologyPageInner() {
  const { id } = useParams<{ id: string }>();
  const tokens = useCanvasTokens();
  const [nodes, setNodes, onNodesChange] = useNodesState<Node>([]);
  const [edges, setEdges, onEdgesChange] = useEdgesState<Edge>([]);
  const [selectedNode, setSelectedNode] = useState<TopologyNode | null>(null);
  const [busyElement, setBusyElement] = useState<string | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);
  // Bumped after a verification decision to re-read derived status rather than guess it locally.
  const [refreshKey, setRefreshKey] = useState(0);
  const role = useRole();
  const canVerifyRole = visibleTo(RESOLVE_ROLES, role);

  // Live-only via the shared hook: loading → live → error+retry. There used to be a
  // `data ?? FIXTURE` here, which would have rendered fabricated elements — some labelled
  // "verified" — through the very gate this page exists to enforce. And the old `.then()`
  // had no `.catch()`, so a /topology 404 (by design for non-pid_drawing documents) left
  // the page spinning forever.
  const state = useFetch(() => getDocumentTopology(id), [id, refreshKey]);
  const topo = state.status === "live" ? state.data : null;
  const loading = state.status === "loading";
  // The backend pipeline can fall back to its own demo fixture when the vision model is
  // unreachable. That returns source:"live" with plausible elements, so it must be disclosed.
  const isDemo = topo?.topology_source === "demo_fixture";
  // A fixture is not this drawing's topology: nothing on it can be confirmed (the API refuses).
  const canVerify = canVerifyRole && !isDemo;

  // Escape closes the element panel, as it would any other overlay.
  useEffect(() => {
    if (!selectedNode) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setSelectedNode(null); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [selectedNode]);

  async function decide(elementId: string, decision: "confirmed" | "rejected") {
    if (busyElement) return;
    setBusyElement(elementId);
    setSaveError(null);
    try {
      await verifyTopologyElements(id, [{ element_id: elementId, decision }]);
      setRefreshKey((k) => k + 1);
    } catch {
      setSaveError("Verification failed to save. Your decision was not recorded, so try again.");
    } finally {
      setBusyElement(null);
    }
  }

  // Node/edge colors are baked-in token strings, so rebuild whenever the
  // topology data or the resolved theme tokens change. (Not merged with the
  // fetch effect: a theme toggle must rebuild the layout without refetching.)
  useEffect(() => {
    if (!topo) return;
    const { nodes: n, edges: e } = buildLayout(topo, tokens);
    setNodes(n);
    setEdges(e);
  }, [topo, tokens, setNodes, setEdges]);

  // Selection, not click: a node selected from the keyboard (Tab, then Enter) used to highlight
  // without ever opening its panel.
  const onSelectionChange = useCallback(({ nodes: picked }: { nodes: Node[] }) => {
    setSelectedNode(picked[0] ? (picked[0].data as unknown as TopologyNode) : null);
  }, []);

  const onPaneClick = useCallback(() => setSelectedNode(null), []);

  return (
    <div data-testid="topology-workspace" className="mx-auto max-w-[1400px]">
      <div className="flex items-center justify-between">
        <Link
          href={`/documents/${encodeURIComponent(id)}`}
          className="inline-flex min-h-11 items-center gap-1.5 text-body text-muted hover:text-ink sm:min-h-0"
        >
          <Icon name="caret-left" size={15} />
          Back to document
        </Link>
        {isDemo && (
          <span
            title="This topology was not extracted from the drawing. Do not treat it as engineering data."
            className="inline-flex items-center gap-1.5 border border-line bg-surface-2 px-2 py-0.5 text-label text-muted"
          >
            <span className="size-1.5 rounded-full bg-caution" aria-hidden="true" />
            Fixture, the vision model was unavailable
          </span>
        )}
      </div>

      <PageHeader
        compact
        className="mt-4 mb-5"
        title={state.status === "error" ? "P&ID Topology" : id}
        lede={isDemo
          ? "A stand-in topology stored when the vision model was unavailable, not read from this drawing. It is not engineering data, and nothing on it can be confirmed."
          : "Equipment, valves, instruments and flow connections read from the P&ID drawing. It stays candidate topology until an engineer confirms or rejects each element below."}
      />

      <div data-testid="topology-layout" className={`grid items-start gap-4 ${state.status === "error" ? "" : "lg:grid-cols-[minmax(0,1fr)_280px]"}`}>
        <div data-testid="topology-canvas" className="relative min-h-[420px] h-[min(62dvh,680px)] overflow-hidden rounded-xl border border-line bg-surface shadow-sm">
          {loading ? (
            <div className="flex h-full items-center justify-center">
              <Spinner label="Loading the topology" className="size-8" />
            </div>
          ) : state.status === "error" ? (
            <div data-testid="topology-error" className="flex h-full flex-col items-center justify-center gap-3 p-4 text-center">
              {isNotFound(state.error) ? (
                <EmptyState message="No P&ID topology for this document. Only documents ingested as P&ID drawings have one." />
              ) : (
                <>
                  <p role="alert" className="text-body text-muted">Couldn&apos;t load the topology. {state.error.message}</p>
                  <Button variant="ghost" onClick={state.retry}>Retry</Button>
                </>
              )}
            </div>
          ) : !topo || topo.nodes.length === 0 ? (
            <div className="flex h-full items-center justify-center p-4"><EmptyState message="No topology extracted from this document yet." /></div>
          ) : (
            <>
              <ReactFlow
                nodes={nodes}
                edges={edges}
                nodeTypes={nodeTypes}
                edgeTypes={edgeTypes}
                onNodesChange={onNodesChange}
                onEdgesChange={onEdgesChange}
                onSelectionChange={onSelectionChange}
                onPaneClick={onPaneClick}
                fitView
                fitViewOptions={{ padding: 0.15, minZoom: 0.75 }}
                proOptions={{ hideAttribution: true }}
              >
                <CanvasGrid />
                <Controls showInteractive={false} />
              </ReactFlow>
              {selectedNode && (
                <NodeDetail node={selectedNode} onClose={() => setSelectedNode(null)} />
              )}
            </>
          )}
        </div>

        {/* No legend beside "no topology": a bad id used to render the full key next to nothing. */}
        {state.status !== "error" && <aside data-testid="topology-context" className="rounded-xl border border-line bg-surface p-4 shadow-sm lg:sticky lg:top-6">
          <h2 className="text-label font-bold uppercase tracking-[0.1em] text-muted">Verification key</h2>
          <div className="mt-3"><TopoLegend /></div>
          {topo && (
            <>
              <div className="mt-4 grid grid-cols-2 gap-3 border-t border-line pt-4 text-caption">
                <div><p className="text-muted">Elements</p><p className="tabular mt-1 text-title font-semibold">{topo.nodes.length}</p></div>
                <div><p className="text-muted">Connections</p><p className="tabular mt-1 text-title font-semibold">{topo.edges.length}</p></div>
              </div>
              {/* The Layer 7 canonical gate, stated plainly. Safety-critical topology is not
                  canonical until an engineer has confirmed it element by element. */}
              <div data-testid="topology-gate" className="mt-4 border-t border-line pt-4 text-caption">
                <p className="text-muted">Engineer verification</p>
                <p className="tabular mt-1 text-body font-semibold">
                  {topo.elements_verified} of {topo.elements_total} confirmed
                  {topo.elements_disputed > 0 && (
                    <span className="text-danger">, {topo.elements_disputed} disputed</span>
                  )}
                </p>
                <p className="mt-2 text-label text-muted">
                  Safety-critical: {topo.safety_critical_verified}/{topo.safety_critical_total}
                </p>
                <p
                  className={`mt-3 rounded-lg px-2 py-1.5 text-label ${
                    topo.canonical_ready ? "bg-verified/10 text-verified" : "bg-surface-2 text-muted"
                  }`}
                >
                  {isDemo
                    ? "Fixture, not engineering data. Nothing here is verified."
                    : topo.canonical_ready
                      ? "Canonical: every safety-critical element is confirmed."
                      : "Candidate topology, not canonical until every safety-critical element is confirmed."}
                </p>
              </div>
            </>
          )}
        </aside>}
      </div>

      {topo && (
        <section data-testid="topology-register" className="mt-6">
          <h2 className="mb-3 text-label font-bold uppercase tracking-[0.1em] text-muted">
            Elements ({topo.nodes.length})
          </h2>
          {saveError && (
            <p data-testid="topology-save-error" role="alert" className="mb-3 rounded-lg border border-danger/40 bg-danger/10 px-3 py-2 text-caption text-danger">
              {saveError}
            </p>
          )}
          <div className="divide-y divide-line rounded-xl border border-line overflow-hidden">
            {topo.nodes.map((n) => {
              const color = nodeVar(n.node_type, n.verification_status);
              return (
                <div key={n.node_id} className="flex flex-wrap items-center gap-3 px-4 py-3 bg-surface">
                  <span className="size-2 rounded-full shrink-0" style={{ backgroundColor: color }} aria-hidden="true" />
                  <span className="min-w-24 shrink-0 whitespace-nowrap text-caption font-semibold">{n.label}</span>
                  <span className="text-label text-muted">{n.node_type}</span>
                  <span className="ml-auto text-label capitalize" style={{ color }}>{n.verification_status}</span>
                  {canVerify && n.verification_status === "unverified" && (
                    <><span className="flex gap-1.5">
                      <Button
                        variant="ghost"
                        onClick={() => decide(n.node_id, "confirmed")}
                        disabled={busyElement !== null}
                        aria-label={`Confirm ${n.label}`}
                      >
                        {busyElement === n.node_id ? "Saving…" : "Confirm"}
                      </Button>
                      <Button
                        variant="ghost"
                        onClick={() => decide(n.node_id, "rejected")}
                        disabled={busyElement !== null}
                        aria-label={`Reject ${n.label}`}
                      >
                        Reject
                      </Button>
                    </span></>
                  )}
                </div>
              );
            })}
          </div>
        </section>
      )}
    </div>
  );
}
