import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Brief } from "@/lib/types";
import { ackBrief, countersignBrief } from "@/lib/api";
import { BriefDetail } from "./brief-detail";

// getToken is pulled in transitively via useMe -> getMe; without it the whole-module mock
// leaves it undefined and the effect throws.
vi.mock("@/lib/api", () => ({
  ackBrief: vi.fn(),
  countersignBrief: vi.fn(),
  sendBriefFeedback: vi.fn(),
  getToken: vi.fn(() => null),
  getElicitationQuestions: vi.fn(async () => ({
    data: { session_id: "S-1", work_order_id: "WO-7", status: "questions_ready", created_at: "", questions: [{ question_id: "q0", question_text: "q", context: "", options: null, question_type: "free_text" }] },
    source: "live",
  })),
}));

// The signature box is only offered to the brief's recipient, so render as that user.
const who = vi.hoisted(() => ({ role: "engineer" }));
vi.mock("./use-role", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./use-role")>()),
  useMe: () => ({ user_id: "user-1", email: "engineer@kairos.local", role: who.role, site_id: "SITE_001" }),
}));

const brief: Brief = {
  brief_id: "BRF-101",
  recipient_user_id: "user-1",
  priority: "high",
  trigger_event_type: "shift_handover",
  headline: "Verify P-101 seal condition before restart",
  body: "The latest inspection identified a seal condition that must be reviewed before restart.",
  action_items: ["Inspect seal housing", "Record vibration reading"],
  warnings: ["Do not restart above the governed envelope."],
  sources: [{ document_id: "DOC-1", document_type: "inspection_report", title: "P-101 inspection", authority_level: 2, relevant_excerpt: "Seal wear requires engineering review.", vault_url: null, is_quarantine: false }],
  requires_countersignature: false,
  delivery_frozen: false,
  delivered_at: "2026-07-15T08:00:00Z",
  can_ack: true,
};

