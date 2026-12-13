import { join } from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// A JWT whose payload is {sub}. Signature is irrelevant: the client only reads the claim.
const jwt = (sub: string) => `h.${btoa(JSON.stringify({ sub, exp: 9999999999 }))}.s`;

// L3: a route param is data, never path.
describe("API path encoding", () => {
  beforeEach(() => {
    vi.resetModules();
    localStorage.clear();
  });
  afterEach(() => vi.unstubAllGlobals());

  it("encodes route params so a crafted id cannot reach another API path", async () => {
    const fetchMock = vi.fn().mockImplementation(async () => new Response("{}", { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    const { getEvent, getBrief, getDocument } = await import("./api");
    const evil = "x/../../admin?y=1#";
    await getEvent(evil);
    await getBrief(evil);
    await getDocument(evil);
    for (const [url] of fetchMock.mock.calls) {
      expect(url).toContain(encodeURIComponent(evil));
      expect(url).not.toContain("/../");
    }
  });

  it("api.ts has no unencoded path interpolation left", async () => {
    const { readFileSync } = await import("node:fs");
    const src = readFileSync(join(process.cwd(), "src", "lib", "api.ts"), "utf8");
    const bare = src
      .split("\n")
      .filter((l) => /`\/[a-z-]+[/?][^`]*\$\{/.test(l) && !/encodeURIComponent/.test(l))
      // Plain values the client builds itself: query strings and a number.
      .filter((l) => !/\$\{(qs|qs\.toString\(\)|days)\}/.test(l));
    expect(bare).toEqual([]);
  });
});

// L1 client + M10: sign-out leaves nothing behind.
describe("clearSession", () => {
  beforeEach(() => {
    vi.resetModules();
    localStorage.clear();
    sessionStorage.clear();
  });
  afterEach(() => vi.unstubAllGlobals());

  it("revokes server-side, wipes caches, queue and Copilot history, and tells the service worker", async () => {
    localStorage.setItem("kairos-token", "tok");
    localStorage.setItem("kairos-refresh", "ref");
    sessionStorage.setItem("kairos:copilot:turns", "[1]");
    const fetchMock = vi.fn().mockResolvedValue(new Response('{"status":"ok"}', { status: 200 }));
    const deleted: string[] = [];
    const post = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    vi.stubGlobal("caches", { keys: async () => ["a", "b"], delete: async (k: string) => { deleted.push(k); return true; } });
    Object.defineProperty(navigator, "serviceWorker", { value: { controller: { postMessage: post } }, configurable: true });

    const { clearSession } = await import("./api");
    const done = clearSession();
    expect(localStorage.getItem("kairos-token")).toBeNull(); // at once, before any wipe finishes
    await done;
    expect(deleted).toEqual(["a", "b"]);

    expect(localStorage.getItem("kairos-token")).toBeNull();
    expect(sessionStorage.getItem("kairos:copilot:turns")).toBeNull();
    expect(post).toHaveBeenCalledWith({ type: "LOGOUT" });
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toMatch(/\/auth\/logout$/);
    expect(init).toMatchObject({ method: "POST", headers: { Authorization: "Bearer tok" }, body: '{"refresh_token":"ref"}' });
  });

  it("a forced expiry drops the tokens but keeps the offline queue and caches", async () => {
    localStorage.setItem("kairos-token", "tok");
    localStorage.setItem("kairos-refresh", "ref");
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("{}", { status: 200 })));
    const keys = vi.fn().mockResolvedValue(["a"]);
    const openDb = vi.fn();
    const post = vi.fn();
    vi.stubGlobal("caches", { keys, delete: vi.fn() });
    vi.stubGlobal("indexedDB", { open: openDb });
    Object.defineProperty(navigator, "serviceWorker", { value: { controller: { postMessage: post } }, configurable: true });

    const { expireSession } = await import("./api");
    expireSession();

    expect(localStorage.getItem("kairos-token")).toBeNull();
    expect(localStorage.getItem("kairos-refresh")).toBeNull();
    expect(openDb).not.toHaveBeenCalled();
    expect(keys).not.toHaveBeenCalled();
    expect(post).not.toHaveBeenCalled();
  });

  it("a 401 that cannot be refreshed expires the session without wiping the queue", async () => {
    localStorage.setItem("kairos-token", "tok");
    localStorage.setItem("kairos-refresh", "ref");
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("{}", { status: 401 })));
    const openDb = vi.fn();
    vi.stubGlobal("indexedDB", { open: openDb });
    const { fetchWithSession } = await import("./api");
    const res = await fetchWithSession("/briefs/1/ack", { method: "POST" });
    expect(res.status).toBe(401);
    expect(localStorage.getItem("kairos-token")).toBeNull();
    expect(openDb).not.toHaveBeenCalled();
  });

  it("never blocks sign-out when the backend or the browser APIs fail", async () => {
    localStorage.setItem("kairos-token", jwt("user-a"));
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("down")));
    vi.stubGlobal("caches", { keys: () => { throw new Error("blocked"); } });
    vi.stubGlobal("indexedDB", { open: () => { throw new Error("blocked"); } });
    const { clearSession } = await import("./api");
    await expect(clearSession()).resolves.toBeUndefined();
    expect(localStorage.getItem("kairos-token")).toBeNull();
  });
});

