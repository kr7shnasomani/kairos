"use client";

// Client-only lazy wrappers. `ssr: false` is disallowed with next/dynamic inside
// Server Components (Next 16), so these live in a "use client" module and are
// imported statically by the server pages. React Flow / browser-only UI must not SSR.
import dynamic from "next/dynamic";
import { SpinnerPanel } from "@/components/skeleton";

export const KnowledgeGraph = dynamic(
  () => import("@/components/knowledge-graph").then((m) => m.KnowledgeGraph),
  { ssr: false, loading: () => <SpinnerPanel className="h-[340px]" label="Loading the graph" /> },
);

export const BlastRadiusPanel = dynamic(
  () => import("@/components/blast-radius-panel").then((m) => m.BlastRadiusPanel),
  { ssr: false, loading: () => null },
);

export const SupersedeAction = dynamic(
  () => import("@/components/supersede-action").then((m) => m.SupersedeAction),
  { ssr: false, loading: () => null },
);
