// IndexedDB write queue — stores failed POSTs for offline replay.
// Only called client-side; no-ops when indexedDB is unavailable (SSR).
import { getToken, refreshAccessToken, tokenUserId, API_BASE } from "./api";
import { forget } from "./recall";

const DB = "kairos-queue";
const STORE = "write-queue";

interface QueuedWrite {
  id?: number;
  url: string;
  method: string;
  body: string;
  /** `sub` of the user who queued it. A write is only replayed for that same user. */
  user?: string;
  /** What it is, in the user's words ("work order WO-1"), so a refusal can say what to enter again. */
  label?: string;
}

export function open(name = DB, store = STORE): Promise<IDBDatabase> {
  return new Promise((res, rej) => {
    const r = indexedDB.open(name, 1);
    r.onupgradeneeded = () =>
      r.result.createObjectStore(store, { keyPath: "id", autoIncrement: true });
    r.onsuccess = () => res(r.result);
    r.onerror = () => rej(r.error);
  });
}

/** Rejects when the write could not be stored, so the caller never says it was. */
export async function enqueueWrite(path: string, method: string, body: unknown, label: string): Promise<void> {
  const user = tokenUserId(getToken());
  // An entry with no owner is never replayed, so storing one would lose it silently.
  if (!user) throw new Error("Not signed in");
  const db = await open();
  try {
    await new Promise<void>((res, rej) => {
      const tx = db.transaction(STORE, "readwrite");
      tx.objectStore(STORE).add({
        url: `${API_BASE}${path}`,
        method,
        body: JSON.stringify(body),
        user,
        label,
      });
      tx.oncomplete = () => res();
      tx.onerror = tx.onabort = () => rej(tx.error);
    });
  } finally {
    db.close();
  }
}

const readAll = (db: IDBDatabase) =>
  new Promise<QueuedWrite[]>((res, rej) => {
    const r = db.transaction(STORE, "readonly").objectStore(STORE).getAll();
    r.onsuccess = () => res(r.result as QueuedWrite[]);
    r.onerror = () => rej(r.error);
  });

const remove = (db: IDBDatabase, id: number) =>
  new Promise<void>((res, rej) => {
    const tx = db.transaction(STORE, "readwrite");
    tx.objectStore(STORE).delete(id);
    tx.oncomplete = () => res();
    tx.onerror = tx.onabort = () => rej(tx.error);
  });

/** How many writes the signed-in user has waiting on this device. */
export async function pendingWrites(): Promise<number> {
  const user = tokenUserId(getToken());
  if (typeof indexedDB === "undefined" || !user) return 0;
  const db = await open();
  try {
    return (await readAll(db)).filter((i) => i.user === user).length;
  } finally {
    db.close();
  }
}

/** Sign-out: drop this user's unsent writes and nobody else's. */
export async function removeWrites(user: string): Promise<void> {
  if (typeof indexedDB === "undefined" || !user) return;
  const db = await open();
  try {
    for (const item of await readAll(db)) if (item.user === user) await remove(db, item.id!);
  } finally {
    db.close();
  }
}

// Bounded so one hung endpoint can't stall the whole sequential replay loop.
const REPLAY_TIMEOUT_MS = 8000;

export interface FlushResult {
  replayed: number;
  /** Still queued: network, 5xx, rate limit or an unrefreshed 401. Retried on the next flush. */
  failed: number;
  /** Refused by the server (4xx) and removed: never saved. The user must be told. */
  rejected: number;
}

let flushInFlight: Promise<FlushResult> | null = null;
// Refused writes not yet shown to the user: several callers share one flush, and one of them reports.
let unreported: string[] = [];

/** What the server refused on replay since the last call, by label; empty once read. */
export function takeRejectedWrites(): string[] {
  const labels = unreported;
  unreported = [];
  return labels;
}

/** Single-flight: page load, `online` and returning to the tab all call this, and two overlapping
 *  flushes read the same items and replayed each write twice. */
export function flushQueue(): Promise<FlushResult> {
  flushInFlight ??= flushOnce().finally(() => { flushInFlight = null; });
  return flushInFlight;
}

async function flushOnce(): Promise<FlushResult> {
  if (typeof indexedDB === "undefined") return { replayed: 0, failed: 0, rejected: 0 };
  const db = await open();
  try {
    const items = await readAll(db);

    const replay = (item: QueuedWrite) => {
      const token = getToken();
      return fetch(item.url, {
        method: item.method,
        headers: {
          "Content-Type": "application/json",
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
        },
        body: item.body,
        signal: AbortSignal.timeout(REPLAY_TIMEOUT_MS),
      });
    };

    let replayed = 0;
    let failed = 0;
    let rejected = 0;
    let refreshTried = false;
    // Nobody signed in: keep everything for whoever signs in next (their own entries only).
    if (!getToken()) return { replayed, failed: items.length, rejected };
    const me = tokenUserId(getToken());

    for (const item of items) {
      // Queued by another user: replaying it would file it under the current user, so it is not
      // sent, and it is kept for its owner to replay when they sign back in on this device.
      // Deleting it here lost a field worker's unsent acks the moment a colleague signed in.
      // Only an entry with no recorded user (an old build) is dropped: nobody can ever own it.
      if ((item.user ?? null) !== me) {
        if (!item.user) await remove(db, item.id!);
        continue;
      }
      // Someone else signed in while this ran: sending the rest would file it under their name.
      if (tokenUserId(getToken()) !== me) break;
      try {
        let r = await replay(item);
        // A token that expired while offline 401s every item — refresh once per flush.
        if (r.status === 401 && !refreshTried) {
          refreshTried = true;
          if (await refreshAccessToken() && tokenUserId(getToken()) === me) r = await replay(item);
        }
        if (r.ok) {
          forget(); // a page must not open on what it showed before this was sent
          await remove(db, item.id!);
          replayed++;
        } else if (r.status >= 400 && r.status < 500 && ![401, 408, 425, 429].includes(r.status)) {
          // A 409 belongs here: a repeat of a saved submission is answered 200 (submission_id), so a
          // conflict means someone else's answers were kept and these were not.
          // Client error: replaying the same payload can never succeed. Drop it so
          // one bad write can't poison the queue and inflate the badge forever.
          await remove(db, item.id!);
          rejected++;
          unreported.push(item.label ?? "an offline submission");
        } else {
          failed++; // network/5xx/rate limit/unrefreshed 401: keep for the next flush
        }
      } catch {
        failed++;
      }
    }
    return { replayed, failed, rejected };
  } finally {
    db.close();
  }
}
