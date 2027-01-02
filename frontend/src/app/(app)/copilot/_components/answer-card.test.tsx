import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { CopilotAnswer } from "@/lib/copilot";
import { answerAsText, Answer, provisionalText } from "./answer-card";

vi.mock("@/lib/api", () => ({ submitAnswerFeedback: vi.fn().mockResolvedValue(true), getToken: () => null }));

const base: CopilotAnswer = {
  answer: null,
  sources: [],
  confidence: 0,
  refused: false,
  safety_critical: false,
};

describe("streamed answer text", () => {
  afterEach(cleanup);

  it("renders streamed text while synthesis is still running", () => {
    render(<Answer data={{ ...base, is_synthesizing: true }} streaming="The pump was last" />);

    expect(screen.getByText(/The pump was last/)).toBeInTheDocument();
    // Marked as in-progress, so it cannot be mistaken for a finished, sourced answer.
    expect(screen.getByText(/sources and confidence are attached once/i)).toBeInTheDocument();
  });

  it("falls back to the spinner when synthesizing with no text yet", () => {
    render(<Answer data={{ ...base, is_synthesizing: true }} />);

    expect(screen.getByText(/Assembling evidence/i)).toBeInTheDocument();
  });

  it("never shows streamed text once a refusal has arrived", () => {
    /* The safety gate can convert a completed answer into a refusal. If stale streamed text
       survived that transition the operator would read a claim the system just retracted —
       the exact 'hedged partial answer' the architecture forbids. */
    render(
      <Answer
        data={{ ...base, refused: true, safety_critical: true, refusal_reason: "insufficient evidence" }}
        streaming="probably about 16 bar"
      />,
    );

    expect(screen.queryByText(/probably about 16 bar/)).not.toBeInTheDocument();
    expect(screen.getByText(/Safety-critical query: sources returned for you to check/i)).toBeInTheDocument();
  });

  it("does not show streamed text alongside a completed answer", () => {
    render(
      <Answer
        data={{ ...base, answer: "Final governed answer.", confidence: 0.9 }}
        streaming="Final governed ans"
      />,
    );

    expect(screen.queryByText("Final governed ans")).not.toBeInTheDocument();
  });
});

describe("a source that still gives a replaced value", () => {
  afterEach(cleanup);
  const old = { conflict_id: "C-1", asset_id: "HE-301", parameter: "MAX_OPERATING_PRESSURE", old_value: "18.5 bar", new_value: "16.2 bar", decided: true, quote: "q", document_id: "D-SOP", title: "sop.pdf" };

  it("is named above the answer with the value that stands", () => {
    render(<Answer data={{ ...base, answer: "It is 18.5 bar.", confidence: 0.9, old_values: [old] }} />);
    expect(screen.getByRole("alert")).toHaveTextContent("sop.pdf: Max operating pressure on HE-301 is now 16.2 bar, not 18.5 bar");
  });

  it("says that a value was refused, with the one that applies when there is one", () => {
    const refused = { ...old, conflict_id: null, refused: true, old_value: "88.8 bar" };
    render(<Answer data={{ ...base, answer: "It is 88.8 bar.", confidence: 0.9, old_values: [refused, { ...refused, asset_id: "HE-302", new_value: null }] }} />);
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("a value that has been replaced or refused");
    expect(alert).toHaveTextContent("on HE-301 is not 88.8 bar: a reviewer marked that as wrong, and 16.2 bar applies");
    expect(alert).toHaveTextContent(/on HE-302 is not 88.8 bar: a reviewer marked that as wrong$/);
  });

  it("says when nobody could check, and nothing when the check found none", () => {
    const { rerender } = render(<Answer data={{ ...base, answer: "a", confidence: 0.9, old_values: null }} />);
    expect(screen.getByTestId("old-values-unchecked")).toBeInTheDocument();
    rerender(<Answer data={{ ...base, answer: "a", confidence: 0.9, old_values: [] }} />);
    expect(screen.queryByTestId("old-values-unchecked")).not.toBeInTheDocument();
    expect(screen.queryByTestId("old-values-banner")).not.toBeInTheDocument();
  });
});

