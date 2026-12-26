"use client";

import { createContext, useContext, useEffect, useState } from "react";
import { getMe } from "@/lib/auth";
import type { Role, User } from "@/lib/types";

/** The signed-in user, set by the shell once it knows them. A page used to ask again on every visit, so for a
 *  moment it knew nobody: System Health drew nothing at all, and its tabs came and went. */
export const ProfileContext = createContext<User | null>(null);

/** The signed-in user: `undefined` until known, `null` with no session (the development bypass). */
export function useProfile(): User | null | undefined {
  const known = useContext(ProfileContext);
  const [user, setUser] = useState<User | null>();
  useEffect(() => {
    if (!known) void getMe().then(setUser);
  }, [known]);
  return known ?? user;
}

/** The signed-in role, or `null` until it is known. It used to start as "engineer", so a
 *  field worker saw engineer controls flash on every page load. With no session at all (the
 *  development bypass, which the backend treats as an engineer) it settles on "engineer". */
export function useRole(): Role | null {
  const user = useProfile();
  return user === undefined ? null : (user?.role ?? "engineer");
}

/** The full authenticated user. Needed where identity matters and not just role — e.g. a PTW
 *  countersignature must come from a *different* person than the one who acknowledged, so the
 *  UI has to compare user ids, not just check a role. Null until it is known. */
export function useMe(): User | null {
  return useProfile() ?? null;
}

/** Roles allowed to promote a quarantine item. Matches OPA (`can_promote_quarantine`):
 *  reliability + admin only — engineers resolve conflicts but do not promote. */
export const PROMOTE_ROLES: Role[] = ["reliability", "admin"];
/** Roles allowed to resolve conflicts and deviation flags. */
export const RESOLVE_ROLES: Role[] = ["engineer", "reliability", "admin"];
/** Roles allowed to assert authority levels 1 to 3 at ingest. Matches `AUTHORITY_ASSERT_ROLES` in
 *  backend `routers/documents.py`; any other role is capped to level 4 server side. */
export const AUTHORITY_ASSERT_ROLES: Role[] = ["reliability", "admin"];
/** Roles with admin-level access (model gate, plant state, MDM bootstrap). */
const ADMIN_ROLES: Role[] = ["admin"];

/** Tooltip on the few controls the demo account cannot use: the model gate and provider probes, which
 *  spend provider quota and write statistics. Every other action works for it, on showcase data
 *  only; the API refuses any write that is not on a showcase row. */
export const DEMO_DISABLED_MESSAGE = "Not available in the demo";

/** Surfaces an admin sees (system health, model gate): admin plus the demo identity. */
export const ADMIN_VIEW_ROLES: Role[] = ["admin", "demo"];

/** Does `role` get to SEE a control that `roles` may use? The demo account sees every control an
 *  admin sees, and `DemoGate` disables the few it cannot use. Use this for visibility, never for permission. */
export function visibleTo(roles: Role[], role: Role | null): boolean {
  return role === "demo" || (role !== null && roles.includes(role));
}

/** True when the signed-in role is the demo identity. */
export function useIsDemo(): boolean {
  return useRole() === "demo";
}

/** Staff surfaces (engineers, reliability, admin) — field workers are excluded. */
const STAFF_ONLY: Role[] = ["engineer", "reliability", "admin"];

/** Staff plus the read-only compliance auditor. Used for the surfaces OPA grants it
 *  (`read_compliance`, `read_audit`, `read_documents`). Compliance is deliberately NOT in
 *  STAFF_ONLY: it must not reach governance, events, RCA or ingest. */
const STAFF_AND_COMPLIANCE: Role[] = [...STAFF_ONLY, "compliance"];

// Path-prefix access rules. First match wins; unlisted paths (e.g. /briefs, /copilot,
// /assets, /graph, /settings) are open to any authenticated role. /field is every write form the
// read-only auditor is refused (`write_api`), so it is closed to compliance. /graph and
// /overview/coverage read only `/assets` APIs, which OPA leaves open to every role (opa.py
// `_READ_ACTION_MAP`); a page closed over an open API was a UI-only gate (owner call 2026-12-06). Enforced centrally in
// the app shell so no page can be reached by URL without the right role.
const ROUTE_ACCESS: ReadonlyArray<{ prefix: string; roles: Role[] }> = [
  { prefix: "/system-health", roles: ADMIN_ROLES },
  // Before the generic /overview rule (first match wins).
  { prefix: "/overview/coverage", roles: [...STAFF_AND_COMPLIANCE, "field_worker"] },
  { prefix: "/field", roles: [...STAFF_ONLY, "field_worker"] },
  { prefix: "/overview", roles: STAFF_ONLY },
  { prefix: "/events", roles: STAFF_ONLY },
  { prefix: "/rca", roles: STAFF_ONLY },
  { prefix: "/compliance", roles: STAFF_AND_COMPLIANCE },
  { prefix: "/governance", roles: STAFF_ONLY },
  { prefix: "/audit", roles: STAFF_AND_COMPLIANCE },
  // Ingest before the generic /documents rule (first match wins): the auditor reads, never ingests.
  { prefix: "/documents/ingest", roles: STAFF_ONLY },
  { prefix: "/documents", roles: STAFF_AND_COMPLIANCE },
  { prefix: "/projects", roles: STAFF_AND_COMPLIANCE },
  // /offboarding is unlisted (open to every role): the API returns only the programmes a caller is
  // staff on or is the subject of, so the departing expert reaches their own handover.
];

/** Is `role` allowed to view `path`? Unlisted paths are open to all authenticated roles. The
 *  `demo` role sees every page an admin sees; what it cannot do is enforced per control (`DemoGate`)
 *  and by the API policy. */
export function routeAllowed(path: string, role: Role): boolean {
  if (role === "demo") return true;
  const rule = ROUTE_ACCESS.find((r) => path === r.prefix || path.startsWith(r.prefix + "/"));
  return !rule || rule.roles.includes(role);
}

/** The landing surface for a role — where an unauthorized redirect sends them.
 *  Must be a route the role can actually view, or the shell's guard bounces them straight
 *  back and the user redirect-loops: `/overview` is STAFF_ONLY, so compliance needs its own
 *  home rather than the default. */
export function roleHome(role: Role): string {
  if (role === "field_worker") return "/briefs";
  if (role === "compliance") return "/compliance";
  if (role === "demo") return "/overview";
  return "/overview";
}
