// Kairos Service Worker — shell cache + selective API data cache.
// Navigations: network-first (fresh HTML + current chunk hashes always win online;
// cache is offline fallback only). Static assets: stale-while-revalidate, oldest dropped past a limit.
// API GETs: network-first; the cache is an offline fallback only, and is keyed per signed-in user
// (the Bearer token's `sub`) so one user's data is never served to another. Write queue lives in idb.ts.
// A saved copy carries the time it was saved, and the page is told when it was given one, so the shell
// can say the data may be out of date. Sign-out posts {type:"LOGOUT"}, which deletes every cache.
// Registered in production only (app-shell.tsx) — in dev a cached shell fights HMR.

// v5: pages only. v4 also held the static files, which nothing removed. v3: v2 also held Next's page-data (RSC) responses.
const SHELL = "kairos-shell-v5";
// Scripts, styles, fonts and images. Every release adds files under new names, so only the ones used last are
// kept: a build has about 100, so this holds the current one and the one before it.
const STATIC = "kairos-static-v1";
const MAX_STATIC = 250;
// v3: entries carry SAVED_AT. v2: v1 held unkeyed, cache-first entries that any user could be served.
const DATA = "kairos-data-v3";
const SAVED_AT = "x-kairos-saved-at";

/** The response to store, stamped with the time. Call it before the page reads the body. */
function savedCopy(res) {
  const headers = new Headers(res.headers);
  headers.set(SAVED_AT, new Date().toISOString());
  return new Response(res.clone().body, { status: res.status, statusText: res.statusText, headers });
}

// Shown for a page that was never saved here. It used to be the saved Briefs page under the wrong URL.
const OFFLINE_HTML = `<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Kairos: Offline</title><style>:root{color-scheme:light dark}body{font:16px/1.5 system-ui;max-width:32rem;margin:20vh auto;padding:0 20px}</style><h1>You Are Offline</h1><p>This page is not saved on this device. Connect and reload it, or open your <a href="/briefs">saved briefs</a>.</p></html>`;

// API paths worth caching offline (GET only)
// /auth/me too: the shell will not render a page without the profile, so offline the cached briefs
// were unreachable behind "cannot reach the server".
const DATA_PATTERNS = ["/auth/me", "/briefs", "/assets", "/elicitation"];

self.addEventListener("install", () => self.skipWaiting());

self.addEventListener("activate", (e) => {
  e.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(
          keys.filter((k) => k !== SHELL && k !== STATIC && k !== DATA).map((k) => caches.delete(k)),
        ),
      )
      .then(() => self.clients.claim()),
  );
});

// `put` moves a file to the end of the list, so the front holds the ones not used for longest.
async function dropOldest(cache) {
  const keys = await cache.keys();
  await Promise.all(keys.slice(0, -MAX_STATIC).map((k) => cache.delete(k)));
}

// `sub` of the JWT the page sent, or null when there is none to key the cache on.
function bearerSub(request) {
  const auth = request.headers.get("Authorization") || "";
  if (!auth.startsWith("Bearer ")) return null;
  try {
    const payload = auth.slice(7).split(".")[1].replace(/-/g, "+").replace(/_/g, "/");
    return JSON.parse(atob(payload)).sub || null;
  } catch {
    return null;
  }
}

// One entry per (user, URL): the Cache API keys by URL alone, so the user goes into the key.
function cacheKey(url, sub) {
  return new Request(`${self.location.origin}/__api-cache/${encodeURIComponent(sub)}/${encodeURIComponent(url)}`);
}