describe("source cards and refusal heading", () => {
  afterEach(cleanup);

  const src = (id: string) => ({ document_id: id, title: `Title ${id}`, authority_level: 3 as const, excerpt: "" });

  it("numbers source cards in the order the model cites them", async () => {
    render(<Answer data={{ ...base, answer: "See (Document 2).", confidence: 0.9, sources: [src("A"), src("B")] }} />);
    screen.getByRole("button", { expanded: false }).click();

    expect(await screen.findByText("Document 2")).toBeInTheDocument();
    expect(screen.getByText("Document 2").nextElementSibling).toHaveTextContent("Title B");
  });

  it("marks a superseded source and an undated one, and says nothing for a source that is not a document", async () => {
    render(<Answer data={{ ...base, answer: "It was 16 bar.", confidence: 0.9, sources: [
      { ...src("OLD"), superseded: true, occurred_at: "2020-06-01T00:00:00+00:00" },
      { ...src("UNDATED"), occurred_at: null },
      src("ALIAS-REGISTER-HE-302"),
    ] }} />);
    screen.getByRole("button", { expanded: false }).click();

    expect(await screen.findByText("Dated 2020-06-01")).toBeInTheDocument();
    expect(screen.getAllByText("Superseded")).toHaveLength(1);
    expect(screen.getAllByText(/^Date/)).toHaveLength(2);
    expect(screen.getByText("Date unknown")).toBeInTheDocument();
  });

  // The backend falls back to the id as the title; the card printed the id twice.
  it("does not repeat an id that stands in for a missing title", async () => {
    render(<Answer data={{ ...base, answer: "See (Document 1).", confidence: 0.9, sources: [{ ...src("DOC-9"), title: "DOC-9" }] }} />);
    screen.getByRole("button", { expanded: false }).click();

    expect(await screen.findAllByText("DOC-9")).toHaveLength(1);
  });

  // The card is drawn while the answer is still being written; the refusal reaches the same card later.
  it("opens the sources when a streamed answer ends as a refusal, and lets the reader close them", () => {
    const sources = [src("A")];
    const { rerender } = render(<Answer data={{ ...base, is_synthesizing: true, sources }} streaming="The limit" />);
    rerender(<Answer data={{ ...base, refused: true, safety_critical: true, sources }} />);
    expect(screen.getByText("Title A")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { expanded: true }));
    expect(screen.queryByText("Title A")).not.toBeInTheDocument();
  });

  it("gives two sources from one document their own cards", () => {
    const warn = vi.spyOn(console, "error").mockImplementation(() => {});
    render(<Answer data={{ ...base, refused: true, safety_critical: true, sources: [src("PID-1"), src("PID-1")] }} />);
    expect(screen.getAllByText("Title PID-1")).toHaveLength(2);
    expect(warn).not.toHaveBeenCalled();
    warn.mockRestore();
  });

  it("renders a refusal through the shared RefusalCard with its reason", () => {
    render(<Answer data={{ ...base, refused: true, safety_critical: true, refusal_reason: "No authoritative source." }} />);

    expect(screen.getByRole("alert")).toHaveTextContent("Safety-critical query: sources returned for you to check");
    expect(screen.getByText("No authoritative source.")).toBeInTheDocument();
  });
});

describe("unreported confidence is not zero confidence", () => {
  afterEach(cleanup);
  const one = [{ document_id: "DOC-1", title: "Seal record", authority_level: 4 as const, excerpt: "" }];

  // Regression: the backend returns confidence: null whenever the synthesis output carries no
  // parseable CONFIDENCE marker — 130 of 573 non-refused answers in audit_log, ~23%. The client
  // coerced that to 0, so a perfectly good answer rendered "Low confidence 0%" and an empty
  // meter: a score the system never produced.
  it("does not call a null-confidence answer low confidence", () => {
    render(<Answer data={{ ...base, answer: "Seal replaced on 12 Mar.", confidence: null , sources: one }} />);

    expect(screen.queryByText(/Low confidence/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/0%/)).not.toBeInTheDocument();
  });

  it("says confidence was not reported rather than showing a meter", () => {
    render(<Answer data={{ ...base, answer: "Seal replaced on 12 Mar.", confidence: null , sources: one }} />);

    expect(screen.getByText(/Confidence not reported/i)).toBeInTheDocument();
    expect(screen.queryByRole("meter")).not.toBeInTheDocument();
  });

  // The other half of the fix: a genuinely low score must still warn. Without this, "stop
  // showing 0%" could be satisfied by suppressing the warning entirely.
  it("still warns when the model really did report low confidence", () => {
    render(<Answer data={{ ...base, answer: "Possibly 16 bar.", confidence: 0.4 , sources: one }} />);

    expect(screen.getByText(/Low confidence \(40%\)/i)).toBeInTheDocument();
  });

  it("still renders a real meter when confidence is reported", () => {
    render(<Answer data={{ ...base, answer: "Seal replaced on 12 Mar.", confidence: 0.9 , sources: one }} />);

    expect(screen.getByRole("meter")).toBeInTheDocument();
    expect(screen.queryByText(/Confidence not reported/i)).not.toBeInTheDocument();
  });
});

