// Voice notes kept on this device until the server has them. IndexedDB, because it holds the audio itself.
// Unlike idb.ts, a note the server refuses is kept: a wrong tag can be corrected, a lost recording cannot.
import { errorStatus, getToken, submitVoiceNote, tokenUserId } from "./api";
import { open } from "./idb";
import { plainError } from "./utils";

const DB = "kairos-voice-notes";
const STORE = "notes";
/** Fired on `window` after every change to the saved notes. */
export const VOICE_NOTES_CHANGED = "kairos:voice-notes-changed";
/** Fired on `window` once the server has a note. */
export const VOICE_NOTE_SENT = "kairos:voice-note-sent";
export interface SentNote { id: number; duplicate: boolean }

export interface VoiceNote {
  id: number;
  /** `sub` of the user who made it. It is shown to, and sent for, that user only. */
  user: string;
  /** The work order or asset tag; blank until the person names one. */
  target: string;
  audio: Blob;
  /** When it was recorded, or added for an uploaded file. */
  savedAt: string;
  /** The person pressed Submit, so it is sent as soon as there is a connection. */
  submitted: boolean;
  /** Why the server refused it. It is not sent again until the person does so. */
  problem?: string;
  /** Why the last try did not go through, when it was not the signal. It is tried again by itself. */
  reason?: string;
}

/** `gone`: another send, or a deletion, got to the note first. */
export type SendResult =
  | { status: "sent" | "duplicate" | "gone" }
  | { status: "waiting"; reason?: string } // no `reason`: there was no connection
  | { status: "refused"; problem: string };

const SIGN_IN_AGAIN = "Your session has ended. Sign in again to send it.";

/** One transaction. Resolves once it is on disk, and rejects when it is not. */
async function run<T>(mode: IDBTransactionMode, work: (store: IDBObjectStore) => IDBRequest<T>): Promise<T> {
  const db = await open(DB, STORE);
  try {
    return await new Promise<T>((res, rej) => {
      // Strict: on disk before it counts as saved, or a phone that dies a second later loses it.
      const tx = db.transaction(STORE, mode, { durability: "strict" });
      const r = work(tx.objectStore(STORE));
      tx.oncomplete = () => res(r.result);
      tx.onerror = tx.onabort = () => rej(tx.error);
    });
  } finally {
    db.close();
    if (mode === "readwrite") window.dispatchEvent(new Event(VOICE_NOTES_CHANGED));
  }
}

const me = () => tokenUserId(getToken());

/** Rejects when the recording could not be stored, so the caller never says it was. */
export async function saveNote(audio: Blob, target: string, user = me()): Promise<number> {
  if (!user) throw new Error("Not signed in"); // a note with no owner would never be shown or sent
  const note: Omit<VoiceNote, "id"> = { user, target, audio, savedAt: new Date().toISOString(), submitted: false };
  const id = await run("readwrite", (s) => s.add(note) as IDBRequest<number>);
  // Asks the browser not to clear it when the device runs low on space. It may say no.
  void navigator.storage?.persist?.().catch(() => {});
  return id;
}

/** The signed-in user's notes on this device, oldest first. */
export async function savedNotes(): Promise<VoiceNote[]> {
  const user = me();
  if (typeof indexedDB === "undefined" || !user) return [];
  return (await run<VoiceNote[]>("readonly", (s) => s.getAll())).filter((n) => n.user === user);
}

export const removeNote = (id: number) => run("readwrite", (s) => s.delete(id));

/** Sign-out: drop this user's notes and nobody else's. */
export async function removeNotes(user: string): Promise<void> {
  if (typeof indexedDB === "undefined" || !user) return;
  await run<VoiceNote[]>("readwrite", (s) => {
    const r = s.getAll() as IDBRequest<VoiceNote[]>;
    r.onsuccess = () => { for (const n of r.result) if (n.user === user) s.delete(n.id); };
    return r;
  });
}

/** Read and written in one transaction, so a note deleted meanwhile does not come back. `edit` returns the note
 *  to keep, or null to delete it. Resolves to the note as it was, undefined when there is none. */
const change = (id: number, edit: (note: VoiceNote) => VoiceNote | null) =>
  run<VoiceNote | undefined>("readwrite", (s) => {
    const r = s.get(id) as IDBRequest<VoiceNote | undefined>;
    r.onsuccess = () => {
      if (!r.result) return;
      const next = edit(r.result);
      if (next) s.put(next);
      else s.delete(id);
    };
    return r;
  });

/** More of a recording that is still being made. False when the note is gone. */
export const growNote = async (id: number, audio: Blob, target: string) => !!(await change(id, (n) => ({ ...n, audio, target })));

/** The person's own Submit: the note goes now, or later by itself if there is no connection. */
export async function submitNote(id: number, target: string): Promise<SendResult> {
  await change(id, (n) => ({ ...n, target, submitted: true, problem: undefined, reason: undefined }));
  return send(id);
}

/** Send everything submitted and not refused. Called when a page loads, the network returns or the tab is opened. */
export async function sendNotes(): Promise<void> {
  for (const n of await savedNotes()) if (n.submitted && !n.problem) await send(n.id).catch(() => {}); // one bad note must not hold the rest
}

// One upload per note at a time, over every open tab: Submit, a returning network and a second tab can all
// ask for the same one. A browser without locks sends it twice, and the server files it once.
async function send(id: number): Promise<SendResult> {
  return navigator.locks ? navigator.locks.request(`kairos-voice-note-${id}`, () => sendOnce(id)) : sendOnce(id);
}

async function sendOnce(id: number): Promise<SendResult> {
  if (!me()) return { status: "waiting", reason: SIGN_IN_AGAIN };
  const note = (await savedNotes()).find((n) => n.id === id);
  if (!note) return { status: "gone" };
  if (me() !== note.user) return { status: "waiting" }; // someone else signed in just now: never under their name
  try {
    // Sent twice, it is still filed once: the server knows a recording by its fingerprint and tag.
    const res = await submitVoiceNote(note.target, note.audio, note.audio instanceof File ? undefined : note.savedAt);
    // Given another tag while it was on its way, it stays and goes out again under that one.
    // The server has it, so a device that cannot delete it now is not a failed send: the next try clears it.
    const was = await change(id, (n) => (n.target === note.target ? null : n)).catch(() => undefined);
    const duplicate = res.status === "duplicate";
    if (!was || was.target === note.target) {
      window.dispatchEvent(new CustomEvent<SentNote>(VOICE_NOTE_SENT, { detail: { id, duplicate } }));
    }
    return { status: duplicate ? "duplicate" : "sent" };
  } catch (e) {
    const status = errorStatus(e);
    // No answer, a server error, an ended session or a rate limit: keep it for the next try.
    const problem = plainError(e as Error);
    if (status === null || status >= 500 || [401, 408, 425, 429].includes(status)) {
      const reason = status === 401 ? SIGN_IN_AGAIN : e instanceof TypeError ? undefined : problem;
      if (note.reason !== reason) await change(id, (n) => (n.target === note.target ? { ...n, reason } : n)).catch(() => {});
      return { status: "waiting", reason };
    }
    await change(id, (n) => (n.target === note.target ? { ...n, problem } : n)); // not about a tag corrected meanwhile
    return { status: "refused", problem };
  }
}
