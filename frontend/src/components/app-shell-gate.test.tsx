import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AppShell } from "./app-shell";

const mocks = vi.hoisted(() => ({ getMe: vi.fn(), token: "t" as string | null, replace: vi.fn() }));

vi.mock("next/navigation", () => ({ usePathname: () => "/overview", useRouter: () => ({ push: vi.fn(), replace: mocks.replace }) }));
vi.mock("@/lib/auth", () => ({ getMe: mocks.getMe, logout: vi.fn() }));
vi.mock("@/lib/idb", () => ({ flushQueue: vi.fn().mockResolvedValue(undefined), takeRejectedWrites: vi.fn().mockReturnValue(0) }));
vi.mock("@/lib/api", async (importActual) => ({
  ...(await importActual<typeof import("@/lib/api")>()),
  getToken: () => mocks.token,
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
