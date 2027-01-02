import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, getElicitationQuestions, submitElicitationResponses } from "@/lib/api";
import { enqueueWrite } from "@/lib/idb";
import ElicitationPage from "./page";

const params = vi.hoisted(() => ({ workOrderId: "WO-118" }));
vi.mock("next/navigation", () => ({ useParams: () => params, usePathname: () => "/field/elicitation/WO-1" }));
vi.mock("@/lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api")>()),
  getToken: () => null,
  getElicitationQuestions: vi.fn(),
  submitElicitationResponses: vi.fn(),
}));
vi.mock("@/lib/idb", () => ({ enqueueWrite: vi.fn() }));

const session = {
  session_id: "S-1", work_order_id: "WO-118", status: "questions_ready" as const, created_at: "2026-07-15T08:00:00Z",
  questions: [
    { question_id: "q1", question_text: "What did you observe?", context: "Record the condition at shutdown.", options: ["Noise", "Vibration"], question_type: "multiple_choice" as const },
    { question_id: "q2", question_text: "Anything else?", context: "", options: null, question_type: "free_text" as const },
  ],
};

describe("ElicitationPage", () => {
  beforeEach(() => {
    params.workOrderId = "WO-118";
    vi.mocked(getElicitationQuestions).mockResolvedValue({ data: session, source: "live" });
    vi.mocked(submitElicitationResponses).mockReset();
    vi.mocked(enqueueWrite).mockReset();
  });
  afterEach(cleanup);

  it("uses a responsive step and session-context workspace", async () => {
    render(<ElicitationPage />);
    await waitFor(() => expect(screen.getByText("What did you observe?")).toBeInTheDocument());

    expect(screen.getByTestId("elicitation-workspace")).toHaveClass("max-w-[1400px]");
    expect(screen.getByTestId("elicitation-layout")).toHaveClass("lg:grid-cols-[minmax(0,1fr)_280px]");
    expect(screen.getByTestId("elicitation-question")).toHaveTextContent("Noise");
    expect(screen.getByTestId("elicitation-context")).toHaveTextContent("WO-118");
    expect(screen.getByRole("progressbar")).toHaveTextContent("1 of 2");
    expect(screen.getByRole("button", { name: "Next" })).toHaveClass("min-h-[52px]");
  });

  it("decodes the work order in the URL before showing and requesting it", async () => {
    params.workOrderId = "WO%20A%2FB";
    render(<ElicitationPage />);
    await screen.findByText("What did you observe?");
    expect(getElicitationQuestions).toHaveBeenCalledWith("WO A/B");
    expect(screen.getByTestId("elicitation-context")).toHaveTextContent("WO A/B");
  });

  it("tells a missing interview, a failed load, an empty one and an answered one apart", async () => {
    vi.mocked(getElicitationQuestions).mockRejectedValueOnce(new ApiError(404, "No elicitation session (HTTP 404)"));
    render(<ElicitationPage />);
    expect(await screen.findByText(/There are no questions for work order/)).toHaveTextContent("There are no questions for work order WO-118.");
    expect(screen.getByText("WO-118")).toHaveClass("whitespace-nowrap"); // its hyphen is not a line break
    expect(screen.queryByRole("button", { name: "Retry" })).not.toBeInTheDocument();
    cleanup();

    vi.mocked(getElicitationQuestions).mockRejectedValueOnce(new TypeError("Failed to fetch"));
    render(<ElicitationPage />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not load the questions");
    expect(screen.getAllByRole("button", { name: "Retry" })).toHaveLength(1);
    cleanup();

    vi.mocked(getElicitationQuestions).mockResolvedValueOnce({ data: { ...session, questions: [] }, source: "live" });
    render(<ElicitationPage />);
    expect(await screen.findByText(/are not ready yet/)).toBeInTheDocument();
    cleanup();

    vi.mocked(getElicitationQuestions).mockResolvedValueOnce({ data: { ...session, status: "completed" }, source: "live" });
    render(<ElicitationPage />);
    expect(await screen.findByText(/have already been answered/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Next" })).not.toBeInTheDocument();
  });

  it("moves focus to the next question and counts only answers that hold text", async () => {
    render(<ElicitationPage />);
    fireEvent.click(await screen.findByRole("radio", { name: /Noise/ }));
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("heading", { name: "Anything else?" })));

    const box = screen.getByRole("textbox");
    fireEvent.change(box, { target: { value: "x" } });
    fireEvent.change(box, { target: { value: "  " } });
    expect(screen.getByTestId("elicitation-context")).toHaveTextContent("1 answered");
  });

  async function answerAndSubmit() {
    render(<ElicitationPage />);
    fireEvent.click(await screen.findByRole("radio", { name: /Noise/ }));
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    fireEvent.change(await screen.findByRole("textbox"), { target: { value: "Seal weeping" } });
    fireEvent.click(screen.getByRole("button", { name: "Submit responses" }));
  }

  it("does not queue a submission the server rejected, and gives its reason", async () => {
    vi.mocked(submitElicitationResponses).mockRejectedValueOnce(new ApiError(409, "This interview has already been answered (HTTP 409)"));
    await answerAndSubmit();

    expect(await screen.findByRole("alert")).toHaveTextContent(/not saved.*already been answered/);
    expect(enqueueWrite).not.toHaveBeenCalled();
  });

  it("blames the server, not the answers, for a 5xx", async () => {
    vi.mocked(submitElicitationResponses).mockRejectedValueOnce(new ApiError(503, "The server had a problem (HTTP 503)"));
    await answerAndSubmit();

    expect(await screen.findByRole("alert")).toHaveTextContent(/not confirmed as saved/);
    expect(enqueueWrite).not.toHaveBeenCalled();
  });

  it("does not queue a request that timed out: the server may still be saving it", async () => {
    vi.mocked(submitElicitationResponses).mockRejectedValueOnce(new DOMException("signal timed out", "TimeoutError"));
    await answerAndSubmit();

    expect(await screen.findByRole("alert")).toHaveTextContent(/took too long/);
    expect(enqueueWrite).not.toHaveBeenCalled();
  });

  it("queues the submission when the network is down, with the same submission id", async () => {
    vi.mocked(enqueueWrite).mockResolvedValueOnce(undefined);
    vi.mocked(submitElicitationResponses).mockRejectedValueOnce(new TypeError("Failed to fetch"));
    await answerAndSubmit();

    expect(await screen.findByText("Responses saved on this device")).toBeInTheDocument();
    const sent = vi.mocked(submitElicitationResponses).mock.calls[0]![2];
    expect(enqueueWrite).toHaveBeenCalledWith("/elicitation/WO-118/responses", "POST", expect.objectContaining({ submission_id: sent }), "work order WO-118");
  });
});