describe("BriefDetail", () => {
  afterEach(cleanup);

  it("uses a responsive reading and decision workspace", () => {
    render(<BriefDetail brief={brief} />);

    expect(screen.getByTestId("brief-detail-workspace")).toHaveClass("max-w-[1400px]");
    expect(screen.getByTestId("brief-detail-layout")).toHaveClass("lg:grid-cols-[minmax(0,1fr)_340px]");
    expect(screen.getByTestId("brief-content")).toHaveTextContent("What to do");
    expect(screen.getByTestId("brief-context")).toHaveTextContent("Evidence");
    // Not sticky: pinned, it slid over the evidence cards as the page scrolled.
    expect(screen.getByTestId("brief-acknowledgment")).not.toHaveClass("lg:sticky");
    expect(screen.getByLabelText("Engineer signature")).toHaveClass("min-h-9");
  });

  it("draws the sections of the text as headings and lists, and other text as written", () => {
    const body = "Permit PTW-9 in Line 3\nIsolation boundary: V-247\n\nIsolation points, 2:\n  • XV-203, gate valve\n  • XV-204\n  Double block and bleed.\n\n⚠ Unverified, 1:\n  • XV-204: “stuck”";
    render(<BriefDetail brief={{ ...brief, body }} />);
    const text = within(screen.getByTestId("brief-body"));
    expect(text.getAllByRole("heading").map((h) => h.textContent)).toEqual(["Isolation points, 2", "Unverified, 1"]);
    expect(text.getAllByRole("listitem").map((l) => l.textContent)).toEqual(["XV-203, gate valve", "XV-204", "XV-204: “stuck”"]);
    expect(text.getByText("Double block and bleed.")).toBeInTheDocument();
    expect(text.getByText(/Permit PTW-9 in Line 3/)).toHaveTextContent("Isolation boundary: V-247");
  });

  // A signature is checked and dated by the server, so it is never kept for later.
  it("says that signing needs a connection, on a saved copy and without a signal", () => {
    const signed = () => fireEvent.change(screen.getByLabelText("Engineer signature"), { target: { value: "E. Engineer" } });
    const { unmount } = render(<BriefDetail brief={brief} saved />);
    signed();
    expect(screen.getByRole("button", { name: "Connect to acknowledge" })).toBeDisabled();
    unmount();
    Object.defineProperty(navigator, "onLine", { value: false, configurable: true });
    try {
      render(<BriefDetail brief={brief} />);
      signed();
      expect(screen.getByRole("button", { name: "Connect to acknowledge" })).toBeDisabled();
    } finally {
      Reflect.deleteProperty(navigator, "onLine");
    }
    expect(ackBrief).not.toHaveBeenCalled();
  });

  // Regression guard for the dead-end this workstream fixed: a PTW brief that had been
  // acknowledged used to be unreachable — no countersign path existed, so it could never
  // be delivered. It must now render an explicit "awaiting second authority" state.
  it("shows a PTW brief as awaiting a second authority once acknowledged", () => {
    render(
      <BriefDetail
        brief={{
          ...brief,
          requires_countersignature: true,
          acknowledged_by: "eng-1",
          acknowledged_by_name: "Engineer One",
          acknowledged_at: null,
          countersigned_by: null,
        }}
      />,
    );

    const panel = screen.getByTestId("brief-countersign");
    expect(panel).toHaveTextContent("Step 2 of 2");
    // The signer is shown by name — the stored id is an opaque auth UUID.
    expect(panel).toHaveTextContent("Engineer One");
    // Unauthenticated in this test (getToken -> null), so no countersign button is offered.
    expect(panel).toHaveTextContent(/reliability engineer or administrator/i);
  });

  it("shows a fully signed PTW brief as complete", () => {
    render(
      <BriefDetail
        brief={{
          ...brief,
          requires_countersignature: true,
          acknowledged_by: "eng-1",
          acknowledged_at: "2026-07-15T09:00:00Z",
          countersigned_by: "rel-1",
          countersigned_at: "2026-07-15T09:00:00Z",
        }}
      />,
    );

    expect(screen.getByTestId("brief-acknowledgment")).toHaveTextContent("Permit signed off");
    expect(screen.queryByTestId("brief-countersign")).toBeNull();
  });

  // The page re-derived who may sign and told users of site-wide showcase
  // briefs they could not; and the read-only auditor was offered feedback the API refuses.
  it("follows the API's can_ack, and gives the compliance auditor a read-only panel", () => {
    who.role = "compliance";
    render(<BriefDetail brief={{ ...brief, can_ack: false }} />);
    const panel = screen.getByTestId("brief-acknowledgment");
    expect(panel).toHaveTextContent("Read-only: the compliance role reviews briefs but does not sign them.");
    expect(screen.queryByRole("textbox", { name: "Engineer signature" })).toBeNull();
    expect(screen.queryByText("Accurate?")).toBeNull();
    who.role = "engineer";
  });

  // Every failure said "check your connection", a refusal included.
  it.each([
    ["the server's reason", new Error("This brief was withdrawn (HTTP 409)"), /This brief was withdrawn/],
    ["a dead connection", new TypeError("Failed to fetch"), /could not be reached/],
  ])("says why an acknowledgment failed: %s", async (_name, error, shown) => {
    vi.mocked(ackBrief).mockRejectedValueOnce(error);
    render(<BriefDetail brief={brief} />);
    fireEvent.change(screen.getByLabelText("Engineer signature"), { target: { value: "Avery" } });
    fireEvent.click(screen.getByRole("button", { name: "Acknowledge" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(shown);
  });

  it("says why a countersignature failed", async () => {
    who.role = "reliability";
    vi.mocked(countersignBrief).mockRejectedValueOnce(new Error("Already countersigned (HTTP 409)"));
    render(<BriefDetail brief={{ ...brief, requires_countersignature: true, acknowledged_by: "eng-1" }} />);
    fireEvent.click(screen.getByRole("button", { name: "Countersign permit" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/permit is not delivered yet. Already countersigned/);
    who.role = "engineer";
  });

  it("numbers the action steps instead of ticking them", () => {
    render(<BriefDetail brief={brief} />);
    expect(document.querySelector("ol")?.querySelectorAll("li").length).toBe(brief.action_items.length);
  });

  // A closed permit read "acknowledged by demo@…, countersigned by demo@…" to
  // whoever opened it, because a missing name fell back to the viewer's own email.
  it("names the signers on record, never the person viewing the page", () => {
    render(<BriefDetail brief={{
      ...brief, requires_countersignature: true, can_ack: false,
      acknowledged_by: "u-lata", acknowledged_by_name: "Lata Deshmukh", acknowledged_at: "2026-07-15T09:00:00Z",
      countersigned_by: "u-rao", countersigned_by_name: "Dr. Sunita Rao", countersigned_at: "2026-07-15T09:30:00Z",
    }} />);

    const card = screen.getByTestId("brief-acknowledgment");
    expect(card).toHaveTextContent("acknowledged by Lata Deshmukh, countersigned by Dr. Sunita Rao");
    expect(card).not.toHaveTextContent("engineer@kairos.local");
  });

  it("sends the reader of a changed permit to its newer brief, and takes no signature", () => {
    who.role = "reliability";
    render(<BriefDetail brief={{ ...brief, requires_countersignature: true, can_ack: false, acknowledged_by: "u-x", replaced_by: "BRF-102" }} />);
    who.role = "engineer";

    expect(screen.getByRole("link", { name: "Open the newer brief" })).toHaveAttribute("href", "/briefs/BRF-102");
    expect(screen.queryByRole("button", { name: "Countersign permit" })).toBeNull();
    expect(screen.getByTestId("brief-acknowledgment")).toHaveTextContent("Nobody can sign this brief any more");
  });

  it("says 'the recipient' when the record has no name, not the viewer's email", () => {
    render(<BriefDetail brief={{ ...brief, can_ack: false, acknowledged_by: "u-x", acknowledged_at: "2026-07-15T09:00:00Z" }} />);

    expect(screen.getByTestId("brief-acknowledgment")).toHaveTextContent("Acknowledged by the recipient");
    expect(screen.getByTestId("brief-acknowledgment")).not.toHaveTextContent("engineer@kairos.local");
  });

  it("flags unverified input the brief draws on even when no source is marked", () => {
    render(<BriefDetail brief={{ ...brief, quarantine_flags: ["Q-1", "Q-2"] }} />);

    expect(screen.getByText(/Draws on unverified field input: 2 items/)).toBeInTheDocument();
  });

  it("says a brief built from plant events cites no document", () => {
    render(<BriefDetail brief={{ ...brief, sources: [] }} />);

    expect(screen.getByTestId("brief-context")).toHaveTextContent("From plant events, no source document.");
  });

  it("links the person who did the job to its questions and a voice note", async () => {
    who.role = "field_worker";
    render(<BriefDetail brief={{ ...brief, work_order_id: "WO-7" }} />);
    expect(await screen.findByRole("link", { name: "Answer the job questions" })).toHaveAttribute("href", "/field/elicitation/WO-7");
    expect(screen.getByRole("link", { name: "Record a voice note" })).toHaveAttribute("href", "/field/voice/WO-7");
    cleanup();

    // The auditor is refused every field write, so it is not sent there.
    who.role = "compliance";
    render(<BriefDetail brief={{ ...brief, work_order_id: "WO-7" }} />);
    expect(screen.queryByTestId("brief-job-capture")).not.toBeInTheDocument();
    who.role = "engineer";
  });
});
