"use client";

import Link from "next/link";
import type { ComponentProps, ReactNode } from "react";
import { routeAllowed, useRole } from "./use-role";

/** A link that renders only for a role allowed to open its route. A compliance auditor following
 *  "Open full graph" from an asset page used to land back on /compliance with no explanation.
 *  `fallback` is what the other roles see instead: a document title must stay readable as text,
 *  or a field worker's list of linked documents is a column of bare authority badges. */
export function RouteLink({ href, fallback = null, ...rest }: ComponentProps<typeof Link> & { href: string; fallback?: ReactNode }) {
  const role = useRole();
  if (!role || !routeAllowed(href.split("?")[0], role)) return <>{fallback}</>;
  return <Link href={href} {...rest} />;
}