// M10: queued writes belong to the user who made them.
describe("offline write queue", () => {
  type Row = { id: number; url: string; method: string; body: string; user?: string; label?: string };
  let rows: Row[];

  // Smallest IndexedDB that idb.ts uses: one store with add/getAll/count/delete.
  const fakeIndexedDB = () => ({
    open: () => {
      const req: Record<string, unknown> = {};
      const db = {
        close() {},
        createObjectStore() {},
        transaction: () => {
          const tx: Record<string, unknown> = {};
          const op = <T,>(fn: () => T) => {
            const r: { result?: T; onsuccess?: () => void } = {};
            queueMicrotask(() => { r.result = fn(); r.onsuccess?.(); (tx.oncomplete as (() => void) | undefined)?.(); });
            return r;
          };
          tx.objectStore = () => ({
            add: (v: Omit<Row, "id">) => op(() => rows.push({ ...v, id: rows.length + 1 })),
            getAll: () => op(() => [...rows]),
            count: () => op(() => rows.length),
            delete: (id: number) => op(() => { rows = rows.filter((r) => r.id !== id); }),
          });
          return tx;
        },
      };
      queueMicrotask(() => { req.result = db; (req.onupgradeneeded as (() => void) | undefined)?.(); (req.onsuccess as () => void)(); });
      return req;
    },
  });

  beforeEach(() => {
    vi.resetModules();
    rows = [];
    localStorage.clear();
    vi.stubGlobal("indexedDB", fakeIndexedDB());
  });
  afterEach(() => vi.unstubAllGlobals());

  it("records the user id on each queued write", async () => {
    localStorage.setItem("kairos-token", jwt("user-a"));
    const { enqueueWrite } = await import("./idb");
    await enqueueWrite("/elicitation/WO-1/responses", "POST", { a: 1 }, "work order WO-1");
    expect(rows[0]).toMatchObject({ user: "user-a", label: "work order WO-1" });

    // With nobody signed in the entry would have no owner and never be sent: refuse to store it.
    localStorage.clear();
    await expect(enqueueWrite("/x", "POST", {}, "x")).rejects.toThrow();
    expect(rows).toHaveLength(1);
  });

  it("keeps another user's writes for them instead of replaying them as the current user", async () => {
    rows = [
      { id: 1, url: "http://x/a", method: "POST", body: "{}", user: "user-a" },
      { id: 2, url: "http://x/b", method: "POST", body: "{}", user: "user-b" },
      { id: 3, url: "http://x/legacy", method: "POST", body: "{}" },
    ];
    localStorage.setItem("kairos-token", jwt("user-b"));
    const fetchMock = vi.fn().mockResolvedValue(new Response("{}", { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    const { flushQueue } = await import("./idb");
    const out = await flushQueue();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls[0][0]).toBe("http://x/b");
    expect(out).toEqual({ replayed: 1, failed: 0, rejected: 0 });
    // user-a's write waits for user-a; only the ownerless legacy entry is dropped.
    expect(rows.map((r) => r.id)).toEqual([1]);
  });

  it("keeps the queue untouched when nobody is signed in", async () => {
    rows = [{ id: 1, url: "http://x/a", method: "POST", body: "{}", user: "user-a" }];
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    const { flushQueue } = await import("./idb");
    await flushQueue();
    expect(fetchMock).not.toHaveBeenCalled();
    expect(rows).toHaveLength(1);
  });

  it("counts a write the server rejects on replay, and never replays it twice at once", async () => {
    rows = [{ id: 1, url: "http://x/a", method: "POST", body: "{}", user: "user-b" }];
    localStorage.setItem("kairos-token", jwt("user-b"));
    const fetchMock = vi.fn().mockResolvedValue(new Response("{}", { status: 422 }));
    vi.stubGlobal("fetch", fetchMock);
    const { flushQueue } = await import("./idb");

    const [a, b] = await Promise.all([flushQueue(), flushQueue()]);

    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(a).toEqual({ replayed: 0, failed: 0, rejected: 1 });
    expect(b).toBe(a);
    expect(rows).toEqual([]);
  });

  it("keeps a rejection for the shell to report, by name", async () => {
    rows = [{ id: 1, url: "http://x/a", method: "POST", body: "{}", user: "user-b", label: "work order WO-1" }];
    localStorage.setItem("kairos-token", jwt("user-b"));
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("{}", { status: 422 })));
    const { flushQueue, takeRejectedWrites } = await import("./idb");

    await flushQueue();

    expect(takeRejectedWrites()).toEqual(["work order WO-1"]);
    expect(takeRejectedWrites()).toEqual([]); // reported once
  });

  it("reports a conflict as not saved, and keeps a rate-limited write for later", async () => {
    rows = [
      { id: 1, url: "http://x/a", method: "POST", body: "{}", user: "user-b" },
      { id: 2, url: "http://x/b", method: "POST", body: "{}", user: "user-b" },
    ];
    localStorage.setItem("kairos-token", jwt("user-b"));
    vi.stubGlobal("fetch", vi.fn(async (url: string) => new Response("{}", { status: url.endsWith("/a") ? 409 : 429 })));
    const { flushQueue } = await import("./idb");
    expect(await flushQueue()).toEqual({ replayed: 0, failed: 1, rejected: 1 });
    expect(rows.map((r) => r.id)).toEqual([2]);
  });

  it("stops replaying when someone else signs in half way", async () => {
    rows = [1, 2].map((id) => ({ id, url: `http://x/${id}`, method: "POST", body: "{}", user: "user-a" }));
    localStorage.setItem("kairos-token", jwt("user-a"));
    const fetchMock = vi.fn(async () => {
      localStorage.setItem("kairos-token", jwt("user-b"));
      return new Response("{}", { status: 200 });
    });
    vi.stubGlobal("fetch", fetchMock);
    const { flushQueue } = await import("./idb");
    await flushQueue();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(rows.map((r) => r.id)).toEqual([2]);
  });

  it("sign-out deletes only the leaving user's unsent writes", async () => {
    rows = [
      { id: 1, url: "http://x/a", method: "POST", body: "{}", user: "user-a" },
      { id: 2, url: "http://x/b", method: "POST", body: "{}", user: "user-b" },
    ];
    localStorage.setItem("kairos-token", jwt("user-b"));
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("{}", { status: 200 })));
    const { pendingWrites } = await import("./idb");
    expect(await pendingWrites()).toBe(1);
    const { clearSession } = await import("./api");
    await clearSession();
    expect(rows.map((r) => r.user)).toEqual(["user-a"]);
  });
});

