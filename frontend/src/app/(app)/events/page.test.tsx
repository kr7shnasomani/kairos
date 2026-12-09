import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import EventsPage from "./page";

const mocks = vi.hoisted(() => ({ getEvents: vi.fn(), getEventSummary: vi.fn(), getMe: vi.fn(), postTagOut: vi.fn(), postWorkOrder: vi.fn(), push: vi.fn(), replace: vi.fn() }));

// A URL the page can change and re-read, so filter and page changes go through the address bar as in the app.
const nav = vi.hoisted(() => {
  let qs = new URLSearchParams();
  const subs = new Set<() => void>();
  return {
    get: () => qs,
    set: (s: string) => { qs = new URLSearchParams(s); subs.forEach((f) => f()); },
    subscribe: (f: () => void) => { subs.add(f); return () => { subs.delete(f); }; },
  };
});

vi.mock("@/lib/api", () => ({
  getEvents: mocks.getEvents,
  getEventSummary: mocks.getEventSummary,
  postTagOut: mocks.postTagOut,
  postWorkOrder: mocks.postWorkOrder,
  postPtw: vi.fn(),
  postInspectionComplete: vi.fn(),
  postAlarm: vi.fn(),
  postShiftHandover: vi.fn(),
}));
vi.mock("@/lib/auth", () => ({ getMe: mocks.getMe }));
vi.mock("@/components/use-role", () => ({
  useIsDemo: () => false,
  visibleTo: (roles: string[], role: string) => role === "demo" || roles.includes(role),
  useRole: () => "engineer",
  RESOLVE_ROLES: ["engineer"],
}));
vi.mock("next/navigation", async () => {
  const React = await import("react");
  return {
    useRouter: () => ({ push: mocks.push, replace: (url: string) => { mocks.replace(url); nav.set(url.split("?")[1] ?? ""); } }),
    usePathname: () => "/events",
    useSearchParams: () => React.useSyncExternalStore(nav.subscribe, nav.get),
  };
});

// jsdom has no matchMedia; useReducedMotion needs it.
window.matchMedia = ((query: string) => ({
  matches: false, media: query, addEventListener: () => {}, removeEventListener: () => {},
})) as unknown as typeof window.matchMedia;

const events = [
  { event_id: "EV/1", event_type: "alarm_acknowledged", event_subtype: null, asset_id: "P-101", site_id: "SITE-A", occurred_at: "2026-07-14T10:00:00Z", priority: "high", payload: { alarm_description: "High pressure on pump" }, correlated_event_ids: [], acknowledged: false },
  { event_id: "EV-2", event_type: "inspection_complete", event_subtype: "recurring", asset_id: "HX-2", site_id: "SITE-A", occurred_at: "2026-07-14T09:00:00Z", priority: "normal", payload: {}, correlated_event_ids: ["EV-8"], acknowledged: true },
  { event_id: "EV-3", event_type: "shift_handover", event_subtype: null, asset_id: null, site_id: "SITE-A", occurred_at: "2026-07-13T08:00:00Z", priority: "normal", payload: {}, correlated_event_ids: [], acknowledged: false },
];
const summary = {
  total: 12,
  by_priority: { normal: 9, critical: 1, high: 2 },
  by_type: { alarm_acknowledged: 5, inspection_complete: 4, shift_handover: 3 },
  daily: [{ day: "2026-07-13", normal: 1 }, { day: "2026-07-14", high: 1, normal: 1 }],
};

function mockLoaded(total = 12) {
  mocks.getMe.mockResolvedValue({ user_id: "u-1", site_id: "SITE-A" });
  mocks.getEvents.mockResolvedValue({ data: { items: events, total, limit: 25, offset: 0 }, source: "live" });
  mocks.getEventSummary.mockResolvedValue({ data: summary, source: "live" });
}

