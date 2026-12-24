import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const answer = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });

describe("saveForOffline", () => {
  let fetchMock: ReturnType<typeof vi.fn>;
  const set = (name: string, value: unknown) => Object.defineProperty(navigator, name, { value, configurable: true });
  // The throttle lives in the module, so each test starts with a new one.
  const save = async () => (await import("./offline-copies")).saveForOffline;
  const read = () => fetchMock.mock.calls.map(([url]) => String(url).replace(/^https?:\/\/[^/]+/, ""));

  beforeEach(() => {
    vi.resetModules();
    localStorage.setItem("kairos-token", `h.${btoa(JSON.stringify({ sub: "tech", exp: 9999999999 }))}.s`);
    fetchMock = vi.fn(async (url: string) => answer(String(url).includes("/briefs/") ? {
      briefs: [{ brief_id: "B-1", asset_id: "P-101" }, { brief_id: "B-2", asset_id: "P-101" }, { brief_id: "B-3", asset_id: "V-9", acknowledged_at: "x" }, { brief_id: "B-4", asset_id: null }],
    } : {}));
    vi.stubGlobal("fetch", fetchMock);
    set("serviceWorker", { controller: {} });
    set("connection", undefined);
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    localStorage.clear();
    for (const name of ["serviceWorker", "connection", "onLine"]) Reflect.deleteProperty(navigator, name);
  });

  it("reads the inbox and each asset still to be worked on once, and not again right away", async () => {
    const run = await save();
    await run();
    expect(read()).toEqual([
      "/briefs/?unacknowledged_only=false&limit=50&offline_copy=true",
      "/assets/P-101", "/assets/P-101/aliases", "/assets/P-101/knowledge",
    ]);
    // "reload" is how public/sw.js knows never to answer it from the device.
    for (const [, init] of fetchMock.mock.calls) expect(init).toMatchObject({ method: "GET", cache: "reload" });
    await run();
    expect(fetchMock).toHaveBeenCalledTimes(4);
  });

  it.each([
    ["data saver is on", () => set("connection", { saveData: true })],
    ["the phone is on mobile data", () => set("connection", { type: "cellular" })],
    ["there is no signal", () => set("onLine", false)],
    ["nothing would keep it", () => set("serviceWorker", { controller: null })],
    ["nobody is signed in", () => localStorage.clear()],
  ])("reads nothing when %s", async (_name, given) => {
    given();
    await (await save())();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("tries again on the next occasion when the inbox could not be read", async () => {
    fetchMock.mockRejectedValueOnce(new TypeError("offline"));
    const run = await save();
    await run();
    await run();
    expect(fetchMock.mock.calls.length).toBeGreaterThan(1);
  });
});
