import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fakeIndexedDB, fakeLocks } from "@/test/fake-indexeddb";
import { clearSession } from "./api";
import { VOICE_NOTE_SENT, saveFlag, saveNote, savedNotes, sendNotes, submitNote, type HeldFlag, type VoiceNote } from "./voice-notes";

const jwt = (sub: string) => `h.${btoa(JSON.stringify({ sub }))}.s`;
const signIn = (sub: string) => localStorage.setItem("kairos-token", jwt(sub));
const answer = (status: number, body: unknown = {}) => new Response(JSON.stringify(body), { status });
const audio = () => new Blob(["audio"], { type: "audio/webm" });

describe("voice notes kept on the device", () => {
  let rows: VoiceNote[];
  let fetchMock: ReturnType<typeof vi.fn>;
  const offline = () => fetchMock.mockRejectedValue(new TypeError("Failed to fetch"));

  beforeEach(() => {
    const fake = fakeIndexedDB<VoiceNote>();
    rows = fake.rows;
    fetchMock = vi.fn();
    vi.stubGlobal("indexedDB", fake.indexedDB);
    vi.stubGlobal("fetch", fetchMock);
    Object.defineProperty(navigator, "locks", { value: fakeLocks(), configurable: true });
    localStorage.clear();
    signIn("tech");
  });
  afterEach(() => vi.unstubAllGlobals());

  it("keeps a note until the server confirms it, then sends it once with the time it was recorded", async () => {
    const id = await saveNote(audio(), "");
    offline();
    expect(await submitNote(id, "WO-1")).toEqual({ status: "waiting" });
    const { savedAt } = rows[0];

    fetchMock.mockReset().mockImplementation(async () => answer(202, { status: "accepted" }));
    await Promise.all([sendNotes(), sendNotes()]); // the network returning and the tab opening, together

    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls[0][0]).toMatch(/\/elicitation\/WO-1\/voice$/);
    expect((fetchMock.mock.calls[0][1].body as FormData).get("recorded_at")).toBe(savedAt);
    expect(rows).toEqual([]);
  });

  it.each([500, 429, 408])("keeps a note for the next try after HTTP %i", async (status) => {
    fetchMock.mockImplementation(async () => answer(status));
    expect(await submitNote(await saveNote(audio(), "WO-1"), "WO-1")).toMatchObject({ status: "waiting" });
    expect(rows[0].problem).toBeUndefined();
  });

  // Only a lost connection has no reason: the screens then speak of the signal.
  it.each([
    ["HTTP 503", async () => answer(503), "The server had a problem"],
    ["a timeout", async () => { throw new DOMException("signal timed out", "TimeoutError"); }, "took too long"],
  ])("gives the reason a note is still waiting after %s", async (_name, reply, reason) => {
    fetchMock.mockImplementation(reply);
    expect(await submitNote(await saveNote(audio(), "WO-1"), "WO-1")).toEqual({ status: "waiting", reason: expect.stringContaining(reason) });
  });

  it("counts a note as sent when only its local copy could not be deleted, and clears that on the next try", async () => {
    const id = await saveNote(audio(), "WO-1");
    const works = indexedDB;
    fetchMock.mockImplementation(async () => {
      vi.stubGlobal("indexedDB", { open: () => { throw new Error("busy"); } });
      return answer(202, { status: "accepted" });
    });
    expect(await submitNote(id, "WO-1")).toEqual({ status: "sent" });
    vi.stubGlobal("indexedDB", works);
    fetchMock.mockImplementation(async () => answer(202, { status: "duplicate" }));
    await sendNotes();
    expect(rows).toEqual([]);
  });

  it("keeps a refused note with the reason, and sends it again only with a corrected tag", async () => {
    fetchMock.mockImplementation(async () => answer(404, { detail: "No work order or asset 'WO-9'." }));
    const id = await saveNote(audio(), "WO-9");
    expect(await submitNote(id, "WO-9")).toMatchObject({ status: "refused", problem: expect.stringContaining("WO-9") });
    await sendNotes();
    expect(fetchMock).toHaveBeenCalledTimes(1);

    fetchMock.mockImplementation(async () => answer(202, { status: "accepted" }));
    expect(await submitNote(id, "WO-1")).toEqual({ status: "sent" });
    expect(rows).toEqual([]);
  });

  it("sends a note again under a tag corrected while it was on its way, and never says sent after the session ended", async () => {
    const id = await saveNote(audio(), "WO-OLD");
    let reply!: (r: Response) => void;
    fetchMock.mockImplementation(() => new Promise((r) => { reply = r; }));
    const told = vi.fn();
    window.addEventListener(VOICE_NOTE_SENT, told);
    const background = submitNote(id, "WO-OLD");
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalled());
    const corrected = submitNote(id, "WO-NEW"); // pressed while the first is on its way
    fetchMock.mockImplementation(async () => answer(202, { status: "accepted" }));
    reply(answer(202, { status: "accepted" }));
    expect(await background).toEqual({ status: "sent" });
    expect(await corrected).toEqual({ status: "sent" });
    expect(told).toHaveBeenCalledTimes(1); // not for the first upload: the note was still here under its new tag
    window.removeEventListener(VOICE_NOTE_SENT, told);
    expect(fetchMock.mock.calls.map(([url]) => url.split("/").at(-2))).toEqual(["WO-OLD", "WO-NEW"]);
    expect(rows).toEqual([]);

    const late = await saveNote(audio(), "WO-1");
    fetchMock.mockReset();
    localStorage.clear();
    expect(await submitNote(late, "WO-1")).toMatchObject({ status: "waiting", reason: expect.stringContaining("Sign in again") });
    expect(fetchMock).not.toHaveBeenCalled();
    expect(rows[0]).toMatchObject({ user: "tech", submitted: true });
  });

  it("keeps the old tag's refusal off a note corrected meanwhile", async () => {
    const id = await saveNote(audio(), "WO-OLD");
    let reply!: (r: Response) => void;
    fetchMock.mockImplementation(() => new Promise((r) => { reply = r; }));
    const background = submitNote(id, "WO-OLD");
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalled());
    const corrected = submitNote(id, "WO-NEW");
    offline();
    reply(answer(404, { detail: "No work order" }));
    await background;
    expect(await corrected).toMatchObject({ status: "waiting" });
    expect(rows[0]).toMatchObject({ target: "WO-NEW", problem: undefined });
  });

  it("names an iPhone recording by what it holds, because the transcriber goes by the name", async () => {
    fetchMock.mockImplementation(async () => answer(202, { status: "accepted" }));
    await submitNote(await saveNote(new Blob(["a"], { type: "audio/mp4" }), "WO-1"), "WO-1");
    expect(((fetchMock.mock.calls[0][1].body as FormData).get("file") as File).name).toBe("recording.m4a");
  });

  it("sends the draft written on the device with the recording", async () => {
    fetchMock.mockImplementation(async () => answer(202, { status: "accepted" }));
    await submitNote(await saveNote(audio(), "WO-1", "tech", "seal replaced"), "WO-1");
    expect((fetchMock.mock.calls[0][1].body as FormData).get("device_transcript")).toBe("seal replaced");
  });

  describe("deviation flags", () => {
    const FLAG = { flagId: "6f1c0000-0000-4000-8000-000000000001", target: "P-101", description: "Bypass open" };
    const photo = () => new Blob(["photo"], { type: "image/jpeg" });
    const raised = { status: "accepted", item_id: "Q-1", asset_id: "P-101", briefs_frozen: 1, stream_entry_id: null };
    const flags = () => rows as unknown as HeldFlag[];
    const sentTo = () => fetchMock.mock.calls.map(([url]) => String(url).replace(/^.*(?=\/events)/, ""));

    it("keeps a flag made without a signal, then sends it with its id and when it was made", async () => {
      offline();
      expect(await submitNote(await saveFlag(FLAG), "P-101")).toEqual({ status: "waiting" });
      const { savedAt } = rows[0];
      fetchMock.mockReset().mockImplementation(async () => answer(201, raised));
      await Promise.all([sendNotes(), sendNotes()]);
      expect(sentTo()).toEqual(["/events/deviation-flag"]);
      expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toMatchObject({ asset_id: "P-101", description: "Bypass open", flag_id: FLAG.flagId, flagged_at: savedAt });
      expect(rows).toEqual([]);
    });

    it("keeps only the photo waiting once the server has the flag, and never raises it twice", async () => {
      fetchMock.mockImplementation(async (url: string) => {
        if (String(url).endsWith("/photo")) throw new TypeError("Failed to fetch");
        return answer(201, raised);
      });
      expect(await submitNote(await saveFlag({ ...FLAG, photo: photo() }), "P-101")).toMatchObject({ status: "waiting", raised: { item_id: "Q-1" } });
      expect(flags()[0].itemId).toBe("Q-1");
      fetchMock.mockReset().mockImplementation(async () => answer(200, { status: "accepted" }));
      await sendNotes();
      expect(sentTo()).toEqual(["/events/deviation-flag/Q-1/photo"]);
      expect(rows).toEqual([]);
    });

    it("keeps the text of a flag with an unknown tag, and corrects the same copy", async () => {
      fetchMock.mockImplementation(async () => answer(404, { detail: "Asset 'P-999' is not registered" }));
      const id = await saveFlag({ ...FLAG, target: "P-999" });
      expect(await submitNote(id, "P-999")).toMatchObject({ status: "refused", problem: expect.stringContaining("P-999") });
      expect(await saveFlag(FLAG, id)).toBe(id);
      expect(rows).toHaveLength(1);
      expect(flags()[0]).toMatchObject({ target: "P-101", description: "Bypass open", flagId: FLAG.flagId });
    });

    it("is wiped by a sign-out, for the person who signs out only", async () => {
      await saveFlag(FLAG);
      signIn("colleague");
      expect(await savedNotes()).toEqual([]);
      await saveFlag(FLAG);
      await clearSession();
      expect(rows.map((n) => n.user)).toEqual(["tech"]);
    });
  });

  it("never sends a recording nobody submitted", async () => {
    await saveNote(audio(), "WO-1");
    await sendNotes();
    expect(fetchMock).not.toHaveBeenCalled();
    expect(await savedNotes()).toHaveLength(1);
  });

  it("shows and sends a note only for the person who made it, and sign-out deletes only theirs", async () => {
    offline();
    await submitNote(await saveNote(audio(), "WO-1"), "WO-1");
    signIn("colleague");
    expect(await savedNotes()).toEqual([]);
    fetchMock.mockReset();
    await sendNotes();
    expect(fetchMock).not.toHaveBeenCalled();
    await saveNote(audio(), "WO-2");

    await clearSession();
    expect(rows.map((n) => n.user)).toEqual(["tech"]);
    await expect(saveNote(audio(), "WO-3")).rejects.toThrow(); // nobody signed in: it would have no owner
  });
});