describe("EventsPage", () => {
  beforeEach(() => nav.set(""));
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it("renders the chart, filter tabs and a page of events from the server", async () => {
    mockLoaded();
    render(<EventsPage />);

    expect(await screen.findByRole("heading", { name: "Operational Events" })).toBeInTheDocument();
    expect(screen.getByTestId("events-workspace")).toHaveClass("max-w-[1400px]");
    expect(screen.getByText("Event volume")).toBeInTheDocument();
    expect((await screen.findAllByText("High pressure on pump")).length).toBeGreaterThan(0);
    expect(screen.getByText("HX-2")).toBeInTheDocument();
    expect(screen.getByText("Acknowledged")).toBeInTheDocument();
    // The table is a server page; the whole set is counted by the summary, not by what is loaded.
    expect(mocks.getEvents).toHaveBeenCalledWith({ event_type: "", priority: "", q: "", limit: 25, offset: 0 });
    expect(await screen.findByText("12 events")).toBeInTheDocument();
  });

  it("never flashes the empty state or a zero count while loading", () => {
    mocks.getMe.mockResolvedValue(null);
    mocks.getEvents.mockReturnValue(new Promise(() => {})); // never resolves
    mocks.getEventSummary.mockReturnValue(new Promise(() => {}));
    const { container } = render(<EventsPage />);

    expect(screen.queryByText(/No events/)).not.toBeInTheDocument();
    expect(screen.queryByText(/0 events/)).not.toBeInTheDocument();
    expect(container.querySelector(".animate-pulse")).toBeInTheDocument();
  });

  it("orders priority tabs by severity, with counts from the server, and filters through the API", async () => {
    mockLoaded();
    render(<EventsPage />);

    const group = await screen.findByRole("group", { name: "Priority" });
    await waitFor(() => expect(within(group).getAllByRole("button").map((b) => b.textContent)).toEqual(["All priorities", "Critical1", "High2", "Normal9"]));
    expect(screen.getByRole("group", { name: "Event type" })).toBeInTheDocument();

    fireEvent.click(within(group).getByRole("button", { name: /High/ }));
    expect(mocks.replace).toHaveBeenLastCalledWith("/events?priority=high");
    await waitFor(() => expect(mocks.getEvents).toHaveBeenLastCalledWith(expect.objectContaining({ priority: "high", offset: 0 })));
    expect(mocks.getEventSummary).toHaveBeenLastCalledWith(expect.objectContaining({ priority: "high" }));
    expect(await screen.findByText("12 of 12 events")).toBeInTheDocument();
  });

  it("searches on the server once typing pauses", async () => {
    mockLoaded();
    render(<EventsPage />);

    fireEvent.change(await screen.findByRole("textbox", { name: "Search events" }), { target: { value: "seal" } });
    await waitFor(() => expect(mocks.getEvents).toHaveBeenLastCalledWith(expect.objectContaining({ q: "seal" })));
    expect(mocks.replace).toHaveBeenLastCalledWith("/events?q=seal");

    fireEvent.click(screen.getByRole("button", { name: "Clear search" }));
    await waitFor(() => expect(mocks.getEvents).toHaveBeenLastCalledWith(expect.objectContaining({ q: "" })));
  });

  it("pages through the server's total", async () => {
    mockLoaded(60);
    render(<EventsPage />);

    expect(await screen.findByText("Showing 1–25 of 60")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    await waitFor(() => expect(mocks.getEvents).toHaveBeenLastCalledWith(expect.objectContaining({ offset: 25 })));
    expect(await screen.findByText("Showing 26–50 of 60")).toBeInTheDocument();
  });

  it("links each row's type to its event, encoded, and its asset without the brand accent", async () => {
    mockLoaded();
    render(<EventsPage />);

    expect(await screen.findByRole("link", { name: "Alarm acknowledged" })).toHaveAttribute("href", "/events/EV%2F1");
    const asset = screen.getByRole("link", { name: "P-101" });
    expect(asset).toHaveAttribute("href", "/assets/P-101");
    expect(asset).not.toHaveClass("text-accent");
  });

  it("navigates to the detail page on row click", async () => {
    mockLoaded();
    render(<EventsPage />);

    fireEvent.click((await screen.findAllByText("High pressure on pump"))[0]);
    expect(mocks.push).toHaveBeenCalledWith("/events/EV%2F1");
  });

  it("shows one error with one retry", async () => {
    mocks.getMe.mockResolvedValue(null);
    mocks.getEvents.mockRejectedValue(new Error("backend unreachable"));
    mocks.getEventSummary.mockResolvedValue({ data: summary, source: "live" });
    render(<EventsPage />);

    expect(await screen.findByText("Couldn't load operational events.")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Retry" })).toHaveLength(1);
    expect(screen.queryByText("Event volume")).not.toBeInTheDocument();
    mockLoaded();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect((await screen.findAllByText("High pressure on pump")).length).toBeGreaterThan(0);
  });

  it("attributes emitted events to the signed-in user", async () => {
    mocks.getMe.mockResolvedValue({ user_id: "operator-7", site_id: "SITE-B" });
    mocks.getEvents.mockResolvedValue({ data: { items: events, total: 3, limit: 25, offset: 0 }, source: "live" });
    mocks.getEventSummary.mockResolvedValue({ data: summary, source: "live" });
    mocks.postWorkOrder.mockResolvedValue({ status: "accepted", event_id: "EV-4" });

    render(<EventsPage />);
    fireEvent.click(await screen.findByRole("button", { name: "Emit event" }));
    await waitFor(() => expect(mocks.getMe).toHaveBeenCalled());
    // Work order is the default type: the headline flow, assigned to the signed-in user.
    fireEvent.click(screen.getByRole("button", { name: "Emit" }));

    await waitFor(() => expect(mocks.postWorkOrder).toHaveBeenCalledWith(expect.objectContaining({
      site_id: "SITE-B",
      assigned_technician_id: "operator-7",
    })));
  });
});
