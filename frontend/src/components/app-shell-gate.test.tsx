import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AppShell } from "./app-shell";

const mocks = vi.hoisted(() => ({ getMe: vi.fn(), token: "t" as string | null, replace: vi.fn(), leaveTo: vi.fn(), logout: vi.fn(), flushQueue: vi.fn(), pending: 0, refused: [] as string[] }));
const jwt = (sub: string) => `h.${btoa(JSON.stringify({ sub }))}.s`;

vi.mock("next/navigation", () => ({ usePathname: () => "/overview", useRouter: () => ({ push: vi.fn(), replace: mocks.replace }) }));
vi.mock("@/lib/auth", () => ({ getMe: mocks.getMe, logout: mocks.logout }));
vi.mock("@/lib/idb", () => ({ flushQueue: mocks.flushQueue, pendingWrites: async () => mocks.pending, takeRejectedWrites: () => mocks.refused.splice(0) }));
vi.mock("@/lib/api", async (importActual) => ({
  ...(await importActual<typeof import("@/lib/api")>()),
  getToken: () => mocks.token,
  leaveTo: mocks.leaveTo,
  isStrictAuth: () => true,
  getPlantState: vi.fn().mockRejectedValue(new Error("offline")),
  getGovernorState: vi.fn().mockRejectedValue(new Error("offline")),
}));

describe("app shell auth gate", () => {
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it("holds the page frame while the profile loads, so nothing jumps when the shell replaces it", () => {
    mocks.getMe.mockReturnValue(new Promise(() => {}));
    render(<AppShell><p>page</p></AppShell>);

    const skeleton = screen.getByRole("status", { name: "Loading" });
    expect(skeleton.parentElement).toHaveClass("max-w-[1464px]", "px-5", "py-8");
    expect(screen.queryByText("page")).not.toBeInTheDocument();
  });

  it("keeps a signed-in user signed in when the server does not answer, and focuses the message", async () => {
    mocks.getMe.mockResolvedValue(null);
    render(<AppShell><p>page</p></AppShell>);

    const heading = await screen.findByRole("heading", { name: "Server Unavailable" });
    // Focus moves in a passive effect, which can run after the heading is first found (1 run in 6
    // failed on this before it waited).
    await waitFor(() => expect(heading).toHaveFocus());
    expect(screen.getByRole("button", { name: "Retry" })).toBeEnabled();
    expect(mocks.replace).not.toHaveBeenCalled();
  });
});

describe("app shell session", () => {
  beforeEach(() => {
    mocks.token = jwt("a");
    mocks.pending = 0;
    mocks.getMe.mockResolvedValue({ user_id: "a", email: "a@x.test", role: "engineer" });
    mocks.flushQueue.mockResolvedValue(undefined);
    mocks.logout.mockResolvedValue(undefined);
  });
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
    delete document.documentElement.dataset.savedAt;
  });

  async function open() {
    render(<AppShell><p>page</p></AppShell>);
    await screen.findByText("page");
  }
  async function clickSignOut() {
    fireEvent.click(screen.getAllByRole("button", { name: /^Open user menu, / })[0]!);
    fireEvent.click(await screen.findByRole("button", { name: "Sign out" }));
  }

  // Answers queued before the app was closed were only sent on an `online` event, which never came.
  it("sends queued writes on load, and names what the server refused", async () => {
    mocks.refused = ["work order WO-1"];
    await open();
    expect(mocks.flushQueue).toHaveBeenCalled();
    expect(await screen.findByText(/did not accept what you saved offline for work order WO-1/)).toBeInTheDocument();
  });

  it("signs out with a full page load, so no page stays in memory for the next user", async () => {
    await open();
    await clickSignOut();
    await waitFor(() => expect(mocks.leaveTo).toHaveBeenCalledWith("/login"));
    expect(mocks.logout).toHaveBeenCalledTimes(1);
  });

  it("moves focus into the account menu, keeps Tab inside, and hands it back on Escape", async () => {
    await open();
    const trigger = screen.getAllByRole("button", { name: /^Open user menu, / })[0]!;
    trigger.focus();
    fireEvent.click(trigger);
    const menu = screen.getByRole("dialog", { name: "User menu" });
    expect(menu).toContainElement(document.activeElement as HTMLElement);
    fireEvent.keyDown(document.activeElement!, { key: "Tab", shiftKey: true });
    expect(screen.getByRole("button", { name: "Sign out" })).toHaveFocus();

    fireEvent.keyDown(document.activeElement!, { key: "Escape" });
    expect(screen.queryByRole("dialog", { name: "User menu" })).toBeNull();
    expect(trigger).toHaveFocus();
  });

  it("asks before a sign-out deletes answers that were never sent", async () => {
    mocks.pending = 1;
    await open();
    await clickSignOut();
    expect(await screen.findByRole("dialog", { name: "Unsent Answers" })).toBeInTheDocument();
    expect(mocks.logout).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "Delete and sign out" }));
    await waitFor(() => expect(mocks.leaveTo).toHaveBeenCalledWith("/login"));
  });

  it("leaves the page when the user signs out in another tab, and stays for a token refresh", async () => {
    await open();
    window.dispatchEvent(new StorageEvent("storage")); // same user, new token
    expect(mocks.leaveTo).not.toHaveBeenCalled();
    sessionStorage.setItem("kairos:copilot:turns", "[1]");
    mocks.token = null;
    window.dispatchEvent(new StorageEvent("storage"));
    expect(mocks.leaveTo).toHaveBeenCalledWith(expect.stringMatching(/^\/login/));
    expect(sessionStorage.length).toBe(0);
  });

  it("says when the page is a saved copy", async () => {
    document.documentElement.dataset.savedAt = "2026-12-12T09:30:00.000Z";
    await open();
    expect(await screen.findByText(/copy saved on this device on .*2026/)).toBeInTheDocument();
  });

  // An older worker may only call the API address of the day it was installed: it blocked every profile read once that moved.
  it.each([
    ["the first visit", undefined, false],
    ["a worker for this API", "https://app.test/sw.js?api=https%3A%2F%2Fnew.test", false],
    ["a worker from before the API moved", "https://app.test/sw.js", true],
  ])("registers the service worker per API address, and starts again only when it replaces one: %s", async (_name, scriptURL, replaced) => {
    vi.stubEnv("NODE_ENV", "production");
    vi.stubEnv("NEXT_PUBLIC_API_URL", "https://new.test");
    const register = vi.fn().mockResolvedValue({});
    const listen = vi.fn();
    Object.defineProperty(navigator, "serviceWorker", {
      value: { controller: scriptURL ? { scriptURL } : null, register, addEventListener: listen, removeEventListener: vi.fn() }, configurable: true });
    try {
      await open();
      expect(register).toHaveBeenCalledWith("/sw.js?api=https%3A%2F%2Fnew.test");
      expect(listen.mock.calls.some(([event]) => event === "controllerchange")).toBe(replaced);
    } finally {
      vi.unstubAllEnvs();
      Reflect.deleteProperty(navigator, "serviceWorker");
    }
  });
});
