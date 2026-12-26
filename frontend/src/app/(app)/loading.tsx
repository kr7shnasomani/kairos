import { Reveal } from "@/components/reveal";
import { RouteSkeleton } from "@/components/route-skeleton";

// Shown while any (app) route segment fetches on navigation. Server pages suspend here;
// client pages render their own in-component state. Each path gets its own page outline.
export default function Loading() {
  return <Reveal><RouteSkeleton /></Reveal>;
}
