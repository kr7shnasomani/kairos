"use client";

// ReactFlow helpers shared by the three canvases. The colours come from canvas-tokens.tsx.
import { Background, MarkerType } from "@xyflow/react";
import { useCanvasTokens } from "./canvas-tokens";

export { useCanvasTokens, type CanvasTokens } from "./canvas-tokens";

export function arrowMarker(color: string, size = 14) {
  return { type: MarkerType.ArrowClosed, width: size, height: size, color } as const;
}

/** The dot grid for all three canvases. --line dots vanished on a white canvas, so it read as an
 *  empty card rather than a surface to drag; --muted at 35% stays visible in every theme and keeps
 *  one ratio between them. */
export function CanvasGrid({ gap = 24 }: { gap?: number }) {
  const tokens = useCanvasTokens();
  return <Background gap={gap} size={1.5} color={tokens["--muted"]} style={{ opacity: 0.35 }} />;
}
