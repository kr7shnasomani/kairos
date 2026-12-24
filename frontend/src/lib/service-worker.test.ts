import { readFileSync } from "node:fs";
import { join } from "node:path";
import { beforeEach, describe, expect, it, vi } from "vitest";

// M10: the service worker is a plain script, so run it against a fake worker scope.
const SRC = readFileSync(join(process.cwd(), "public", "sw.js"), "utf8");
const jwt = (sub: string) => `h.${btoa(JSON.stringify({ sub }))}.s`;

type Handler = (e: unknown) => void;

function load(openDelayMs = 0) {
  const handlers: Record<string, Handler> = {};
  const told: unknown[] = [];
  const stores = new Map<string, Map<string, Response>>();
  const store = (n: string) => stores.get(n) ?? stores.set(n, new Map()).get(n)!;
  const caches = {
    keys: async () => [...stores.keys()],
    delete: async (n: string) => stores.delete(n),
    match: async () => undefined,
    open: async (n: string) => {
      // A real Cache API open crosses a process boundary; the page reads the body first.
      if (openDelayMs) await new Promise((r) => setTimeout(r, openDelayMs));
      return {
      match: async (r: Request) => store(n).get(r.url)?.clone(),
      // As a browser does: a second put of the same address moves it to the end.
      put: async (r: Request, res: Response) => { store(n).delete(r.url); store(n).set(r.url, res); },
      keys: async () => [...store(n).keys()].map((url) => new Request(url)),
      delete: async (r: Request) => store(n).delete(r.url),
      };
    },
  };
  const self = {
    location: { origin: "https://app.test" },
    skipWaiting: () => {},
    clients: { claim: async () => {}, get: async () => ({ postMessage: (m: unknown) => told.push(m) }) },
    addEventListener: (t: string, h: Handler) => { handlers[t] = h; },
  };
  const fetchMock = vi.fn();
  new Function("self", "caches", "fetch", SRC)(self, caches, fetchMock);
  const get = (auth: string | null) => {
    const req = new Request("https://api.test/briefs/", { headers: auth ? { Authorization: auth } : {} });
    let out: Promise<Response> | undefined;
    handlers.fetch({ request: req, respondWith: (p: Promise<Response>) => { out = p; } });
    return out;
  };
  return { handlers, stores, fetchMock, get, told };
}

describe("service worker API cache", () => {
  let sw: ReturnType<typeof load>;
  beforeEach(() => { sw = load(); });

  it("goes to the network first even when a cached copy exists", async () => {
    sw.fetchMock.mockResolvedValue(new Response("fresh"));
    await (await sw.get(`Bearer ${jwt("a")}`))!.text();
    sw.fetchMock.mockResolvedValue(new Response("fresher"));
    expect(await (await sw.get(`Bearer ${jwt("a")}`))!.text()).toBe("fresher");
  });

  it("falls back to the cache only when the network fails, and only for the same user", async () => {
    sw.fetchMock.mockResolvedValue(new Response("a-data"));
    await (await sw.get(`Bearer ${jwt("a")}`))!.text();
    await Promise.resolve();
    sw.fetchMock.mockRejectedValue(new TypeError("offline"));
    expect(await (await sw.get(`Bearer ${jwt("a")}`))!.text()).toBe("a-data");
    // The page is told, so the shell can say the data is old.
    expect(sw.told).toEqual([{ type: "SAVED_COPY", at: expect.stringMatching(/^\d{4}-/) }]);
    const other = await sw.get(`Bearer ${jwt("b")}`);
    expect((await other!).type).toBe("error");
  });

  it("does not touch requests with no user to key on", () => {
    expect(sw.get(null)).toBeUndefined();
    expect(sw.get("Bearer not-a-jwt")).toBeUndefined();
  });

  it("deletes every cache on LOGOUT", async () => {
    sw.stores.set("kairos-data-v3", new Map());
    sw.stores.set("kairos-shell-v5", new Map());
    let done: Promise<unknown> | undefined;
    sw.handlers.message({ data: { type: "LOGOUT" }, waitUntil: (p: Promise<unknown>) => { done = p; } });
    await done;
    expect([...sw.stores.keys()]).toEqual([]);
  });
});

