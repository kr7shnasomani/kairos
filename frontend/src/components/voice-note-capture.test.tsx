import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fakeIndexedDB, fakeLocks } from "@/test/fake-indexeddb";
import { VOICE_NOTES_CHANGED, sendNotes, type VoiceNote } from "@/lib/voice-notes";
import { RefusedNotesBanner } from "./unsent-voice-notes";
import { VoiceNoteCapture } from "./voice-note-capture";

let recorded: (blob: Blob | null) => void;
let part: (blob: Blob) => void;
let words: (text: string) => void;
vi.mock("@/components/voice-recorder", () => ({
  VoiceRecorder: ({ onBlob, onPart, onDraft }: { onBlob: typeof recorded; onPart: typeof part; onDraft: typeof words }) => { recorded ??= onBlob; part ??= onPart; words ??= onDraft; return <p>Recorder</p>; },
}));
const path = vi.hoisted(() => ({ current: "/field/voice" }));
vi.mock("next/navigation", () => ({ usePathname: () => path.current }));

const answer = (status: number, body: unknown = {}) => new Response(JSON.stringify(body), { status });

describe("VoiceNoteCapture", () => {
  let rows: VoiceNote[];
  let fetchMock: ReturnType<typeof vi.fn>;
  let device: unknown;

  beforeEach(() => {
    const fake = fakeIndexedDB<VoiceNote>();
    rows = fake.rows;
    device = fake.indexedDB;
    fetchMock = vi.fn().mockRejectedValue(new TypeError("Failed to fetch"));
    vi.stubGlobal("indexedDB", fake.indexedDB);
    vi.stubGlobal("fetch", fetchMock);
    Object.defineProperty(navigator, "locks", { value: fakeLocks(), configurable: true });
    URL.createObjectURL = vi.fn(() => "blob:x");
    URL.revokeObjectURL = vi.fn();
    localStorage.setItem("kairos-token", `h.${btoa(JSON.stringify({ sub: "tech" }))}.s`);
    recorded = undefined as unknown as typeof recorded;
    part = undefined as unknown as typeof part;
    words = undefined as unknown as typeof words;
  });
  afterEach(() => vi.unstubAllGlobals());

  // The recorder keeps the callback it was given when recording began, so `recorded` is the first one.
  const record = async () => {
    await act(async () => recorded(new Blob(["audio"])));
    await waitFor(() => expect(rows).toHaveLength(1));
  };

  it("saves the recording when it stops, with a tag typed meanwhile, and does not list it twice", async () => {
    const view = render(<VoiceNoteCapture target="" />);
    view.rerender(<VoiceNoteCapture target="WO-1" />);
    await record();
    expect(rows[0]).toMatchObject({ target: "WO-1", submitted: false });
    expect(screen.queryByRole("heading", { name: "Not Sent Yet" })).toBeNull();

    // The page is closed without Submit, and opened again.
    view.unmount();
    render(<VoiceNoteCapture target="" />);
    expect(await screen.findByText("Not submitted")).toBeInTheDocument();
    expect(screen.getByLabelText("Asset or work order tag")).toHaveValue("WO-1");
  });

  it("saves a recording while it is being made, as one note", async () => {
    const view = render(<VoiceNoteCapture target="WO-1" />);
    await act(async () => part(new Blob(["12345"])));
    await waitFor(() => expect(rows).toHaveLength(1));
    await act(async () => part(new Blob(["1234567890"])));
    await waitFor(() => expect(rows[0].audio.size).toBe(10));
    expect(rows).toHaveLength(1);
    expect(rows[0].submitted).toBe(false);
    view.unmount(); // the app is closed before Stop
    render(<VoiceNoteCapture target="" />);
    expect(await screen.findByText("Not submitted")).toBeInTheDocument();
  });

  it("shows the draft written on the device as a draft, and keeps its last words with the note", async () => {
    render(<VoiceNoteCapture target="WO-1" />);
    act(() => words("seal"));
    expect(screen.getByText("Draft written on this device")).toBeInTheDocument();
    expect(screen.getByText(/Not checked/)).toBeInTheDocument();
    await record();
    await act(async () => words("seal replaced")); // comes after the recording has stopped
    await waitFor(() => expect(rows[0].draft).toBe("seal replaced"));
    expect(rows).toHaveLength(1);
    await act(async () => recorded(null));
    expect(screen.queryByText("Draft written on this device")).toBeNull();
  });

  it("changes to submitted when a waiting note goes out by itself", async () => {
    render(<VoiceNoteCapture target="WO-1" />);
    await record();
    fireEvent.click(screen.getByRole("button", { name: "Submit for transcription" }));
    await screen.findByRole("heading", { name: "Saved on this device" });
    fetchMock.mockImplementation(async () => answer(202, { status: "accepted" }));
    await act(async () => sendNotes());
    expect(await screen.findByRole("heading", { name: "Submitted" })).toBeInTheDocument();
  });

  // The card followed the first note after "Record another": its sending unmounted the recorder and stopped the microphone.
  it("leaves the next recording alone when an earlier note goes out", async () => {
    render(<VoiceNoteCapture target="WO-1" />);
    await record();
    fireEvent.click(screen.getByRole("button", { name: "Submit for transcription" }));
    await screen.findByRole("heading", { name: "Saved on this device" });
    fireEvent.click(screen.getByRole("button", { name: "Record another" }));
    await act(async () => part(new Blob(["second"])));
    await waitFor(() => expect(rows).toHaveLength(2));
    fetchMock.mockImplementation(async () => answer(202, { status: "accepted" }));
    await act(async () => sendNotes());
    expect(rows).toHaveLength(1);
    expect(screen.getByText("Recorder")).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Submitted" })).toBeNull();
  });

  it("goes back to the recorder when the note it reports on is deleted", async () => {
    render(<VoiceNoteCapture target="WO-1" />);
    await record();
    fireEvent.click(screen.getByRole("button", { name: "Submit for transcription" }));
    await screen.findByRole("heading", { name: "Saved on this device" });
    fireEvent.click(await screen.findByRole("button", { name: "Delete" }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Delete" }));
    expect(await screen.findByText("Recorder")).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Saved on this device" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Submit for transcription" })).toBeNull(); // nothing left to send
  });

  it("says a waiting note was refused, or was already there, once the server answers", async () => {
    render(<VoiceNoteCapture target="WO-9" />);
    await record();
    fireEvent.click(screen.getByRole("button", { name: "Submit for transcription" }));
    await screen.findByRole("heading", { name: "Saved on this device" });
    fetchMock.mockImplementation(async () => answer(404, { detail: "No work order or asset 'WO-9'." }));
    await act(async () => sendNotes());
    expect(await screen.findByRole("heading", { name: "The note was not accepted" })).toBeInTheDocument();
    fetchMock.mockImplementation(async () => answer(202, { status: "duplicate" }));
    fireEvent.click(await screen.findByRole("button", { name: "Send" }));
    expect(await screen.findByRole("heading", { name: "Already submitted" })).toBeInTheDocument();
  });

  it("sends the whole recording and drops the shorter copy when storage fills up while recording", async () => {
    render(<VoiceNoteCapture target="WO-1" />);
    await act(async () => part(new Blob(["12345"])));
    await waitFor(() => expect(rows).toHaveLength(1));
    vi.stubGlobal("indexedDB", { open: () => { throw new Error("full"); } });
    await act(async () => recorded(new Blob(["1234567890"])));
    expect(await screen.findByRole("alert")).toHaveTextContent("could not save the recording");
    vi.stubGlobal("indexedDB", device); // a delete still works on a full device
    fetchMock.mockImplementation(async () => answer(202, { status: "accepted" }));
    fireEvent.click(screen.getByRole("button", { name: "Submit for transcription" }));
    await screen.findByRole("heading", { name: "Submitted" });
    expect(((fetchMock.mock.calls[0][1].body as FormData).get("file") as File).size).toBe(10);
    await waitFor(() => expect(rows).toEqual([]));
  });

  it("says why a note could not be sent, on the card and in the list", async () => {
    fetchMock.mockImplementation(async () => answer(503));
    render(<VoiceNoteCapture target="WO-1" />);
    await record();
    fireEvent.click(screen.getByRole("button", { name: "Submit for transcription" }));
    expect(await screen.findByText(/not been sent yet\. The server had a problem\. Try again \(HTTP 503\)\. Kairos sends it/)).toBeInTheDocument();
    fireEvent.click(await screen.findByRole("button", { name: "Send" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("The server had a problem");
    fetchMock.mockRejectedValue(new TypeError("Failed to fetch"));
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("There is no connection"));
  });

  it("shows the reason a background send left, and replaces what the row said before", async () => {
    render(<VoiceNoteCapture target="WO-1" />);
    await record();
    fireEvent.click(screen.getByRole("button", { name: "Submit for transcription" }));
    fireEvent.click(await screen.findByRole("button", { name: "Send" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("There is no connection");
    fetchMock.mockImplementation(async () => answer(503));
    await act(async () => sendNotes());
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("The server had a problem"));
    expect(screen.getByText(/not been sent yet\. The server had a problem/)).toBeInTheDocument(); // the card above
    fetchMock.mockImplementation(async () => answer(404, { detail: "No work order" }));
    await act(async () => sendNotes());
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("No work order"));
  });

  it("keeps the note on screen, with the reason, when the session has ended", async () => {
    rows.push({ id: 1, user: "tech", target: "WO-1", audio: new Blob(["a"]), savedAt: new Date().toISOString(), submitted: false });
    render(<VoiceNoteCapture target="" />);
    const send = await screen.findByRole("button", { name: "Send" });
    localStorage.removeItem("kairos-token");
    fireEvent.click(send);
    expect(await screen.findByRole("alert")).toHaveTextContent("Sign in again");
  });

  it("says when a recording could not be deleted", async () => {
    rows.push({ id: 1, user: "tech", target: "WO-1", audio: new Blob(["a"]), savedAt: new Date().toISOString(), submitted: false });
    render(<VoiceNoteCapture target="" />);
    fireEvent.click(await screen.findByRole("button", { name: "Delete" }));
    vi.stubGlobal("indexedDB", { open: () => { throw new Error("busy"); } });
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Delete" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("could not delete");
  });

  describe("when this device cannot store the recording", () => {
    const leave = () => window.dispatchEvent(new Event("beforeunload", { cancelable: true })); // false: the browser asks
    beforeEach(() => vi.stubGlobal("indexedDB", { open: () => { throw new Error("full"); } }));

    it("lets a refused tag be corrected, and asks before the page is left until the note is sent", async () => {
      fetchMock.mockImplementation(async () => answer(404, { detail: "No work order" }));
      const view = render(<VoiceNoteCapture target="WO-9"><input aria-label="Tag" /></VoiceNoteCapture>);
      expect(leave()).toBe(true);
      await act(async () => recorded(new Blob(["audio"])));
      expect(leave()).toBe(false);
      fireEvent.click(screen.getByRole("button", { name: "Submit for transcription" }));
      expect(await screen.findByRole("alert")).toHaveTextContent("No work order");
      expect(screen.getByLabelText("Tag")).toBeInTheDocument();

      fetchMock.mockImplementation(async () => answer(202, { status: "accepted" }));
      view.rerender(<VoiceNoteCapture target="WO-1"><input aria-label="Tag" /></VoiceNoteCapture>);
      fireEvent.click(screen.getByRole("button", { name: "Try again" }));
      await screen.findByRole("heading", { name: "Submitted" });
      expect(fetchMock.mock.lastCall![0]).toMatch(/WO-1\/voice$/);
      expect(leave()).toBe(true);
    });

    it("never sends it under the name of someone who signed in since", async () => {
      render(<VoiceNoteCapture target="WO-1" />);
      await act(async () => recorded(new Blob(["audio"])));
      localStorage.setItem("kairos-token", `h.${btoa(JSON.stringify({ sub: "colleague" }))}.s`);
      fireEvent.click(screen.getByRole("button", { name: "Submit for transcription" }));
      expect(await screen.findByRole("alert")).toHaveTextContent("Sign in again");
      expect(fetchMock).not.toHaveBeenCalled();
    });
  });

  it("keeps the list when the device cannot be read for a moment", async () => {
    rows.push({ id: 1, user: "tech", target: "WO-1", audio: new Blob(["a"]), savedAt: new Date().toISOString(), submitted: false });
    render(<VoiceNoteCapture target="" />);
    await screen.findByText("Not submitted");
    vi.stubGlobal("indexedDB", { open: () => { throw new Error("busy"); } });
    await act(async () => { window.dispatchEvent(new Event(VOICE_NOTES_CHANGED)); });
    expect(screen.getByText("Not submitted")).toBeInTheDocument();
  });

  it("still sends a recording whose saved copy was deleted in another tab", async () => {
    render(<VoiceNoteCapture target="WO-1" />);
    await record();
    rows.length = 0;
    fetchMock.mockImplementation(async () => answer(202, { status: "accepted" }));
    fireEvent.click(screen.getByRole("button", { name: "Submit for transcription" }));
    expect(await screen.findByRole("heading", { name: "Submitted" })).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("deletes the saved copy when the recording is thrown away", async () => {
    render(<VoiceNoteCapture target="WO-1" />);
    await record();
    await act(async () => recorded(null));
    await waitFor(() => expect(rows).toEqual([]));
  });

  it("says a note without a signal is saved, never that it was submitted", async () => {
    render(<VoiceNoteCapture target="WO-1" />);
    await record();
    fireEvent.click(screen.getByRole("button", { name: "Submit for transcription" }));
    expect(await screen.findByRole("heading", { name: "Saved on this device" })).toBeInTheDocument();
    expect(await screen.findByText("Waiting to send")).toBeInTheDocument();
    expect(screen.queryByText("Submitted")).toBeNull();
  });

  it("keeps a refused note, says why, and sends it with the corrected tag", async () => {
    fetchMock.mockImplementation(async () => answer(404, { detail: "No work order or asset 'WO-9'." }));
    render(<VoiceNoteCapture target="WO-9" />);
    await record();
    fireEvent.click(screen.getByRole("button", { name: "Submit for transcription" }));
    const row = (await screen.findByText("Not accepted")).closest("li") as HTMLElement;
    expect(row).toHaveTextContent("No work order or asset 'WO-9'");

    fetchMock.mockImplementation(async () => answer(202, { status: "accepted" }));
    fireEvent.change(within(row).getByLabelText("Asset or work order tag"), { target: { value: "WO-1" } });
    fireEvent.click(within(row).getByRole("button", { name: "Send" }));
    expect(await screen.findByText("The note for WO-1 was sent.")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Submitted" })).toBeInTheDocument(); // the card above follows
    expect(rows).toEqual([]);
  });

  it("says so when the device cannot save a corrected tag", async () => {
    rows.push({ id: 1, user: "tech", target: "WO-9", audio: new Blob(["a"]), savedAt: new Date().toISOString(), submitted: false });
    render(<VoiceNoteCapture target="" />);
    const send = await screen.findByRole("button", { name: "Send" });
    vi.stubGlobal("indexedDB", { open: () => { throw new Error("full"); } });
    fireEvent.click(send);
    expect(await screen.findByRole("alert")).toHaveTextContent("could not save the change");
  });

  it("asks before it deletes a recording", async () => {
    rows.push({ id: 1, user: "tech", target: "WO-1", audio: new Blob(["a"]), savedAt: new Date().toISOString(), submitted: true });
    render(<VoiceNoteCapture target="" />);
    fireEvent.click(await screen.findByRole("button", { name: "Delete" }));
    expect(rows).toHaveLength(1);
    fireEvent.click(within(screen.getByRole("dialog", { name: "Delete This Recording?" })).getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(rows).toEqual([]));
  });

  it("sends straight away when this device cannot store the recording", async () => {
    vi.stubGlobal("indexedDB", { open: () => { throw new Error("blocked"); } });
    fetchMock.mockImplementation(async () => answer(202, { status: "accepted" }));
    render(<VoiceNoteCapture target="WO-1" />);
    await act(async () => recorded(new Blob(["audio"])));
    expect(await screen.findByRole("alert")).toHaveTextContent("could not save the recording"); // before they walk away
    fireEvent.click(screen.getByRole("button", { name: "Submit for transcription" }));
    expect(await screen.findByRole("heading", { name: "Submitted" })).toBeInTheDocument();
  });

  it("keeps a recording whose session ended while it was made, for its author", async () => {
    render(<VoiceNoteCapture target="WO-1" />);
    localStorage.removeItem("kairos-token");
    await record();
    expect(rows[0].user).toBe("tech");
  });

  it("tells the author on other pages that a note was refused", async () => {
    rows.push({ id: 1, user: "tech", target: "WO-9", audio: new Blob(["a"]), savedAt: new Date().toISOString(), submitted: true, problem: "No work order" });
    path.current = "/briefs";
    render(<RefusedNotesBanner />);
    expect(await screen.findByRole("alert")).toHaveTextContent("A voice note was not accepted");
    expect(screen.getByRole("link")).toHaveAttribute("href", "/field/voice");
    const flag = { id: 2, kind: "flag", flagId: "f", user: "tech", target: "P-9", description: "d", savedAt: new Date().toISOString(), submitted: true, problem: "Not registered" };
    rows.push(flag as unknown as VoiceNote);
    act(() => { window.dispatchEvent(new Event(VOICE_NOTES_CHANGED)); });
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("2 notes and flags were not accepted"));
    rows.shift();
    act(() => { window.dispatchEvent(new Event(VOICE_NOTES_CHANGED)); });
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("A deviation flag was not accepted"));
    expect(screen.getByRole("link")).toHaveAttribute("href", "/field/deviation");
    path.current = "/field/voice";
  });
});
