import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { GOVERNOR_UPDATED } from "@/lib/api";
import type { BriefsResponse } from "@/lib/types";
import { BriefInbox } from "./brief-inbox";

const push = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));

const response: BriefsResponse = {
  briefs: [],
  total_pending: 4,
  suppressed_count: 0,
  governor_state: { push_count_last_hour: 2, ceiling: 8, state: "normal" },
  next_delivery_allowed_at: null,
};

describe("BriefInbox", () => {
  afterEach(cleanup);

  // The pending and critical chips only repeated the tab counts; the governor gauge is live state.
  it("uses one compact toolbar with the governor gauge only", () => {
    render(<BriefInbox response={response} />);

    expect(screen.getByTestId("brief-toolbar")).toHaveClass("md:flex-row");
    expect(screen.queryByText(/4 pending/)).not.toBeInTheDocument();
    expect(screen.getByText("2/8")).toBeInTheDocument();
  });

  it("says when the page holds fewer briefs than are pending", () => {
    const brief = {
      brief_id: "b-1", asset_id: "EQ-101", recipient_user_id: "u1", priority: "normal" as const,
      trigger_event_type: "work_order_created", headline: "Seal check", body: "", action_items: [],
      warnings: [], sources: [], requires_countersignature: false, delivery_frozen: false,
      delivered_at: "2026-08-22T10:00:00Z",
    } as BriefsResponse["briefs"][number];
    render(<BriefInbox response={{ ...response, briefs: [brief], total_pending: 60 }} />);

    expect(screen.getByRole("status")).toHaveTextContent("Showing the 1 highest-priority unread briefs of 60");
  });

  it("reserves warning colors for status that needs action", () => {
    render(<BriefInbox response={{
      ...response,
      total_pending: 0,
      suppressed_count: 2,
      governor_state: { ...response.governor_state, state: "suppressed" },
    }} />);

    expect(screen.getByText("2/8").parentElement).toHaveClass("text-danger-ink");
  });

  // A closed permit sat above seven unread briefs; only permits still owed a signature float.
  it("orders open permits, then unread, then acknowledged within a priority", () => {
    const b = (id: string, over: Partial<BriefsResponse["briefs"][number]> = {}) => ({
      brief_id: id, asset_id: "EQ-101", recipient_user_id: "u1", priority: "high" as const,
      trigger_event_type: "work_order_created", headline: id, body: "", action_items: [],
      warnings: [], sources: [], requires_countersignature: false, delivery_frozen: false,
      delivered_at: "2026-08-22T10:00:00Z", ...over,
    }) as BriefsResponse["briefs"][number];
    render(<BriefInbox response={{ ...response, briefs: [
      b("Closed permit", { requires_countersignature: true, acknowledged_by: "u2", countersigned_by: "u3", acknowledged_at: "2026-08-22T11:00:00Z" }),
      b("Read brief", { acknowledged_at: "2026-08-22T11:00:00Z" }),
      b("Unread brief"),
      b("Open permit", { requires_countersignature: true }),
    ] }} />);

    const order = screen.getAllByRole("link").map((a) => a.textContent);
    expect(order).toEqual(["Open permit", "Unread brief", "Closed permit", "Read brief"]);
  });

  // One table per priority: critical cannot be folded away, high is open, routine groups start closed.
  it("groups briefs into priority tables, critical always visible", () => {
    const b = (id: string, priority: BriefsResponse["briefs"][number]["priority"]) => ({
      brief_id: id, asset_id: "EQ-101", recipient_user_id: "u1", priority,
      trigger_event_type: "ptw_generated", headline: id, body: "", action_items: [],
      warnings: [], sources: [], requires_countersignature: priority === "critical", delivery_frozen: false,
      delivered_at: "2026-08-22T10:00:00Z",
    }) as BriefsResponse["briefs"][number];
    render(<BriefInbox response={{ ...response, briefs: [b("Crit", "critical"), b("Hi", "high"), b("Lo", "low")] }} />);

    expect(screen.getByRole("region", { name: "Critical briefs" }).querySelector("[aria-expanded]")).toBeNull();
    expect(within(screen.getByRole("region", { name: "High briefs" })).getByRole("button", { expanded: true })).toHaveAttribute("aria-expanded", "true");
    const low = screen.getByRole("region", { name: "Low briefs" });
    expect(within(low).getByRole("button", { expanded: false })).toBeInTheDocument();
    expect(within(low).queryByRole("table")).not.toBeInTheDocument();
    // ptw and ptw_generated read as one kind
    expect(screen.getAllByText("Permit to Work").length).toBeGreaterThan(0);
    expect(screen.queryByRole("tab", { name: /Critical/ })).not.toBeInTheDocument();
  });
});

