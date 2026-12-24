// Notifications on this device, through the browser's own push service. The server sends them
// (backend/api/services/push.py) and public/sw.js shows them, even when Kairos is closed.
import { getAlertKey, getToken, saveAlertDevice, tokenUserId } from "./api";

/** Who this browser's subscription was last saved for. */
const OWNER_KEY = "kairos-alerts-user";

/** `unsupported`: this browser has no push, or no service worker is running (development). */
export type AlertsState = "unsupported" | "blocked" | "off" | "on";

async function registration(): Promise<ServiceWorkerRegistration | null> {
  if (typeof window === "undefined" || !("serviceWorker" in navigator) || !("PushManager" in window) || !("Notification" in window)) return null;
  return (await navigator.serviceWorker.getRegistration()) ?? null;
}

export async function alertsState(): Promise<AlertsState> {
  const worker = await registration();
  if (!worker) return "unsupported";
  if (Notification.permission === "denied") return "blocked";
  return (await worker.pushManager.getSubscription()) ? "on" : "off";
}

const encode = (raw: ArrayBuffer | null) =>
  btoa(String.fromCharCode(...new Uint8Array(raw ?? new ArrayBuffer(0)))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");

/** Subscribe, or keep the subscription there is, and tell the server whose browser this is. */
async function connect(worker: ServiceWorkerRegistration): Promise<void> {
  const user = tokenUserId(getToken());
  let subscription = await worker.pushManager.getSubscription();
  // One the server cannot be told about goes: made just now, the switch would say On while the server knows
  // nothing; made by the person before on a shared tablet, their alerts would go on showing to this one.
  let drop = !subscription || localStorage.getItem(OWNER_KEY) !== user;
  try {
    const key = await getAlertKey();
    // Made with an older key: the push service would refuse everything we send to it.
    if (subscription && encode(subscription.options.applicationServerKey) !== key) {
      await subscription.unsubscribe();
      subscription = null;
      drop = true;
    }
    subscription ??= await worker.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: key });
    await saveAlertDevice({
      endpoint: subscription.endpoint,
      p256dh: encode(subscription.getKey("p256dh")),
      auth: encode(subscription.getKey("auth")),
    });
    localStorage.setItem(OWNER_KEY, user);
  } catch (e) {
    if (drop) await subscription?.unsubscribe();
    throw e;
  }
}

/** Asks the browser for permission, so call it from a click. Resolves to the state it ended in. */
export async function turnAlertsOn(): Promise<AlertsState> {
  const worker = await registration();
  if (!worker) return "unsupported";
  if ((await Notification.requestPermission()) !== "granted") return alertsState();
  await connect(worker);
  return "on";
}

/** The push service refuses the next alert, and the server then forgets this browser. */
export async function turnAlertsOff(): Promise<void> {
  const worker = await registration();
  await (await worker?.pushManager.getSubscription())?.unsubscribe();
}

/** On every visit, for a browser with alerts on: it stays on the server's list, under who is signed in now. */
export async function renewAlerts(): Promise<void> {
  if ((await alertsState()) !== "on") return;
  const worker = await registration();
  if (worker) await connect(worker);
}