describe("service worker page shell", () => {
  it("caches the navigation response even after the page has read its body", async () => {
    const sw = load(5);
    sw.fetchMock.mockResolvedValue(new Response("<html>briefs</html>"));
    const req = new Request("https://app.test/briefs");
    Object.defineProperty(req, "mode", { value: "navigate" });
    let out: Promise<Response> | undefined;
    sw.handlers.fetch({ request: req, respondWith: (p: Promise<Response>) => { out = p; } });

    // The page consumes the body at once; cloning afterwards used to throw and skip the cache.
    expect(await (await out)!.text()).toBe("<html>briefs</html>");
    await new Promise((r) => setTimeout(r, 30));
    expect(await sw.stores.get("kairos-shell-v5")?.get("https://app.test/briefs")?.clone().text()).toBe("<html>briefs</html>");

    const offline = async (path: string) => {
      sw.fetchMock.mockRejectedValue(new TypeError("offline"));
      const r = new Request(`https://app.test${path}`);
      Object.defineProperty(r, "mode", { value: "navigate" });
      sw.handlers.fetch({ request: r, respondWith: (p: Promise<Response>) => { out = p; } });
      return (await out)!.text();
    };
    // The saved page says when it was saved; a page never saved gets its own notice, not the Briefs page.
    expect(await offline("/briefs")).toMatch(/^<html data-saved-at="\d{4}-[^"]+">briefs/);
    expect(await offline("/events")).toContain("You Are Offline");
  });

  it("opens the voice page offline though nobody opened it before, also from a work order", async () => {
    const sw = load();
    sw.fetchMock.mockImplementation(async (r: string | Request) =>
      new Response(r === "/field/voice" ? `<html><script src="/_next/static/a.js"></script>"\\"/_next/static/b.css\\""</html>` : "file"));
    let done: Promise<unknown> | undefined;
    sw.handlers.message({ data: { type: "SAVE_PAGE", path: "/field/voice" }, waitUntil: (p: Promise<unknown>) => { done = p; } });
    await done;
    expect([...sw.stores.get("kairos-static-v1")!.keys()]).toEqual(["https://app.test/_next/static/a.js", "https://app.test/_next/static/b.css"]);

    sw.fetchMock.mockRejectedValue(new TypeError("offline"));
    const open = async (path: string) => {
      const r = new Request(`https://app.test${path}`);
      Object.defineProperty(r, "mode", { value: "navigate" });
      let out: Promise<Response> | undefined;
      sw.handlers.fetch({ request: r, respondWith: (p: Promise<Response>) => { out = p; } });
      return (await out)!;
    };
    expect((await open("/field/voice/WO-1")).headers.get("location")).toBe("https://app.test/field/voice?tag=WO-1");
    expect((await open("/field/voice/WO&A+1")).headers.get("location")).toBe("https://app.test/field/voice?tag=WO%26A%2B1");
    expect(await (await open("/field/voice?tag=WO-1")).text()).toContain("/_next/static/a.js");

    // The signal goes halfway through saving a new release: the whole older copy stays.
    sw.fetchMock.mockImplementation(async (r: string | Request) => {
      if (r === "/field/voice") return new Response(`<html>new "/_next/static/new.js"</html>`);
      throw new TypeError("offline");
    });
    sw.handlers.message({ data: { type: "SAVE_PAGE", path: "/field/voice" }, waitUntil: (p: Promise<unknown>) => { done = p; } });
    await done;
    expect(await sw.stores.get("kairos-shell-v5")!.get("https://app.test/field/voice")!.clone().text()).not.toContain("new.js");
  });
});

describe("service worker page data", () => {
  it("never answers a server-component request from the cache", () => {
    const sw = load();
    let answered = false;
    for (const req of [
      new Request("https://app.test/briefs?_rsc=abc"),
      new Request("https://app.test/briefs", { headers: { RSC: "1" } }),
    ]) {
      sw.handlers.fetch({ request: req, respondWith: () => { answered = true; } });
    }
    expect(answered).toBe(false);
    expect(sw.fetchMock).not.toHaveBeenCalled();
  });
});

describe("service worker static files", () => {
  it("drops the files not used for longest, and never a saved page", async () => {
    const sw = load();
    sw.fetchMock.mockImplementation(async () => new Response("x"));
    const page = new Map([["https://app.test/briefs", new Response("saved")]]);
    sw.stores.set("kairos-shell-v5", page);
    const file = async (n: number) => {
      let out: Promise<Response> | undefined;
      sw.handlers.fetch({ request: new Request(`https://app.test/_next/static/${n}.js`), respondWith: (p: Promise<Response>) => { out = p; } });
      await out;
      await new Promise((r) => setTimeout(r, 0));
    };
    for (let n = 0; n < 250; n++) await file(n);
    await file(0); // still in use: moves to the end
    await file(250);

    const kept = [...sw.stores.get("kairos-static-v1")!.keys()];
    expect(kept).toHaveLength(250);
    expect(kept).toContain("https://app.test/_next/static/0.js");
    expect(kept).not.toContain("https://app.test/_next/static/1.js");
    expect(page.size).toBe(1);
  });
});
