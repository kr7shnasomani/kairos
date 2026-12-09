import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { RouteLink } from "./route-link";

const mocks = vi.hoisted(() => ({ role: "compliance" }));
vi.mock("@/lib/auth", () => ({ getMe: vi.fn(async () => ({ user_id: "u", role: mocks.role, site_id: "S" })) }));

// Red team 2026-11-30: a compliance auditor following a link to a staff page landed back on
// /compliance with no explanation. (/graph itself has been open to every role since 2026-12-06.)
describe("RouteLink", () => {
  afterEach(cleanup);

  it("renders nothing for a role that cannot open the route", async () => {
    mocks.role = "compliance";
    render(<RouteLink href="/rca?asset=EQ-101">Open RCA</RouteLink>);
    await new Promise((r) => setTimeout(r, 0));
    expect(screen.queryByRole("link")).toBeNull();
  });

  it("renders the fallback, not nothing, when one is given", async () => {
    mocks.role = "field_worker";
    render(<RouteLink href="/documents/DOC-1" fallback={<span>Seal datasheet</span>}>Seal datasheet</RouteLink>);
    expect(await screen.findByText("Seal datasheet")).toBeInTheDocument();
    expect(screen.queryByRole("link")).toBeNull();
  });

  it("renders the link for a role that can", async () => {
    mocks.role = "engineer";
    render(<RouteLink href="/graph?asset=EQ-101">Open full graph</RouteLink>);
    expect(await screen.findByRole("link", { name: "Open full graph" })).toHaveAttribute("href", "/graph?asset=EQ-101");
  });
});