// Save a page nobody has opened yet, with the scripts, styles and fonts it names. Moving inside the app loads no
// document, so a page opened only from the menu was never saved and could not be opened without a signal.
async function savePage(path) {
  const res = await fetch(path);
  if (!res.ok || res.redirected) return;
  const html = await res.clone().text();
  const files = [...new Set(html.match(/\/_next\/static\/[^"'\\\s)]+|\/theme-init\.js/g))];
  const cache = await caches.open(STATIC);
  await Promise.all(files.map(async (file) => {
    const request = new Request(new URL(file, self.location.origin));
    // Put again even when it is there: that moves it off the front of the list, where the oldest are dropped.
    const got = (await cache.match(request)) ?? (await fetch(request));
    if (!got.ok) throw new Error(`${file} answered ${got.status}`);
    await cache.put(request, got);
  }));
  await dropOldest(cache);
  // Last: a signal lost halfway must leave the older whole copy, not a new page without its scripts.
  await (await caches.open(SHELL)).put(new Request(new URL(path, self.location.origin)), savedCopy(res));
}

// Sign-out: forget every cached page and API response, whatever user they belonged to.
self.addEventListener("message", (e) => {
  if (e.data && e.data.type === "LOGOUT") {
    e.waitUntil(caches.keys().then((keys) => Promise.all(keys.map((k) => caches.delete(k)))));
  }
  if (e.data && e.data.type === "SAVE_PAGE") e.waitUntil(savePage(e.data.path).catch(() => {}));
});

self.addEventListener("fetch", (e) => {
  const { request } = e;
  if (request.method !== "GET") return;

  const url = new URL(request.url);
  // The API is the only cross-origin fetch the app makes, so any non-frontend
  // origin is API traffic — works for :8000 in dev and real domains in prod.
  const isApi = url.origin !== self.location.origin || url.pathname.startsWith("/api/");

  if (isApi) {
    const shouldCache = DATA_PATTERNS.some((p) => url.pathname.includes(p));
    const sub = bearerSub(request);
    if (!shouldCache || !sub) return; // uncached API calls, and anything not tied to a user, pass through
    const key = cacheKey(request.url, sub);
    e.respondWith(
      fetch(request)
        .then((res) => {
          if (res.ok) {
            const copy = savedCopy(res);
            caches.open(DATA).then((cache) => cache.put(key, copy));
          }
          return res;
        })
        .catch(async () => {
          const cached = await (await caches.open(DATA)).match(key);
          if (!cached) return Response.error();
          const client = await self.clients.get(e.clientId);
          client?.postMessage({ type: "SAVED_COPY", at: cached.headers.get(SAVED_AT) });
          return cached;
        }),
    );
    return;
  }

  // Page navigations: network-first. Serving a cached HTML shell here is what
  // breaks the app — after any rebuild/deploy the chunk hashes change, the stale
  // shell references dead chunks, and the client hard-reloads into the same cache
  // (infinite refresh loop). Cache is only a fallback when the network is down.
  if (request.mode === "navigate") {
    e.respondWith(
      fetch(request)
        .then((res) => {
          // Clone now, before the page takes the body: cloned inside caches.open().then, the
          // body was usually already read, clone() threw and the offline shell never filled.
          if (res.ok) {
            const copy = savedCopy(res);
            caches.open(SHELL).then((cache) => cache.put(request, copy));
          }
          return res;
        })
        .catch(async () => {
          // Its tag is read in the browser, so one saved copy serves every address.
          const cached = await (await caches.open(SHELL)).match(url.pathname === "/field/voice" ? new Request(`${url.origin}/field/voice`) : request);
          // A work order's own voice page is rarely saved. The general one is, and takes its tag from the address.
          const workOrder = /^\/field\/voice\/([^/]+)$/.exec(url.pathname);
          if (!cached && workOrder) return Response.redirect(`${url.origin}/field/voice?tag=${workOrder[1].replace(/[&+]/g, encodeURIComponent)}`);
          if (!cached) return new Response(OFFLINE_HTML, { status: 503, headers: { "Content-Type": "text/html; charset=utf-8" } });
          // The page is not listening yet, so the time goes into the document itself.
          const html = (await cached.text()).replace("<html", `<html data-saved-at="${cached.headers.get(SAVED_AT)}"`);
          return new Response(html, { headers: cached.headers });
        }),
    );
    return;
  }

  // Page data for in-app navigation (React Server Components) is rendered for the signed-in user
  // and keyed by URL alone, so caching it served one user's data to the next on a shared device.
  if (request.headers.get("RSC") || url.searchParams.has("_rsc")) return;

  // Static assets (hashed, immutable): stale-while-revalidate
  e.respondWith(
    caches.open(STATIC).then((cache) =>
      cache.match(request).then((cached) => {
        const fresh = fetch(request).then((res) => {
          if (res.ok) cache.put(request, res.clone()).then(() => dropOldest(cache));
          return res;
        });
        return cached ?? fresh;
      }),
    ),
  );
});
