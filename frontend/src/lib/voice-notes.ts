// Voice notes and deviation flags kept on this device until the server has them. IndexedDB, because it holds the
// audio and the photos themselves.
// Unlike idb.ts, a note the server refuses is kept: a wrong tag can be corrected, a lost recording cannot.
import { errorStatus, getToken, postDeviationFlag, postDeviationPhoto, submitVoiceNote, tokenUserId, type RaisedFlag } from "./api";
import { open } from "./idb";
import { plainError } from "./utils";

const DB = "kairos-voice-notes";
const STORE = "notes";
/** Fired on `window` after every change to the saved notes. */
export const VOICE_NOTES_CHANGED = "kairos:voice-notes-changed";
/** Fired on `window` once the server has a note. */
export const VOICE_NOTE_SENT = "kairos:voice-note-sent";
export interface SentNote { id: number; duplicate: boolean; raised?: RaisedFlag }

interface Held {
  id: number;
  /** `sub` of the user who made it. It is shown to, and sent for, that user only. */
  user: string;
  /** The work order or asset tag; blank until the person names one. */
  target: string;
  /** When it was recorded or raised, or added for an uploaded file. */
  savedAt: string;
  /** The person pressed Submit, so it is sent as soon as there is a connection. */
  submitted: boolean;
  /** Why the server refused it. It is not sent again until the person does so. */
  problem?: string;
  /** Why the last try did not go through, when it was not the signal. It is tried again by itself. */
  reason?: string;
}

export interface VoiceNote extends Held {
  kind?: undefined;
  audio: Blob;
  /** What the browser made of it on this device: a draft nobody checked. */
  draft?: string;
}

export interface FlagFields {
  /** Made on this device, so the server files the flag once however often it is sent. */
  flagId: string;
  target: string;
  description: string;
  topology?: string;
  photo?: Blob;
}

export interface HeldFlag extends Held, FlagFields {
  kind: "flag";
  /** The server has the flag, under this id, and only its photo is still to go. */
  itemId?: string;
}

export type HeldItem = VoiceNote | HeldFlag;

/** `gone`: another send, or a deletion, got to the note first. `raised`: the server has the flag, also when its
 *  photo is still waiting or was refused. */
export type SendResult = { raised?: RaisedFlag } & (
  | { status: "sent" | "duplicate" | "gone" }
  | { status: "waiting"; reason?: string } // no `reason`: there was no connection
  | { status: "refused"; problem: string }
);

export const SIGN_IN_AGAIN = "Your session has ended. Sign in again to send it.";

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
export const saveNote = (audio: Blob, target: string, user = me(), draft?: string) => add({ target, audio, draft }, user);

/** A flag on this device before it is sent, or the same one corrected when it has an `id`. Rejects when it could
 *  not be stored. */
export async function saveFlag(fields: FlagFields, id: number | null = null, user = me()): Promise<number> {
  if (id !== null && (await change(id, (n) => ({ ...n, ...fields }) as HeldFlag))) return id;
  return add({ kind: "flag", ...fields }, user);
}

async function add(item: Pick<VoiceNote, "target" | "audio" | "draft"> | (FlagFields & { kind: "flag" }), user: string) {
  if (!user) throw new Error("Not signed in"); // a note with no owner would never be shown or sent
  const id = await run("readwrite", (s) => s.add({ ...item, user, savedAt: new Date().toISOString(), submitted: false }) as IDBRequest<number>);
  // Asks the browser not to clear it when the device runs low on space. It may say no.
  void navigator.storage?.persist?.().catch(() => {});
  return id;
}

/** The signed-in user's notes and flags on this device, oldest first. */
export async function savedNotes(): Promise<HeldItem[]> {
  const user = me();
  if (typeof indexedDB === "undefined" || !user) return [];
  return (await run<HeldItem[]>("readonly", (s) => s.getAll())).filter((n) => n.user === user);
}

export const removeNote = (id: number) => run("readwrite", (s) => s.delete(id));

/** Sign-out: drop this user's notes and flags and nobody else's. */
export async function removeNotes(user: string): Promise<void> {
  if (typeof indexedDB === "undefined" || !user) return;
  await run<HeldItem[]>("readwrite", (s) => {
    const r = s.getAll() as IDBRequest<HeldItem[]>;
    r.onsuccess = () => { for (const n of r.result) if (n.user === user) s.delete(n.id); };
    return r;
  });
}

/** Read and written in one transaction, so a note deleted meanwhile does not come back. `edit` returns the note
 *  to keep, or null to delete it. Resolves to the note as it was, undefined when there is none. */
