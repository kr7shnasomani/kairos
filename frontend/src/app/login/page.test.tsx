import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  push: vi.fn(),
  replace: vi.fn(),
  login: vi.fn(),
  getMe: vi.fn(),
}));

const search = vi.hoisted(() => ({ value: "" }));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: mocks.push, replace: mocks.replace }),
  useSearchParams: () => new URLSearchParams(search.value),
}));
vi.mock("@/components/theme-toggle", () => ({ ThemeToggle: () => <span /> }));
vi.mock("@/lib/auth", () => ({ login: mocks.login, getMe: mocks.getMe }));
const token = vi.hoisted(() => ({ value: null as string | null }));
vi.mock("@/lib/api", async (importOriginal) => ({ ...(await importOriginal<typeof import("@/lib/api")>()), getToken: () => token.value }));

import LoginPage from "./page";

// The demo credentials are read once at module load (Next inlines NEXT_PUBLIC_* at build time), so
// each case sets the env first and then loads a fresh copy of the page.
async function loadPage() {
  vi.resetModules();
  return (await import("./page")).default;
}

describe("LoginPage", () => {
  afterEach(() => {
    cleanup();
    vi.unstubAllEnvs();
  });

  beforeEach(() => {
    mocks.push.mockReset();
    mocks.replace.mockReset();
    mocks.login.mockResolvedValue(undefined);
    mocks.getMe.mockResolvedValue({ role: "engineer" });
    search.value = "";
    token.value = null;
  });

  it("sends an authenticated staff user straight to the management dashboard", async () => {
    render(<LoginPage />);

    fireEvent.change(screen.getByLabelText(/email/i), { target: { value: "engineer@kairos.local" } });
    fireEvent.change(screen.getByLabelText(/password/i), { target: { value: "password" } });
    fireEvent.click(screen.getByRole("button", { name: /^sign in$/i }));

    await waitFor(() => expect(mocks.replace).toHaveBeenCalledWith("/overview"));
  });

  it("provides a back link to the public landing page", () => {
    render(<LoginPage />);

    expect(screen.getByRole("link", { name: /back to landing page/i })).toHaveAttribute("href", "/");
  });

  it("uses a responsive sign-in and workspace-context layout", () => {
    render(<LoginPage />);

    expect(screen.getByTestId("login-workspace")).toHaveClass("lg:grid-cols-[minmax(0,1fr)_minmax(360px,0.72fr)]");
    expect(screen.getByTestId("login-context")).toHaveTextContent("Enter the workspace with the context your role needs.");
    expect(screen.getByTestId("login-form-panel")).toHaveTextContent("Sign In");
    expect(screen.getByLabelText(/email/i)).toHaveClass("min-h-11");
  });

  it("hides the demo button when no demo credentials are configured", async () => {
    vi.stubEnv("NEXT_PUBLIC_DEMO_EMAIL", "");
    vi.stubEnv("NEXT_PUBLIC_DEMO_PASSWORD", "");
    const Page = await loadPage();
    render(<Page />);

    expect(screen.queryByRole("button", { name: /live demo/i })).toBeNull();
  });

  it("signs the demo button in with the configured read-only credentials and lands on the Copilot", async () => {
    vi.stubEnv("NEXT_PUBLIC_DEMO_EMAIL", "demo@kairos.local");
    vi.stubEnv("NEXT_PUBLIC_DEMO_PASSWORD", "public-demo-pw");
    mocks.getMe.mockResolvedValue({ role: "demo" });
    const Page = await loadPage();
    render(<Page />);

    fireEvent.click(screen.getByRole("button", { name: /live demo/i }));

    await waitFor(() => expect(mocks.login).toHaveBeenCalledWith("demo@kairos.local", "public-demo-pw"));
    await waitFor(() => expect(mocks.replace).toHaveBeenCalledWith("/overview"));
  });

  // Red team 2026-11-30: an expired session dropped the user on a bare form with their page forgotten.
  it("says the session ended and returns to the page the user was on", async () => {
    search.value = "next=%2Fgovernance%2Fsla&expired=1";
    render(<LoginPage />);
    expect(screen.getByRole("status")).toHaveTextContent("Your session ended");

    fireEvent.change(screen.getByLabelText(/email/i), { target: { value: "engineer@kairos.local" } });
    fireEvent.change(screen.getByLabelText(/password/i), { target: { value: "password" } });
    fireEvent.click(screen.getByRole("button", { name: /^sign in$/i }));
    await waitFor(() => expect(mocks.replace).toHaveBeenCalledWith("/governance/sla"));
  });

  it("ignores a return address that leaves the site", async () => {
    for (const bad of ["//evil.example", "https://evil.example", "/\\evil.example", "/\t/evil.example", "/\n/evil.example", "javascript:alert(1)"]) {
      cleanup();
      mocks.replace.mockReset();
      search.value = `next=${encodeURIComponent(bad)}`;
      render(<LoginPage />);
      fireEvent.change(screen.getByLabelText(/email/i), { target: { value: "engineer@kairos.local" } });
      fireEvent.change(screen.getByLabelText(/password/i), { target: { value: "password" } });
      fireEvent.click(screen.getByRole("button", { name: /^sign in$/i }));
      await waitFor(() => expect(mocks.replace).toHaveBeenCalledWith("/overview"));
    }
  });

  // Red team 2026-12-01: the demo button's sign-in showed "Signing in…" on the other button.
  it("shows the busy label on the button that was pressed", async () => {
    vi.stubEnv("NEXT_PUBLIC_DEMO_EMAIL", "demo@kairos.local");
    vi.stubEnv("NEXT_PUBLIC_DEMO_PASSWORD", "public-demo-pw");
    mocks.login.mockReturnValue(new Promise(() => {}));
    const Page = await loadPage();
    render(<Page />);

    fireEvent.click(screen.getByRole("button", { name: /live demo/i }));

    expect(await screen.findByText("Opening the demo…")).toBeInTheDocument();
    expect(screen.queryByText("Signing in…")).toBeNull();
    expect(screen.getByRole("button", { name: /^sign in/i })).toBeDisabled();
  });

  it("says when the visitor is already signed in, without redirecting", async () => {
    token.value = "a-token";
    render(<LoginPage />);

    expect(await screen.findByText("You are already signed in.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Continue" })).toHaveAttribute("href", "/overview");
    expect(mocks.replace).not.toHaveBeenCalled();
  });
});