// Regression: the raw `ANSWER:` / `CONFIDENCE:` contract flashed on screen while an answer streamed.
describe("provisional streamed text", () => {
  it("drops the ANSWER: prefix and everything from the first section marker", () => {
    expect(provisionalText("ANSWER: The seal failed.\nCONFIDENCE: 0.95\nSOURCES_USED: 1,2")).toBe("The seal failed.");
  });

  it("hides a marker that has only partly arrived", () => {
    expect(provisionalText("ANSWER: The seal failed.\nCONFID")).toBe("The seal failed.");
    expect(provisionalText("ANS")).toBe("");
  });

  it("leaves ordinary answer text, including capitalised tags, untouched", () => {
    expect(provisionalText("ANSWER: Replace FSL-2240B on EQ-101")).toBe("Replace FSL-2240B on EQ-101");
  });

  it("renders the cleaned text while synthesizing", () => {
    render(<Answer data={{ ...base, is_synthesizing: true }} streaming={"ANSWER: The pump was last\nCONFIDENCE: 0.9"} />);
    expect(screen.getByText(/The pump was last/)).toBeInTheDocument();
    expect(screen.queryByText(/CONFIDENCE/)).not.toBeInTheDocument();
  });
});

// A rate-limited or no-evidence answer rendered as a blank card with feedback
// buttons, dropping the server's explanation.
describe("no answer written", () => {
  afterEach(cleanup);

  it("says why there is no answer and offers nothing to rate", () => {
    render(<Answer data={{ ...base, confidence: null, message: "Synthesis provider quota exhausted (nim returned HTTP 429)." }} />);

    expect(screen.getByTestId("copilot-no-answer")).toHaveTextContent("No answer was written.");
    expect(screen.getByTestId("copilot-no-answer")).toHaveTextContent("quota exhausted");
    expect(screen.queryByRole("button", { name: /accurate/i })).toBeNull();
  });
});


// "Safety-critical = RefusalCard only": the UI applies the backend gate's own rule as a last line.
describe("safety gate in the UI", () => {
  afterEach(cleanup);
  const field = { document_id: "DOC-F", title: "Field note", authority_level: 5 as const, excerpt: "" };
  const oem = { document_id: "DOC-O", title: "OEM manual", authority_level: 3 as const, excerpt: "" };

  it("refuses a safety-critical answer with low confidence and no authority 1 to 3 source", () => {
    render(<Answer data={{ ...base, safety_critical: true, answer: "Probably 12 bar.", confidence: 0.55, sources: [field] }} />);

    expect(screen.queryByText("Probably 12 bar.")).not.toBeInTheDocument();
    expect(screen.getAllByRole("alert")[0]).toHaveTextContent("Safety-critical query: sources returned for you to check");
  });

  it("shows a safety-critical answer the gate cleared on an OEM source", () => {
    render(<Answer data={{ ...base, safety_critical: true, answer: "12 bar per the OEM manual.", confidence: 0.55, sources: [oem] }} />);

    expect(screen.getByText("12 bar per the OEM manual.")).toBeInTheDocument();
  });
});

// "No claim without provenance": an answer with no sources is not presented as an answer.
describe("answer without sources", () => {
  afterEach(cleanup);

  it("withholds the text and offers nothing to rate", () => {
    render(<Answer data={{ ...base, answer: "Torque is 450 Nm.", confidence: 0.9, sources: [] }} />);

    expect(screen.queryByText("Torque is 450 Nm.")).not.toBeInTheDocument();
    expect(screen.getByTestId("copilot-unsourced")).toHaveTextContent("No answer is shown.");
    expect(screen.queryByRole("button", { name: /accurate/i })).toBeNull();
  });
});

describe("rate-limited answer", () => {
  afterEach(cleanup);

  it("offers a retry", () => {
    const onRetry = vi.fn();
    render(<Answer data={{ ...base, confidence: null, rate_limited: true, message: "The answer service is at its usage limit." }} onRetry={onRetry} />);

    screen.getByRole("button", { name: "Retry" }).click();
    expect(onRetry).toHaveBeenCalled();
  });

  it("makes the retry wait while another question is being answered", () => {
    render(<Answer data={{ ...base, confidence: null, rate_limited: true }} />);
    expect(screen.getByRole("button", { name: "Retry" })).toBeDisabled();
  });
});

describe("a copied answer", () => {
  it("takes its warnings and its sources along", () => {
    const text = answerAsText({
      answer: "The limit is **18.5 bar**.", confidence: 0.4, refused: false, safety_critical: false, uncertainty: "One source only.",
      sources: [{ document_id: "DOC-1", title: "sop.pdf", authority_level: 4, excerpt: "", is_quarantine: true }],
      old_values: [{ conflict_id: "c", asset_id: "HE-301", parameter: "MAX_OPERATING_PRESSURE", old_value: "18.5 bar", new_value: "16.2 bar", decided: true, quote: "", document_id: "DOC-1", title: "sop.pdf" }],
    });
    expect(text).toContain("HE-301 is now 16.2 bar, not 18.5 bar");
    expect(text).toContain("unverified field input");
    expect(text).toContain("Low confidence (40%)");
    expect(text).toContain("The limit is 18.5 bar.");
    expect(text).toContain("Caveat: One source only.");
    expect(text).toContain("1. sop.pdf (DOC-1)");
  });
});
