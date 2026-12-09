import { describe, expect, it, vi } from "vitest";

vi.mock("@/lib/auth", () => ({ getMe: vi.fn() }));

import { renderHook, waitFor } from "@testing-library/react";
import { getMe } from "@/lib/auth";
import type { User } from "@/lib/types";
import { ADMIN_VIEW_ROLES, PROMOTE_ROLES, roleHome, routeAllowed, useRole, visibleTo } from "./use-role";

describe("demo role", () => {
  it("is the demo identity and lands on the overview", () => {
    expect(roleHome("demo")).toBe("/overview");
  });

  it.each([
    "/copilot", "/briefs", "/assets", "/assets/register", "/assets/bootstrap", "/documents", "/documents/ingest",
    "/compliance", "/graph", "/settings", "/audit", "/offboarding", "/offboarding/S-1", "/governance",
    "/governance/model-gate", "/events", "/rca", "/projects", "/overview", "/overview/plant-state",
    "/overview/coverage", "/system-health", "/field/voice", "/field/deviation",
  ])("sees %s, like an admin", (path) => {
    expect(routeAllowed(path, "demo")).toBe(true);
    expect(routeAllowed(path, "admin")).toBe(true);
  });

  it("sees every control an admin sees, but that is visibility, not permission", () => {
    expect(visibleTo(PROMOTE_ROLES, "demo")).toBe(true);
    expect(visibleTo(PROMOTE_ROLES, "engineer")).toBe(false);
    expect(ADMIN_VIEW_ROLES).toEqual(["admin", "demo"]);
  });

  it("does not change what the other roles can open", () => {
    expect(routeAllowed("/audit", "field_worker")).toBe(false);
    expect(routeAllowed("/governance", "compliance")).toBe(false);
    expect(routeAllowed("/audit", "compliance")).toBe(true);
    expect(routeAllowed("/system-health", "engineer")).toBe(false);
  });
});

// Owner decision 2026-11-30: the auditor reads the source documents behind its findings
// (`read_documents` in kairos.rego), but never ingests.
describe("compliance auditor and documents", () => {
  it.each(["/documents", "/documents/DOC-1", "/documents/compare", "/documents/DOC-1/topology"])("opens %s", (path) => {
    expect(routeAllowed(path, "compliance")).toBe(true);
  });

  it("cannot open the ingest page, and the field worker still reaches no documents", () => {
    expect(routeAllowed("/documents/ingest", "compliance")).toBe(false);
    expect(routeAllowed("/documents", "field_worker")).toBe(false);
    expect(routeAllowed("/documents/ingest", "engineer")).toBe(true);
  });
});

// Owner call 2026-12-06: Projects reads only APIs the auditor may call, and a departing expert of
// any role answers their own handover (the API lists only the programmes a caller may work on).
describe("knowledge pages", () => {
  it("opens Projects to the auditor and Expert Handovers to every role", () => {
    expect(routeAllowed("/projects", "compliance")).toBe(true);
    expect(routeAllowed("/projects", "field_worker")).toBe(false);
    for (const role of ["field_worker", "compliance", "engineer"] as const) {
      expect(routeAllowed("/offboarding/P-1", role)).toBe(true);
    }
  });
});

// Every /field page is a write form, and the auditor is refused `write_api` on all of them.
describe("field pages", () => {
  it.each(["/field/voice", "/field/deviation", "/field/elicitation/WO-1"])("are closed to the auditor: %s", (path) => {
    expect(routeAllowed(path, "compliance")).toBe(false);
    expect(routeAllowed(path, "field_worker")).toBe(true);
    expect(routeAllowed(path, "engineer")).toBe(true);
  });
});

// Owner call 2026-12-06: both pages read only `/assets` APIs, which OPA serves to every role, so the
// UI no longer closes them; Overview itself stays a staff page.
describe("graph and coverage", () => {
  it.each(["field_worker", "compliance", "engineer"] as const)("open to %s", (role) => {
    expect(routeAllowed("/graph", role)).toBe(true);
    expect(routeAllowed("/overview/coverage", role)).toBe(true);
  });

  it("leaves the rest of Overview to staff", () => {
    expect(routeAllowed("/overview", "field_worker")).toBe(false);
    expect(routeAllowed("/overview/plant-state", "compliance")).toBe(false);
  });
});

describe("useRole while loading", () => {
  it("is null until the profile answers, so no gated control flashes", async () => {
    let answer!: (u: User | null) => void;
    vi.mocked(getMe).mockReturnValueOnce(new Promise<User | null>((r) => { answer = r; }));
    const { result } = renderHook(() => useRole());

    expect(result.current).toBeNull();
    expect(visibleTo(PROMOTE_ROLES, result.current)).toBe(false);
    answer({ role: "field_worker" } as User);
    await waitFor(() => expect(result.current).toBe("field_worker"));
  });
});
