import { readFileSync } from "node:fs";
import { join } from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({ getAlertKey: vi.fn(), saveAlertDevice: vi.fn(), getToken: vi.fn(() => "a"), tokenUserId: (t: string) => t }));
vi.mock("./api", () => api);

import { alertsState, renewAlerts, turnAlertsOff, turnAlertsOn } from "./alerts";

const KEY = "AQID"; // bytes 1, 2, 3
const bytes = (...b: number[]) => new Uint8Array(b).buffer;

/** A browser's push manager: one subscription at most, made with the key it was given. */
function browser(permission: NotificationPermission, answer: NotificationPermission = permission) {
  const state = { subscription: null as null | Record<string, unknown>, made: 0 };
  const make = (key: ArrayBuffer) => ({
    endpoint: `https://web.push.apple.com/${++state.made}`,
    options: { applicationServerKey: key },
    getKey: () => bytes(9, 9),
    unsubscribe: async () => { state.subscription = null; return true; },
  });
  const pushManager = {
    getSubscription: async () => state.subscription,
    subscribe: async () => (state.subscription = make(bytes(1, 2, 3))),
  };
  vi.stubGlobal("PushManager", class {});
  vi.stubGlobal("Notification", { permission, requestPermission: async () => answer });
  Object.defineProperty(navigator, "serviceWorker", { configurable: true, value: { getRegistration: async () => ({ pushManager }) } });
  return Object.assign(state, { oldKey: () => { state.subscription = make(bytes(7)); } });
}

describe("alerts on this device", () => {
  beforeEach(() => { api.getAlertKey.mockResolvedValue(KEY); api.saveAlertDevice.mockReset().mockResolvedValue({ new: true }); });
  afterEach(() => { vi.unstubAllGlobals(); Reflect.deleteProperty(navigator, "serviceWorker"); });

  it("says so when the browser has no push", async () => {
    expect(await alertsState()).toBe("unsupported");
    await expect(turnAlertsOff()).resolves.toBeUndefined();
  });

  it("subscribes after permission and tells the server", async () => {
    browser("default", "granted");
    expect(await turnAlertsOn()).toBe("on");
    expect(api.saveAlertDevice).toHaveBeenCalledWith({ endpoint: "https://web.push.apple.com/1", p256dh: "CQk", auth: "CQk" });
    expect(await alertsState()).toBe("on");
    await turnAlertsOff();
    expect(await alertsState()).toBe("off");
  });

  it("stays off when permission is refused", async () => {
    browser("default", "denied");
    await turnAlertsOn();
    expect(api.saveAlertDevice).not.toHaveBeenCalled();
  });

  it("does not stay on when the server did not take it", async () => {
    const b = browser("granted");
    api.saveAlertDevice.mockRejectedValue(new Error("HTTP 503"));
    await expect(turnAlertsOn()).rejects.toThrow("503");
    expect(b.subscription).toBeNull();
  });

  it("ends the last person's alerts when the next one on a shared tablet cannot have them", async () => {
    const b = browser("granted");
    await turnAlertsOn();
    api.saveAlertDevice.mockRejectedValue(new Error("HTTP 403"));
    await expect(renewAlerts()).rejects.toThrow("403");
    expect(b.subscription).not.toBeNull(); // the same person: one failed visit changes nothing
    api.getToken.mockReturnValue("b");
    await expect(renewAlerts()).rejects.toThrow("403");
    expect(b.subscription).toBeNull();
    api.getToken.mockReturnValue("a");
  });

  it("renews on a visit, and subscribes again when the server's key changed", async () => {
    const b = browser("granted");
    await renewAlerts();
    expect(api.saveAlertDevice).not.toHaveBeenCalled(); // never turned on here
    b.oldKey();
    await renewAlerts();
    expect(api.saveAlertDevice).toHaveBeenCalledWith(expect.objectContaining({ endpoint: "https://web.push.apple.com/2" }));
  });
});

describe("the service worker's side", () => {
  function worker(tabs: { navigate: (u: string) => Promise<{ focus: () => Promise<void> }> }[]) {
    const handlers: Record<string, (e: unknown) => void> = {};
    const showNotification = vi.fn(async () => {});
    const openWindow = vi.fn(async () => {});
    const self = {
      location: { origin: "https://app.test" }, registration: { showNotification },
      clients: { matchAll: async () => tabs, openWindow },
      addEventListener: (t: string, h: (e: unknown) => void) => { handlers[t] = h; },
    };
    new Function("self", "caches", "fetch", readFileSync(join(process.cwd(), "public", "sw.js"), "utf8"))(self, {}, vi.fn());
    const fire = async (type: string, e: object) => { let done: unknown; handlers[type]({ ...e, waitUntil: (p: unknown) => { done = p; } }); await done; };
    return { fire, showNotification, openWindow };
  }

  it("shows the alert, and something even when it cannot be read", async () => {
    const w = worker([]);
    await w.fire("push", { data: { json: () => ({ title: "Alarm, critical", body: "A brief is ready for P-1.", url: "/briefs/1", tag: "1" }) } });
    expect(w.showNotification).toHaveBeenCalledWith("Alarm, critical", expect.objectContaining({ tag: "1", data: { url: "/briefs/1" } }));
    await w.fire("push", { data: null });
    expect(w.showNotification).toHaveBeenLastCalledWith("Kairos", expect.anything());
  });

  it("opens the brief in the open tab, or in a new one, and never another site", async () => {
    const click = (url: string) => ({ notification: { close: vi.fn(), data: { url } } });
    const focus = vi.fn(async () => {});
    const navigate = vi.fn(async () => ({ focus }));
    await worker([{ navigate }]).fire("notificationclick", click("/briefs/1"));
    expect(navigate).toHaveBeenCalledWith("https://app.test/briefs/1");
    expect(focus).toHaveBeenCalled();
    const none = worker([]);
    await none.fire("notificationclick", click("/briefs/1"));
    expect(none.openWindow).toHaveBeenCalledWith("https://app.test/briefs/1");
    await none.fire("notificationclick", click("https://evil.test/"));
    expect(none.openWindow).toHaveBeenCalledTimes(1);
  });
});