describe("held briefs", () => {
  afterEach(cleanup);

  const held = {
    brief_id: "b-held",
    asset_id: "EQ-101",
    recipient_user_id: "u1",
    priority: "high" as const,
    trigger_event_type: "vibration_alarm",
    headline: "Bearing vibration above 2-sigma baseline",
    body: "",
    action_items: [],
    warnings: [],
    sources: [],
    requires_countersignature: false,
    delivery_frozen: false,
    delivered_at: "2026-08-22T10:00:00Z",
  };

  it("shows which briefs are held, not just how many", () => {
    render(<BriefInbox response={{
      ...response,
      suppressed_count: 1,
      suppressed_held: [held],
      governor_state: { ...response.governor_state, state: "suppressed" },
    }} />);

    // the operator can judge relevance: asset and headline, not a bare counter
    expect(screen.getByText(/EQ-101/)).toBeInTheDocument();
    expect(screen.getByText(/Bearing vibration above 2-sigma baseline/)).toBeInTheDocument();
  });

  it("renders nothing extra when the governor is holding nothing", () => {
    render(<BriefInbox response={{
      ...response,
      suppressed_count: 2,
      governor_state: { ...response.governor_state, state: "suppressed" },
    }} />);

    // count still shown, but no held list when the backend sent none
    expect(screen.queryByText(/EQ-101/)).not.toBeInTheDocument();
  });
});

describe("governor card", () => {
  afterEach(cleanup);
  const queued = {
    brief_id: "b-q", asset_id: null, recipient_user_id: "u1", priority: "normal" as const, trigger_event_type: "shift_handover",
    headline: "Shift handover: 1 open work orders, 2 alarms", body: "", action_items: [], warnings: [], sources: [],
    requires_countersignature: false, delivery_frozen: false, delivered_at: "2026-08-22T10:00:00Z",
  };

  it("is a calm summary below the ceiling and keeps the queue closed until asked for", () => {
    render(<BriefInbox response={{ ...response, suppressed_count: 10, suppressed_held: [queued] }} />);
    expect(screen.getByText("10 routine briefs queued")).toBeInTheDocument();
    expect(screen.getByLabelText("Brief delivery governor")).not.toHaveClass("bg-danger");
    expect(screen.queryByText(/governor suppressed/)).not.toBeInTheDocument();
    const details = screen.getByText("Show the queued briefs").closest("details")!;
    expect(details).not.toHaveAttribute("open");
    expect(details).toHaveTextContent("Shift handover: 1 open work orders, 2 alarms");
  });

  it("shows a brief with no asset by its headline alone", () => {
    render(<BriefInbox response={{ ...response, suppressed_count: 1, suppressed_held: [queued] }} />);
    expect(screen.getByText("Show the queued briefs").closest("details")!.textContent).not.toMatch(/DEMO-GENERAL|null/);
  });

  it("hands its governor count to the rail, which read it before this page recorded the pushes", () => {
    const seen = vi.fn();
    window.addEventListener(GOVERNOR_UPDATED, seen);
    render(<BriefInbox response={response} />);
    window.removeEventListener(GOVERNOR_UPDATED, seen);
    expect((seen.mock.calls[0][0] as CustomEvent).detail).toEqual({ push_count_last_hour: 2, ceiling: 8, state: "normal" });
  });
});