// Red team 2026-12-12: the answer to a refresh was stored whoever was signed in by the time it came.
describe("a refresh that outlives its session", () => {
  let answer: (r: Response) => void;
  let calls: string[];
  beforeEach(() => {
    vi.resetModules();
    localStorage.clear();
    calls = [];
    localStorage.setItem("kairos-token", jwt("user-a"));
    localStorage.setItem("kairos-refresh", "ref-a");
    vi.stubGlobal("fetch", vi.fn((url: string) => {
      calls.push(url.replace(/.*\/auth/, ""));
      return url.endsWith("/auth/refresh") ? new Promise<Response>((r) => { answer = r; }) : Promise.resolve(new Response("{}", { status: 200 }));
    }));
  });
  afterEach(() => vi.unstubAllGlobals());
  const fresh = () => new Response(JSON.stringify({ access_token: jwt("user-a"), refresh_token: "ref-a2" }), { status: 200 });

  it("does not sign the user back in after a sign-out, and revokes what it got", async () => {
    const { refreshAccessToken, expireSession } = await import("./api");
    const refresh = refreshAccessToken();
    expireSession();
    answer(fresh());
    await expect(refresh).rejects.toMatchObject({ status: 401 });
    expect(localStorage.getItem("kairos-token")).toBeNull();
    expect(calls).toEqual(["/refresh", "/logout", "/logout"]);
  });

  it("never replaces the next user's session", async () => {
    const { refreshAccessToken } = await import("./api");
    const refresh = refreshAccessToken();
    localStorage.setItem("kairos-token", jwt("user-b"));
    localStorage.setItem("kairos-refresh", "ref-b");
    answer(fresh());
    await expect(refresh).rejects.toMatchObject({ status: 401 });
    expect(localStorage.getItem("kairos-refresh")).toBe("ref-b");
  });

  it("does not retry a request as whoever signed in while it was out", async () => {
    let refuse!: (r: Response) => void;
    const sent = vi.fn(() => new Promise<Response>((r) => { refuse = r; }));
    vi.stubGlobal("fetch", sent);
    const { postJson } = await import("./api");
    const write = postJson("/annotations", { text: "from A" });
    localStorage.setItem("kairos-token", jwt("user-b"));
    localStorage.setItem("kairos-refresh", "ref-b");
    refuse(new Response("{}", { status: 401 }));
    await expect(write).rejects.toMatchObject({ status: 401 });
    expect(sent).toHaveBeenCalledTimes(1);
    expect(localStorage.getItem("kairos-refresh")).toBe("ref-b");
  });

  it("uses the session another tab refreshed first, even when its own token was refused", async () => {
    const { refreshAccessToken } = await import("./api");
    const refresh = refreshAccessToken();
    localStorage.setItem("kairos-refresh", "ref-a-from-tab-2");
    answer(new Response("{}", { status: 401 }));
    await expect(refresh).resolves.toBe(true);
    expect(localStorage.getItem("kairos-refresh")).toBe("ref-a-from-tab-2");
  });
});
