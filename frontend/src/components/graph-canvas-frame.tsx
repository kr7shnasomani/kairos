"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Controls, Panel, ReactFlow, useNodesInitialized, useReactFlow, type ReactFlowProps } from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { Icon } from "@/components/icon";
import { Button } from "@/components/ui";
import { CanvasGrid } from "@/lib/graph-theme";
import { cn } from "@/lib/utils";

// A wide graph needs to zoom out further than React Flow's default floor of 0.5, or "fit" and the
// zoom-out button stop working once the network is bigger than the canvas.
const MIN_ZOOM = 0.05;
const MAX_ZOOM = 2.5;
const FIT_PADDING = 0.12;
// Outside full screen the canvas fits within readable zoom only: fitting a big network at 0.23 to 0.6
// drew 2 to 7 px labels. The narrow range also gives a box the same size on every graph, however few
// it has. Pan, or open full screen, for the rest.
const READABLE_FIT = { padding: FIT_PADDING, minZoom: 0.75, maxZoom: 0.8 };
const FULL_FIT = { padding: FIT_PADDING, minZoom: MIN_ZOOM };

function GraphToolbar({ full, layoutKey, onToggleFull, onRearrange }: { full: boolean; layoutKey: number; onToggleFull: () => void; onRearrange: () => void }) {
  const { fitView } = useReactFlow();
  const measured = useNodesInitialized();
  const fit = useCallback((options: typeof FULL_FIT) => void fitView({ ...options, duration: 250 }), [fitView]);
  // Fit once every card has been measured (fitting earlier works from zero-sized cards and zooms far
  // too wide), and again whenever the canvas changes size or the layout is reset.
  useEffect(() => {
    if (!measured) return;
    const t = window.setTimeout(() => fit(full ? FULL_FIT : READABLE_FIT), 120);
    return () => window.clearTimeout(t);
  }, [measured, full, layoutKey, fit]);
  return (
    <Panel position="bottom-right" className="flex gap-1.5 sm:gap-2">
      <Button onClick={() => fit(FULL_FIT)} title="Fit the whole graph in view" className="text-caption max-sm:px-2">Fit</Button>
      <Button onClick={onRearrange} title="Put every node back where it started" className="text-caption max-sm:px-2">Rearrange</Button>
      <Button onClick={onToggleFull} title={full ? "Exit full screen (Esc)" : "Full screen"} className="text-caption max-sm:px-2">
        <Icon name={full ? "arrows-in" : "arrows-out"} size={14} />
        {full ? "Exit full screen" : "Full screen"}
      </Button>
    </Panel>
  );
}

/** The canvas the knowledge graph and the blast radius share: the dotted ground, zoom buttons, Fit,
 *  Rearrange and full screen. `children` sit on top of the drawing. */
export function GraphFrame({
  height,
  onRearrange,
  onKeyDown,
  children,
  ...flow
}: Omit<ReactFlowProps, "height"> & {
  /** Pixels, or any CSS length. */
  height: number | string;
  /** Puts the boxes back where they started. */
  onRearrange: () => void;
}) {
  const [full, setFull] = useState(false);
  const [layoutKey, setLayoutKey] = useState(0);
  const frameRef = useRef<HTMLDivElement>(null);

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

  const frame = (
    <div
      ref={frameRef}
      onKeyDown={onKeyDown}
      // w-full: without an explicit width React Flow warned (#004) and laid nodes off to the right on phones.
      className={cn("w-full overflow-hidden border border-line bg-surface", full ? "fixed inset-0 z-50 h-dvh rounded-none" : "relative rounded-xl")}
      style={full ? undefined : { height }}
    >
      <ReactFlow
        fitView
        fitViewOptions={full ? FULL_FIT : READABLE_FIT}
        minZoom={MIN_ZOOM}
        maxZoom={MAX_ZOOM}
        zoomOnDoubleClick={false}
        nodesConnectable={false}
        edgesFocusable={false}
        proOptions={{ hideAttribution: true }}
        {...flow}
      >
        <CanvasGrid />
        {/* The +/- buttons are 26 px by default; 44 px on touch screens. */}
        <Controls showInteractive={false} showFitView={false} className="[&_button]:size-11! sm:[&_button]:size-[26px]!" />
        <GraphToolbar full={full} layoutKey={layoutKey} onToggleFull={() => void toggleFull()} onRearrange={() => { onRearrange(); setLayoutKey((k) => k + 1); }} />
      </ReactFlow>
      {children}
    </div>
  );

  // The window-filling fallback goes through a portal: inside the page, an ancestor with a transform
  // (the route transition) would make `fixed` fill that ancestor instead of the window.
  return full && !document.fullscreenElement ? createPortal(frame, document.body) : frame;
}
