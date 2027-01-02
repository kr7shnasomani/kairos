import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, getOffboarding, getOffboardingQuestions, submitOffboardingResponses } from "@/lib/api";
import { getMe } from "@/lib/auth";
import OffboardingSessionPage from "./page";

vi.mock("next/navigation", () => ({ useParams: () => ({ sessionId: "P-1" }), usePathname: () => "/offboarding/P-1" }));
vi.mock("@/lib/auth", () => ({ getMe: vi.fn() }));
vi.mock("@/lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api")>()),
  getToken: () => null,
  getOffboarding: vi.fn(),
  getOffboardingQuestions: vi.fn(),
  submitOffboardingResponses: vi.fn(),
}));

const programme = {
  id: "P-1", personnel_id: "U-1", personnel_email: "priya.sharma@plant.in", retirement_date: "2999-09-30", total_sessions: 3, status: "in_progress", created_at: "2026-01-01",
  session_items: [
    { id: "S-1", session_number: 1, equipment_family: "HEAT EXCHANGER", status: "completed" as const, scheduled_for: "2026-07-01", completed_at: "2026-07-03T09:00:00Z" },
    { id: "S-2", session_number: 2, equipment_family: "Control valves", status: "questions_ready" as const, scheduled_for: "2026-07-15" },
    { id: "S-3", session_number: 3, equipment_family: "Isolation", status: "questions_ready" as const, scheduled_for: "2026-07-30" },
  ],
};
const questions = { "S-2": ["Which failure pattern appears first?", "What should the next engineer verify?"], "S-3": ["Which valve leaks first?"] };

describe("OffboardingSessionPage", () => {
  beforeEach(() => {
    vi.mocked(getMe).mockResolvedValue({ user_id: "u", email: "e@x", role: "engineer" } as never);
    vi.mocked(getOffboarding).mockResolvedValue({ data: programme, source: "live" });
    vi.mocked(getOffboardingQuestions).mockResolvedValue({ data: questions, source: "live" });
    vi.mocked(submitOffboardingResponses).mockReset();
  });
  afterEach(cleanup);

  it("renders the interview with real progress and submit gating, at every width", async () => {
    render(<OffboardingSessionPage />);

    const interview = await screen.findByTestId("offboarding-interview");
    expect(screen.getByTestId("offboarding-profile-header")).toHaveTextContent(/1\s*of\s*3\s*sessions/);
    expect(screen.getByTestId("offboarding-session-navigation")).toHaveTextContent("Heat exchanger");
    expect(screen.getByRole("button", { name: /Session 1.*completed/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Session 2/ })).toHaveAttribute("aria-current", "step");
    expect(interview).toHaveTextContent(/0\s*of\s*2\s*answered/);
    // A base column template: without one the track grew to the session list's width below lg.
    expect(screen.getByTestId("offboarding-session-navigation").parentElement).toHaveClass("grid-cols-[minmax(0,1fr)]");

    const submit = screen.getByRole("button", { name: "Submit session responses" });
    expect(submit).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Which failure pattern appears first?"), { target: { value: "Seal drag increases." } });
    fireEvent.change(screen.getByLabelText("What should the next engineer verify?"), { target: { value: "Check actuator travel." } });
    expect(interview).toHaveTextContent(/2\s*of\s*2\s*answered/);
    expect(submit).toBeEnabled();
    expect(screen.queryByText(/Use voice instead/)).not.toBeInTheDocument();
  });

  it("keeps typed answers when another session is opened and closed", async () => {
    render(<OffboardingSessionPage />);
    fireEvent.change(await screen.findByLabelText("Which failure pattern appears first?"), { target: { value: "Seal drag." } });
    fireEvent.click(screen.getByRole("button", { name: /Session 3/ }));
    expect(await screen.findByLabelText("Which valve leaks first?")).toHaveValue("");
    fireEvent.click(screen.getByRole("button", { name: /Session 2/ }));
    expect(await screen.findByLabelText("Which failure pattern appears first?")).toHaveValue("Seal drag.");
  });

  it("dates a completed session by its answer", async () => {
    render(<OffboardingSessionPage />);
    fireEvent.click(await screen.findByRole("button", { name: /Session 1/ }));
    expect(await screen.findByText("Answered 3 Jul 2026")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open the review queue" })).toHaveAttribute("href", "/governance/quarantine?type=offboarding_response");
  });

  it("gives the server's reason when a submit is refused", async () => {
    vi.mocked(submitOffboardingResponses).mockRejectedValueOnce(new ApiError(409, "This session has already been answered. (HTTP 409)"));
    render(<OffboardingSessionPage />);
    fireEvent.change(await screen.findByLabelText("Which failure pattern appears first?"), { target: { value: "a" } });
    fireEvent.change(screen.getByLabelText("What should the next engineer verify?"), { target: { value: "b" } });
    fireEvent.click(screen.getByRole("button", { name: "Submit session responses" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/not saved.*already been answered/);
  });

  it("tells an unknown programme from an outage", async () => {
    vi.mocked(getOffboarding).mockRejectedValueOnce(new ApiError(404, "Session 'P-1' not found (HTTP 404)"));
    render(<OffboardingSessionPage />);
    expect(await screen.findByRole("heading", { name: "No handover programme matches “P-1”." })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Retry" })).not.toBeInTheDocument();
    cleanup();

    vi.mocked(getOffboarding).mockRejectedValueOnce(new TypeError("Failed to fetch"));
    render(<OffboardingSessionPage />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not load the programme");
    expect(screen.getByRole("button", { name: "Retry" })).toBeInTheDocument();
  });

  it("says when the questions fail to load instead of showing an empty ready session", async () => {
    vi.mocked(getOffboardingQuestions).mockRejectedValueOnce(new TypeError("Failed to fetch"));
    render(<OffboardingSessionPage />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not load the questions for session 2");
    expect(screen.getByRole("button", { name: "Retry" })).toBeInTheDocument();
  });

  it("does not offer the demo account a form for a real expert", async () => {
    vi.mocked(getMe).mockResolvedValue({ user_id: "d", email: "demo@x", role: "demo" } as never);
    render(<OffboardingSessionPage />);
    expect(await screen.findByText(/can answer only showcase programmes/)).toBeInTheDocument();
    await waitFor(() => expect(screen.getByLabelText("Which failure pattern appears first?")).toBeDisabled());
  });
});
