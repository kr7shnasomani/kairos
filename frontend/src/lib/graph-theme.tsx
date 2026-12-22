"use client";

// ReactFlow helpers shared by the three canvases. The colours come from canvas-tokens.tsx.
import { Background, MarkerType } from "@xyflow/react";

export { useCanvasTokens, type CanvasTokens } from "./canvas-tokens";

export function arrowMarker(color: string, size = 14) {
  return { type: MarkerType.ArrowClosed, width: size, height: size, color } as const;
}

/** The ground of all three canvases: a light grey between the page and a card, with a close dot grid, so
 *  the white boxes stand on it. White with faint dots read as an empty card. The library puts both
 *  colours in CSS variables, so theme tokens work here as they are. */
export function CanvasGrid() {
  return (
    <Background
      gap={16}
      size={2}
      color="color-mix(in srgb, var(--muted) 45%, transparent)"
      bgColor="color-mix(in srgb, var(--canvas) 55%, var(--surface))"
    />
  );
}
