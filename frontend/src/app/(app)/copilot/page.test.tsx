import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { SUGGESTIONS, type CopilotAnswer } from "@/lib/copilot";
import { synthesize } from "@/lib/api";
import CopilotPage from "./page";

vi.mock("@/lib/api", () => ({
  synthesize: vi.fn(),
  submitAnswerFeedback: vi.fn().mockResolvedValue(true),
  getToken: () => null,
}));

// One source: an answer with none is withheld (no claim without provenance).
const answer = (text: string): CopilotAnswer => ({
  answer: text, sources: [{ document_id: "DOC-1", title: "Seal record", authority_level: 4, excerpt: "" }],
  confidence: 0.9, refused: false, safety_critical: false,
});

describe("CopilotPage", () => {
  beforeEach(() => {
    sessionStorage.clear();
    // jsdom has no scrollIntoView; the page scrolls to the newest turn.
    Element.prototype.scrollIntoView = vi.fn();
  });
  afterEach(cleanup);

  it("uses a full-height governed conversation workspace", () => {
    render(<CopilotPage />);

    expect(screen.getByTestId("copilot-workspace")).toHaveClass("flex", "flex-col");
    expect(screen.getByTestId("copilot-conversation")).toHaveClass("overflow-y-auto");
    expect(screen.getByTestId("copilot-composer")).toBeInTheDocument();
    expect(screen.getByLabelText("Ask the copilot")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Send" })).toBeInTheDocument();
  });

  // The composer is a growing text box: Enter sends, Shift+Enter adds a line.
  it("sends on Enter and keeps Shift+Enter for a new line", async () => {
    vi.mocked(synthesize).mockResolvedValueOnce(answer("ENTER ANSWER"));
    render(<CopilotPage />);
    const box = screen.getByLabelText("Ask the copilot");

    fireEvent.change(box, { target: { value: "Seal history of P-1101A" } });
    fireEvent.keyDown(box, { key: "Enter", shiftKey: true });
    expect(synthesize).not.toHaveBeenCalled();
    fireEvent.keyDown(box, { key: "Enter" });

    expect(await screen.findByText("ENTER ANSWER")).toBeInTheDocument();
  });

  it("drops a late answer from a conversation the user already left with New chat", async () => {
    let resolveOld: (a: CopilotAnswer) => void = () => {};
    vi.mocked(synthesize)
      .mockImplementationOnce(() => new Promise<CopilotAnswer>((r) => { resolveOld = r; }))
      .mockResolvedValueOnce(answer("NEW ANSWER"));

    render(<CopilotPage />);
    fireEvent.click(screen.getByRole("button", { name: new RegExp(SUGGESTIONS[0]!.slice(0, 20)) }));
    fireEvent.click(screen.getByRole("button", { name: "Start a new chat" }));
    fireEvent.click(screen.getByRole("button", { name: new RegExp(SUGGESTIONS[1]!.slice(0, 20)) }));
    expect(await screen.findByText(/NEW ANSWER/)).toBeInTheDocument();

    await act(async () => resolveOld(answer("OLD ANSWER")));

    expect(screen.queryByText(/OLD ANSWER/)).not.toBeInTheDocument();
    expect(screen.getByText(/NEW ANSWER/)).toBeInTheDocument();
  });

  it("sends one retry for a double click, and starts it without the text of the first try", async () => {
    let fail: (e: Error) => void = () => {};
    let stream: (text: string) => void = () => {};
    vi.mocked(synthesize).mockReset()
      .mockImplementationOnce((_q, _at, onSources, onText) => {
        onSources?.({ ...answer(""), is_synthesizing: true });
        stream = onText!;
        return new Promise<CopilotAnswer>((_, reject) => { fail = reject; });
      })
      .mockImplementation((_q, _at, onSources) => {
        onSources?.({ ...answer(""), is_synthesizing: true });
        return new Promise<CopilotAnswer>(() => {});
      });
    render(<CopilotPage />);
    fireEvent.click(screen.getByRole("button", { name: new RegExp(SUGGESTIONS[0]!.slice(0, 20)) }));
    await act(async () => stream("FIRST TRY TEXT"));
    expect(screen.getByText(/FIRST TRY TEXT/)).toBeInTheDocument();
    await act(async () => fail(new Error("The stream broke.")));

    const retry = screen.getByRole("button", { name: "Retry" });
    // One act: both clicks land before the page is drawn again.
    act(() => { retry.click(); retry.click(); });

    expect(synthesize).toHaveBeenCalledTimes(2);
    expect(screen.queryByText(/FIRST TRY TEXT/)).not.toBeInTheDocument();
  });
});