const change = (id: number, edit: (note: HeldItem) => HeldItem | null) =>
  run<HeldItem | undefined>("readwrite", (s) => {
    const r = s.get(id) as IDBRequest<HeldItem | undefined>;
    r.onsuccess = () => {
      if (!r.result) return;
      const next = edit(r.result);
      if (next) s.put(next);
      else s.delete(id);
    };
    return r;
  });

/** More of a recording that is still being made. False when the note is gone. */
export const growNote = async (id: number, audio: Blob, target: string, draft?: string) =>
  !!(await change(id, (n) => ({ ...n, audio, target, draft }) as VoiceNote));

/** The person's own Submit: the note goes now, or later by itself if there is no connection. */
export async function submitNote(id: number, target: string): Promise<SendResult> {
  await change(id, (n) => ({ ...n, target, submitted: true, problem: undefined, reason: undefined }));
  return send(id);
}

/** Tells a screen what becomes of an item it left in the list. `onSent` once the server has all of it, `onChange`
 *  with the item after each try, or null when it was deleted. Returns the function that stops it. */
export function followItem(id: number, onSent: (sent: SentNote) => void, onChange: (item: HeldItem | null) => void): () => void {
  const user = me();
  let done = false;
  const sent = (e: Event) => {
    const { detail } = e as CustomEvent<SentNote>;
    if (done || detail.id !== id) return;
    done = true;
    onSent(detail);
  };
  const changed = async () => {
    const items = await savedNotes().catch(() => null);
    if (done || !items || !user || me() !== user) return; // an ended session reads as an empty list, which is not a deletion
    const item = items.find((n) => n.id === id) ?? null;
    done = !item;
    onChange(item);
  };
  window.addEventListener(VOICE_NOTE_SENT, sent);
  window.addEventListener(VOICE_NOTES_CHANGED, changed);
  return () => {
    done = true;
    window.removeEventListener(VOICE_NOTE_SENT, sent);
    window.removeEventListener(VOICE_NOTES_CHANGED, changed);
  };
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
  let raised: RaisedFlag | undefined;
  try {
    // Sent twice, it is still filed once: the server knows a recording by its fingerprint and tag, a flag by its id.
    const res = note.kind === "flag"
      ? await sendFlag(note, (r) => { raised = r; })
      : await submitVoiceNote(note.target, note.audio, note.audio instanceof File ? undefined : note.savedAt, note.draft);
    // Given another tag while it was on its way, it stays and goes out again under that one.
    // The server has it, so a device that cannot delete it now is not a failed send: the next try clears it.
    const was = await change(id, (n) => (n.target === note.target ? null : n)).catch(() => undefined);
    const duplicate = res.status === "duplicate";
    if (!was || was.target === note.target) {
      window.dispatchEvent(new CustomEvent<SentNote>(VOICE_NOTE_SENT, { detail: { id, duplicate, raised } }));
    }
    return { status: duplicate ? "duplicate" : "sent", raised };
  } catch (e) {
    const status = errorStatus(e);
    // No answer, a server error, an ended session or a rate limit: keep it for the next try.
    const problem = plainError(e as Error);
    if (status === null || status >= 500 || [401, 408, 425, 429].includes(status)) {
      const reason = status === 401 ? SIGN_IN_AGAIN : e instanceof TypeError ? undefined : problem;
      if (note.reason !== reason) await change(id, (n) => (n.target === note.target ? { ...n, reason } : n)).catch(() => {});
      return { status: "waiting", reason, raised };
    }
    await change(id, (n) => (n.target === note.target ? { ...n, problem } : n)); // not about a tag corrected meanwhile
    return { status: "refused", problem, raised };
  }
}

/** The flag first and alone, so a photo that is slow to send never delays holding the briefs. */
async function sendFlag(flag: HeldFlag, onRaised: (raised: RaisedFlag) => void): Promise<{ status: string }> {
  let itemId = flag.itemId;
  let status = "accepted";
  if (!itemId) {
    const raised = await postDeviationFlag({
      asset_id: flag.target, description: flag.description, affected_topology_path: flag.topology,
      flag_id: flag.flagId, flagged_at: flag.savedAt,
    });
    onRaised(raised);
    ({ item_id: itemId, status } = raised);
    if (flag.photo) await change(flag.id, (n) => (n.target === flag.target ? { ...n, itemId } as HeldFlag : n)).catch(() => {}); // asked again, the server knows the flag
  }
  if (flag.photo) await postDeviationPhoto(itemId, flag.photo);
  return { status };
}
