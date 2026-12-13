"use client";

import { useIsDemo } from "@/components/use-role";

/** Hides a write action from the demo account on a record outside the showcase plant: the API
 *  fences demo writes to showcase rows (`tenant.guard_*`), so the button would only ever be refused. */
export function DemoFence({ showcase, children }: { showcase: boolean; children: React.ReactNode }) {
  return useIsDemo() && !showcase ? null : <>{children}</>;
}
