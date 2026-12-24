// The briefs in the signed-in user's inbox, and the assets they are about, read quietly while there is a good
// connection so that they open where there is none. public/sw.js keeps every answer, by user, and `clearSession`
// wipes them; app/(app)/briefs/saved and assets/saved show them.
import { OFFLINE_BRIEFS, fetchWithSession, getToken } from "./api";
import type { BriefsResponse } from "./types";

const EVERY_MS = 10 * 60_000;
const MAX_ASSETS = 8; // three small reads each

let last = 0;

/** Nothing on a connection that is paid by the megabyte, as far as the browser tells: Chrome on Android does,
 *  Safari and Firefox do not. */
function spare(): boolean {
  const link = (navigator as Navigator & { connection?: { saveData?: boolean; type?: string } }).connection;
  return navigator.onLine && !link?.saveData && link?.type !== "cellular";
}

/** Called on every load, on return to the tab and when the network comes back. Never rejects. */
export async function saveForOffline(): Promise<void> {
  if (!navigator.serviceWorker?.controller || !getToken() || !spare() || Date.now() - last < EVERY_MS) return;
  last = Date.now();
  try {
    const { briefs = [] } = (await (await save(OFFLINE_BRIEFS)).json()) as BriefsResponse;
    const open = briefs.filter((b) => !b.acknowledged_at && b.asset_id).map((b) => encodeURIComponent(b.asset_id!));
    // One after another: this must not slow down what the person is doing.
    for (const id of [...new Set(open)].slice(0, MAX_ASSETS)) {
      for (const part of ["", "/aliases", "/knowledge"]) await save(`/assets/${id}${part}`).catch(() => {});
    }
  } catch {
    last = 0; // the signal went: the next occasion tries again
  }
}

/** "reload" tells the service worker to store the answer and never to give back an older one. */
async function save(path: string): Promise<Response> {
  const res = await fetchWithSession(path, { method: "GET", cache: "reload" });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res;
}
