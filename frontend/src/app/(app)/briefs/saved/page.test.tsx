import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import SavedAssetPage from "../../assets/saved/page";
import SavedBriefsPage from "./page";

const search = vi.hoisted(() => ({ value: "" }));
const router = vi.hoisted(() => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }));
vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(search.value),
  usePathname: () => "/briefs/saved",
  useRouter: () => router,
}));
vi.mock("@/components/use-role", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/components/use-role")>()),
  useMe: () => ({ user_id: "u", email: "u@kairos.local", role: "engineer", site_id: "S" }),
  useRole: () => "engineer",
}));

const BRIEF = {
  brief_id: "B-1", recipient_user_id: "u", priority: "high", trigger_event_type: "work_order_created", headline: "Check the seal", body: "Body",
  action_items: [], warnings: [], sources: [], requires_countersignature: false, delivery_frozen: false, delivered_at: "2026-12-01T08:00:00Z",
};

const INBOX = { briefs: [BRIEF], suppressed_held: [], total_pending: 1, suppressed_count: 0, next_delivery_allowed_at: null, governor_state: { push_count_last_hour: 0, ceiling: 6, state: "normal" } };

/** What public/sw.js answers with: the saved copy carries the time it was saved, a live answer does not. */
function device(body: unknown, savedAt: string | null, status = 200) {
  const fetchMock = vi.fn(async (url: string) => new Response(JSON.stringify(/\/aliases$/.test(url) ? [] : /\/knowledge$/.test(url) ? { facts: [] } : body), { status, headers: savedAt ? { "x-kairos-saved-at": savedAt } : {} }));
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

describe("copies kept on the device", () => {
  beforeEach(() => { sessionStorage.clear(); router.replace.mockClear(); localStorage.setItem("kairos-token", `h.${btoa(JSON.stringify({ sub: "u", exp: 9999999999 }))}.s`); });
  afterEach(() => { cleanup(); vi.useRealTimers(); vi.unstubAllGlobals(); localStorage.clear(); search.value = ""; });

  it("lists the saved inbox", async () => {
    device(INBOX, "2026-12-01T09:00:00Z");
    render(<SavedBriefsPage />);
    expect((await screen.findAllByText("Check the seal")).length).toBeGreaterThan(0);
    expect(screen.getByRole("heading", { name: "Briefs" })).toBeInTheDocument();
  });

  it("opens one saved brief to read, not to sign", async () => {
    search.value = "id=B-1";
    device(INBOX, "2026-12-01T09:00:00Z");
    render(<SavedBriefsPage />);
    fireEvent.change(await screen.findByLabelText("Engineer signature"), { target: { value: "E. Engineer" } });
    expect(screen.getByRole("button", { name: "Connect to acknowledge" })).toBeDisabled();
  });

  it("opens the real page once Kairos answers, where the brief can be signed", async () => {
    device(INBOX, null);
    search.value = "id=B-1";
    render(<SavedBriefsPage />);
    await vi.waitFor(() => expect(router.replace).toHaveBeenLastCalledWith("/briefs/B-1"));
    cleanup();
    sessionStorage.clear();
    search.value = "id=P-101";
    device({ asset_id: "P-101", name: "Feed pump" }, null);
    render(<SavedAssetPage />);
    await vi.waitFor(() => expect(router.replace).toHaveBeenLastCalledWith("/assets/P-101"));
  });

  it("stays on the saved copy while the website itself does not answer, and does not leave twice in a minute", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    let up = false;
    search.value = "id=P-101";
    device({ asset_id: "P-101", name: "Feed pump" }, null);
    const api = globalThis.fetch;
    vi.stubGlobal("fetch", vi.fn((url: string, init?: RequestInit) => init?.method === "HEAD"
      ? (up ? Promise.resolve({ ok: true }) : Promise.reject(new TypeError("offline")))
      : api(url, init)));
    render(<SavedAssetPage />);
    expect(await screen.findByText("Feed pump")).toBeInTheDocument(); // still readable, not a skeleton
    await vi.advanceTimersByTimeAsync(16_000);
    expect(router.replace).not.toHaveBeenCalled();
    up = true;
    await vi.advanceTimersByTimeAsync(16_000);
    expect(router.replace).toHaveBeenCalledTimes(1);
    // It came straight back here: no second try at once.
    cleanup();
    render(<SavedAssetPage />);
    expect(await screen.findByText("Feed pump")).toBeInTheDocument();
    await vi.advanceTimersByTimeAsync(30_000);
    expect(router.replace).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(45_000);
    expect(router.replace).toHaveBeenCalledTimes(2);
  });

  it("says when a brief, or the whole inbox, is not on the device", async () => {
    search.value = "id=B-7";
    device(INBOX, "2026-12-01T09:00:00Z");
    const { unmount } = render(<SavedBriefsPage />);
    expect(await screen.findByText(/This brief is not saved on this device/)).toBeInTheDocument();
    unmount();
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("offline")));
    render(<SavedBriefsPage />);
    expect(await screen.findByText(/No briefs are saved on this device/)).toBeInTheDocument();
  });

  it("shows a saved asset without the parts that ask the server", async () => {
    search.value = "id=P-101";
    device({ asset_id: "P-101", name: "Feed pump" }, "2026-12-01T09:00:00Z");
    render(<SavedAssetPage />);
    expect(await screen.findByText(/need a connection/)).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Knowledge graph" })).toBeNull();
  });
});
