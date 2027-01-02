import type {
  Brief,
  BriefsResponse,
  ComplianceDashboard,
  ComplianceGap,
  ComplianceGapsResponse,
  AssetsResponse,
  Conflict,
  ConflictsResponse,
  QuarantineResponse,
  PromoteQuarantineRequest,
  RcaPack,
  DocumentsResponse,
  VaultDocument,
  WaitingForMe,
  AssetDetail,
  AssetAlias,
  AssetKnowledgeResponse,
  AuthorityLevel,
  SlaReport,
  MocResponse,
  MocItem,
  MocDraft,
  CircuitBreakerState,
  ModelGateHistory,
  ModelGateResult,
  ModelGateRunResponse,
  BlastRadiusReport,
  BlastRadiusItem,
  OldValue,
  StillStated,
  ElicitationQuestion,
  ElicitationSession,
  OffboardingProgramme,
  OperationalEvent,
  EventsResponse,
  EventSummary,
  PlantState,
  PlantOperatingState,
  GovernorEventState,
  DocumentStatus,
  DocumentPipelineStage,
  TopologyGraph,
  TopologyNode,
  TopologyEdge,
  AuditLogEntry,
  AuditLogResponse,
  HealthDetailed,
  ServiceHealth,
  AuditPack,
  OtCoverage,
  GraphNodeData,
  GraphEdgeData,
  KnowledgeGraphData,
  AssetCoverage,
  CrossSitePatterns,
} from "./types";
import { type CopilotAnswer } from "./copilot";
import { criticalityMeta } from "./utils";
import { label } from "./labels";
import { forget } from "./recall";

// Live in dev mode: no Authorization header → backend treats the caller as
// dev-user / engineer (docs/API.md §Auth).
//
// There are no fixture fallbacks. Fetchers throw when the backend is unreachable and the UI
// renders error+retry. The previous behaviour — returning bundled fixtures tagged
// `source: "demo"` — could never reach the screen anyway (the live-only guard mapped it to an
// error), so it only made failures look like data in the source.

// Server components run inside the container — use the internal Docker hostname.
// Browser clients use the public URL (host port-mapped).
export const API_BASE =
  typeof window === "undefined"
    ? (process.env.API_INTERNAL_URL ?? process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000")
    : (process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000");

const TOKEN_KEY = "kairos-token";
const REFRESH_KEY = "kairos-refresh";
const ACCESS_COOKIE = "kairos-access";

export function isStrictAuth(): boolean {
  return process.env.NEXT_PUBLIC_AUTH_STRICT === "true";
}

function accessTokenMaxAge(token: string): number {
  try {
    const payload = token.split(".")[1];
    const { exp } = JSON.parse(atob(payload.replace(/-/g, "+").replace(/_/g, "/"))) as { exp?: number };
    if (typeof exp === "number") return Math.max(0, Math.floor(exp - Date.now() / 1000));
  } catch {
    // Non-JWT development tokens still need a bounded browser session.
  }
  return 60 * 60;
}

export function storeSession(accessToken: string, refreshToken?: string): void {
  if (typeof window === "undefined") return;
  try {
    localStorage.setItem(TOKEN_KEY, accessToken);
    if (refreshToken) localStorage.setItem(REFRESH_KEY, refreshToken);
  } catch {
    // Storage can be disabled; the short-lived cookie still carries the session.
  }
  writeAccessCookie(accessToken);
}

// Mirrors the access token into a cookie so server components can read as the signed-in user.
// Written in every mode, not only strict: without it, SSR reads fell back to the backend's dev
// mock user, so a field worker's own brief 404'd and their inbox showed someone else's.
function writeAccessCookie(accessToken: string): void {
  document.cookie = `${ACCESS_COOKIE}=${encodeURIComponent(accessToken)}; Path=/; SameSite=Lax; Max-Age=${accessTokenMaxAge(accessToken)}${location.protocol === "https:" ? "; Secure" : ""}`;
}

/** Client-side bearer token (set at login). */
export function getToken(): string | null {
  if (typeof window === "undefined") return null;
  try {
    const token = localStorage.getItem(TOKEN_KEY);
    // Sessions created before the cookie mirror existed get it on first use, not only at next login.
    if (token && !document.cookie.includes(`${ACCESS_COOKIE}=`)) writeAccessCookie(token);
    return token;
  } catch {
    return null;
  }
}

/** The signed-in user's token for a read — from storage in the browser, the cookie mirror on the
 *  server. Sent whenever it exists; strict mode only decides whether a 401 forces a re-login.
 *  With no session at all, the request goes out bare and the backend's dev bypass applies. */
async function getStrictReadToken(): Promise<string | null> {
  if (typeof window !== "undefined") return getToken();
  const { cookies } = await import("next/headers");
  return (await cookies()).get(ACCESS_COOKIE)?.value ?? null;
}

/** The `sub` claim of an access token, or "" for a non-JWT (development) token. Offline writes are
 *  tagged with it so they are only replayed for the user who made them. */
export function tokenUserId(token: string | null): string {
  if (!token) return "";
  try {
    const { sub } = JSON.parse(atob(token.split(".")[1].replace(/-/g, "+").replace(/_/g, "/"))) as { sub?: string };
    return typeof sub === "string" ? sub : "";
  } catch {
    return "";
  }
}

/** Deletes every service-worker cache. Saved pages are keyed by URL alone and hold whatever was
 *  rendered for the user who opened them, so none may outlive that user's session. */
export async function wipeCaches(): Promise<void> {
  try {
    await Promise.all((await caches.keys()).map((k) => caches.delete(k)));
  } catch { /* no Cache API */ }
}

/** Explicit sign-out: the tokens go at once; the promise settles when the caches and this user's
 *  unsent offline writes and voice notes are gone too. Another user's stay for them. Never rejects. */
export async function clearSession(): Promise<void> {
  const userId = tokenUserId(getToken());
  endSession();
  try { navigator.serviceWorker?.controller?.postMessage({ type: "LOGOUT" }); } catch { /* no service worker */ }
  await Promise.all([
    wipeCaches(),
    import("./idb").then(({ removeWrites }) => removeWrites(userId)).catch(() => {}),
    import("./voice-notes").then(({ removeNotes }) => removeNotes(userId)).catch(() => {}),
    import("./alerts").then(({ turnAlertsOff }) => turnAlertsOff()).catch(() => {}), // the next user must not get them
  ]);
}

/** Forced expiry (a 401 the refresh token could not repair): drops the tokens but keeps the offline
 *  queue, so unsent writes survive until the same user signs back in, and the saved pages, which the
 *  next sign-in wipes. */
export function expireSession(): void {
  endSession();
}

function endSession(): void {
  if (typeof window === "undefined") return;
  forget();
  let token: string | null = null;
  let refreshToken: string | null = null;
  try {
    token = localStorage.getItem(TOKEN_KEY);
    refreshToken = localStorage.getItem(REFRESH_KEY);
    localStorage.removeItem(TOKEN_KEY);
    localStorage.removeItem(REFRESH_KEY);
  } catch {
    // Storage can be disabled; the redirect still prevents a stale protected view.
  }
  document.cookie = `${ACCESS_COOKIE}=; Path=/; Max-Age=0; SameSite=Lax`;
  try { sessionStorage.clear(); } catch { /* storage disabled */ } // Copilot history
  if (token) revokeSession(token, refreshToken);
}

/** Best-effort server-side revocation. Never awaited and never allowed to throw: sign-out must work
 *  offline and when the backend is down. The refresh token goes along because an access token that
 *  has expired cannot revoke its own session. */
function revokeSession(token: string, refreshToken?: string | null): void {
  try {
    void fetch(`${API_BASE}/auth/logout`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
      body: JSON.stringify({ refresh_token: refreshToken ?? null }),
      keepalive: true,
      signal: AbortSignal.timeout(WRITE_TIMEOUT_MS),
    }).catch(() => {});
  } catch {
    // fetch unavailable
  }
}

let refreshInFlight: Promise<boolean> | null = null;
// When a refresh last succeeded in this page load (module state, so a reload starts at 0).
let refreshedAt = 0;

/** True when the session was refreshed in the last minute. The shell refreshes before it renders a
 *  page, so a server page that failed on the old cookie meets a token that already looks valid; this
 *  is how the error boundary still knows a reload would fix it. Bounded, so an unrelated error an hour
 *  after the last refresh shows its message instead of reloading the app first. */
export function refreshedJustNow(): boolean {
  return refreshedAt > 0 && Date.now() - refreshedAt < 60_000;
}

/** Single-flight: when the hourly token expires, every subscriber 401s at once, and N parallel
 *  refreshes spent the same rotating refresh token N times; the reuse was rejected and the user
 *  was signed out mid-click. Concurrent callers now share one refresh. */
export function refreshAccessToken(): Promise<boolean> {
  refreshInFlight ??= refreshOnce().finally(() => { refreshInFlight = null; });
  return refreshInFlight;
}

/** True when a signed-in session's access token has (all but) expired, so a server-rendered read
 *  went out without the cookie it carries. False with no session (development bypass). */
export function accessTokenExpired(): boolean {
  if (typeof window === "undefined") return false;
  try {
    const token = localStorage.getItem(TOKEN_KEY);
    return !!token && accessTokenMaxAge(token) < 30;
  } catch {
    return false;
  }
}

async function refreshOnce(): Promise<boolean> {
  if (typeof window === "undefined") return false;
  try {
    const refreshToken = localStorage.getItem(REFRESH_KEY);
    if (!refreshToken) return false;
    const userId = tokenUserId(localStorage.getItem(TOKEN_KEY));
    // The session can change while the request is out: another tab refreshed it, or someone signed out
    // (or in). Storing this answer regardless signed the user back in after a sign-out, and replaced
    // the next user's session with the last one's.
    const replaced = () => localStorage.getItem(REFRESH_KEY) !== refreshToken;
    const sameUser = () => {
      const token = localStorage.getItem(TOKEN_KEY);
      return !!token && tokenUserId(token) === userId;
    };
    const res = await fetch(`${API_BASE}/auth/refresh`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ refresh_token: refreshToken }),
      // Bounded: every caller now waits on this one request, so a hung refresh would hang them all.
      signal: AbortSignal.timeout(WRITE_TIMEOUT_MS),
    });
    const data = res.ok ? ((await res.json()) as { access_token: string; refresh_token?: string }) : null;
    if (replaced()) {
      if (sameUser()) return true; // another tab refreshed first: use what it stored
      if (data) revokeSession(data.access_token, data.refresh_token);
      throw apiError(401); // never retry this request as whoever is signed in now
    }
    // Only a rejected refresh token ends the session. An outage, a rate limit or a dropped network
    // throws instead, so the caller shows a retryable error and the user stays signed in.
    if (res.status === 401 || res.status === 400) return false;
    if (!data) throw apiError(503);
    storeSession(data.access_token, data.refresh_token);
    refreshedAt = Date.now();
    return true;
  } catch (err) {
    throw err instanceof ApiError ? err : apiError(503);
  }
}

/** Full navigation to sign-in from module code, which has no router. A hard load also drops every
 *  in-memory cache the signed-out session filled. */
/** Only a same-origin path is a return address. Prefix checks alone are not enough: browsers strip
 *  tabs and newlines from URLs, so "/\t/evil.example" becomes "//evil.example". Control characters
 *  and backslashes are refused, then the value is parsed the way the browser will navigate it and
 *  its origin compared with this one. */
export function safeNext(next: string | null | undefined): string | null {
  if (!next || typeof window === "undefined") return null;
  if (!next.startsWith("/") || /[\u0000-\u001F\u007F\\]/.test(next)) return null;
  let url: URL;
  try {
    url = new URL(next, window.location.origin);
  } catch {
    return null;
  }
  // "/.//evil.example" stays on this origin but cleans to the path "//evil.example", which the next
  // navigation reads as another site.
  if (url.origin !== window.location.origin || url.pathname.startsWith("//") || url.pathname.startsWith("/login")) return null;
  return url.pathname + url.search + url.hash;
}

/** The sign-in page, remembering where the user was, and saying when a session ended on its own.
 *  An expired session used to drop the user on a bare form with their page forgotten. */
export function loginUrl(expired = false): string {
  if (typeof window === "undefined") return "/login";
  const here = safeNext(window.location.pathname + window.location.search);
  const qs = new URLSearchParams();
  if (here) qs.set("next", here);
  if (expired) qs.set("expired", "1");
  return qs.size ? `/login?${qs}` : "/login";
}

/** Leave with a full page load, which drops every page and profile the app holds in memory. Used
 *  whenever the signed-in user changes: after an in-app navigation, Back showed the next person on a
 *  shared device the last one's pages. */
export function leaveTo(url: string): void {
  window.location.replace(url);
}

function goToLogin(): void {
  // Module scope, no router: a full navigation to the sign-in page.
  if (typeof window !== "undefined") window.location.assign(loginUrl(true));
}

/** Refresh on behalf of the user a request was sent as. Someone else may have signed in, in another tab,
 *  while it was out: retried then, it went out with their token and was filed under their name. */
async function refreshFor(userId: string): Promise<boolean> {
  const sameUser = () => tokenUserId(getToken()) === userId;
  if (!sameUser()) throw apiError(401);
  const refreshed = await refreshAccessToken();
  if (!sameUser()) throw apiError(401);
  return refreshed;
}

export async function fetchWithSession(path: string, init: RequestInit, timeoutMs = WRITE_TIMEOUT_MS): Promise<Response> {
  const makeRequest = () => {
    const token = getToken();
    return fetch(`${API_BASE}${path}`, {
      ...init,
      headers: { Accept: "application/json", ...init.headers, ...(token ? { Authorization: `Bearer ${token}` } : {}) },
      signal: init.signal ?? AbortSignal.timeout(timeoutMs),
    });
  };

  const userId = tokenUserId(getToken());
  let res = await makeRequest();
  if (init.method !== "GET") forget();
  if (res.status !== 401) return res;
  if (await refreshFor(userId)) res = await makeRequest();
  if (init.method !== "GET") forget();
  if (res.status === 401) expireSession();
  return res;
}

// Bounded, so a hung backend fails visibly instead of hanging forever.
const WRITE_TIMEOUT_MS = 8000;

/** Budget for the two endpoints that run NIM synthesis: `/search/synthesize` and
 *  `/search/rca-pack`. Both measure ~90s end to end, so they cannot share the 8s write default.
 *  Kept as one constant because they must move together — and must stay above
 *  `NVIDIA_NIM_TIMEOUT` (60s) so the backend's own cascade gets to run before the client aborts. */
const SYNTHESIS_TIMEOUT_MS = 90_000;

/** An HTTP failure from the API. The message is written for the person reading it: the server's
 *  own `detail` when it sent one (it explains a 429 demo limit, a 422 or a lockout), otherwise a
 *  plain sentence for the status. The `(HTTP NNN)` suffix stays because callers branch on it.
 *  It used to be `/search/synthesize/stream → HTTP 429`, an API path shown to plant users. */
export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
    this.name = "ApiError";
  }
}

const STATUS_TEXT: Record<number, string> = {
  400: "The request was not accepted",
  401: "Your session has ended. Sign in again",
  403: "You do not have access to this",
  404: "Not found",
  409: "This was already done, or someone changed it first",
  413: "The file is too large",
  422: "Some of the input is not valid",
  429: "Too many requests. Try again shortly",
};

function apiError(status: number, detail = ""): ApiError {
  const base = detail || STATUS_TEXT[status] || (status >= 500 ? "The server had a problem. Try again" : "The request failed");
  return new ApiError(status, `${base.replace(/\.$/, "")} (HTTP ${status})`);
}

async function httpError(res: Response): Promise<ApiError> {
  let detail = "";
  try {
    const body = await res.clone().json();
    if (typeof body?.detail === "string") detail = body.detail;
  } catch {
    /* not JSON */
  }
  return apiError(res.status, detail);
}

/** The HTTP status an error carries, from an ApiError or a message ending in "HTTP NNN". */
export function errorStatus(e: unknown): number | null {
  if (e instanceof ApiError) return e.status;
  const m = e instanceof Error ? /HTTP (\d{3})\)?$/.exec(e.message) : null;
  return m ? Number(m[1]) : null;
}

/** Authenticated write from the browser. Retries once after a silent token refresh on 401. */
export async function postJson<T>(path: string, body: unknown, timeoutMs = WRITE_TIMEOUT_MS): Promise<T> {
  const makeReq = (tok: string | null) =>
    fetch(`${API_BASE}${path}`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "application/json",
        ...(tok ? { Authorization: `Bearer ${tok}` } : {}),
      },
      body: JSON.stringify(body),
      signal: AbortSignal.timeout(timeoutMs),
    });

  const userId = tokenUserId(getToken());
  let res = await makeReq(getToken());
  if (res.status === 401) {
    const refreshed = await refreshFor(userId);
    if (!refreshed) {
      // clear session and redirect — no router available outside components
      expireSession();
      goToLogin();
      throw apiError(401);
    }
    res = await makeReq(getToken());
  }
  if (res.status === 401) {
    expireSession();
    goToLogin();
  }
  forget();
  if (!res.ok) throw await httpError(res);
  return (await res.json()) as T;
}

/**
 * POST that consumes a `text/event-stream` response, invoking `onEvent` per SSE frame.
 *
 * `EventSource` cannot be used: it is GET-only and cannot send the Authorization header, and
 * synthesis needs a JSON body carrying the retrieved context.
 *
 * Throws like every other fetcher here — there is no fixture to fall back to, so a dead stream
 * must surface as an error the UI can retry, never as an empty answer that reads like "no
 * knowledge found".
 */
async function postSse(
  path: string,
  body: unknown,
  timeoutMs: number,
  onEvent: (event: string, data: Record<string, unknown>) => void,
  signal?: AbortSignal,
): Promise<void> {
  // Through the shared refresh path: an expired token used to bounce the presenter to /login
  // mid-question, while every other helper refreshed silently and retried.
  const res = await fetchWithSession(
    path,
    {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
      body: JSON.stringify(body),
      // The caller's cancel (a new chat, leaving the page) as well as the time budget.
      signal: signal ? AbortSignal.any([signal, AbortSignal.timeout(timeoutMs)]) : undefined,
    },
    timeoutMs,
  );
  if (res.status === 401) goToLogin();
  if (!res.ok) throw await httpError(res);
  if (!res.body) throw new Error("The server sent no answer stream. Try again.");

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      // Frames are separated by a blank line. A partial frame stays in the buffer — parsing it
      // early would hand the UI half a JSON object.
      let split: number;
      while ((split = buffer.indexOf("\n\n")) !== -1) {
        const frame = buffer.slice(0, split);
        buffer = buffer.slice(split + 2);
        let name = "message";
        const dataLines: string[] = [];
        for (const line of frame.split("\n")) {
          if (line.startsWith("event:")) name = line.slice(6).trim();
          else if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
        }
        if (!dataLines.length) continue;
        let data: Record<string, unknown>;
        try {
          data = JSON.parse(dataLines.join("\n"));
        } catch {
          // A frame we cannot parse is skipped rather than killing the stream — the terminal
          // `done` event is what the caller actually depends on.
          continue;
        }
        // Outside the parse guard on purpose: `onEvent` throws for a server `error` frame, and
        // that must reject the whole stream, not be swallowed as an unparseable frame.
        onEvent(name, data);
      }
    }
  } finally {
    reader.releaseLock();
  }
}

// Uploads (voice notes, scanned P&IDs) can be large on slow field links — the 8s write
// budget would abort them mid-transfer, so give multipart a much longer ceiling.
const UPLOAD_TIMEOUT_MS = 120_000;

// An AWS Lambda request stops at 6 MB, about 4.5 MB of file. Anything over this goes straight to storage.
const DIRECT_UPLOAD_BYTES = 4 * 1024 * 1024;

/** Post a form with one `file`. With `NEXT_PUBLIC_STORAGE_URL` set, a big file goes straight to storage on
 *  a one-time link from `linkPath` and the form carries its `upload_id` instead; unset, every file goes
 *  through the API. */
async function postUpload<T>(path: string, linkPath: string, body: FormData): Promise<T> {
  const file = body.get("file");
  if (process.env.NEXT_PUBLIC_STORAGE_URL && file instanceof File && file.size > DIRECT_UPLOAD_BYTES) {
    const { upload_id, url, headers } = await postJson<{ upload_id: string; url: string; headers: Record<string, string> }>(linkPath, { size: file.size });
    let res: Response;
    try {
      res = await fetch(url, {
        method: "PUT",
        // The link is signed for exactly these. The type is opaque on purpose: the API stores the type it checked.
        headers,
        body: file,
        signal: AbortSignal.timeout(UPLOAD_TIMEOUT_MS),
      });
    } catch {
      throw new Error("The file could not be sent. Check your connection and try again.");
    }
    if (!res.ok) throw new Error("File storage refused the file. Try again.");
    body.delete("file");
    body.set("upload_id", upload_id);
    body.set("file_name", file.name);
    body.set("content_type", file.type);
  }
  return postMultipart<T>(path, body);
}

async function postMultipart<T>(path: string, body: FormData): Promise<T> {
  const res = await fetchWithSession(path, { method: "POST", body }, UPLOAD_TIMEOUT_MS);
  if (!res.ok) throw await httpError(res);
  return (await res.json()) as T;
}

export function ackBrief(briefId: string, body: { signature?: string; notes?: string }) {
  // Mirrors routers/briefs.py `ack_brief`. A second ack of the same brief is a 409, which postJson
  // surfaces as a thrown "HTTP 409".
  return postJson<{
    status: "acknowledged" | "pending_countersignature";
    brief_id: string;
    acknowledged_by: string;
    signature: string;
  }>(`/briefs/${encodeURIComponent(briefId)}/ack`, body);  // the server signs with the token user
}

/**
 * Second of the two signatures a PTW brief requires. The backend sets `acknowledged_at`
 * here, not at ack time — a safety-critical brief is only complete once a distinct second
 * authority (reliability/admin) has signed.
 */
export function countersignBrief(briefId: string) {
  return postJson<{
    status: string;
    brief_id: string;
    acknowledged_by: string;
    countersigned_by: string;
    countersigned_at: string;
  }>(`/briefs/${encodeURIComponent(briefId)}/countersign`, {});
}

export function sendBriefFeedback(briefId: string, rating: string, notes?: string) {
  // Mirrors routers/briefs.py `submit_feedback`.
  return postJson<{ status: "received"; brief_id: string; rating: string }>(`/briefs/${encodeURIComponent(briefId)}/feedback`, { rating, notes });
}

/**
 * Only "live" exists. The former "demo" member meant "this fetcher fell back to a bundled
 * fixture", which the live-only policy then mapped straight to an error state — so it could
 * never reach the screen, yet every fetcher still carried a fixture path and every page still
 * had an unreachable demo branch. Fetchers now throw instead, and the type is a single member
 * so nothing can reintroduce the fallback silently.
 */
export interface KnowledgeEdge {
  claim: string;
  authority_level: AuthorityLevel;
  verification: "verified" | "unverified" | "disputed";
  source_doc: string;
  /** The edge type. DOCUMENTED_BY only links a document; it asserts nothing. */
  relationship: string;
  /** The edge type for display ("Has procedure"), so a fact whose target is a file says what it is. */
  relationshipLabel: string;
  /** Set when this is a limit with a value ("18.5 bar"), as a document sets it or a report repeats it. */
  limit?: { value: string; restated: boolean; /** Another document in force sets another value. */ differs: boolean };
}

export type DataSource = "live";

export interface Fetched<T> {
  data: T;
  source: DataSource;
}

// Live-only policy: give real queries room to land. A read from an API copy that still has to
// start took up to 4.8 s on AWS Lambda (docs/DEPLOY.md § 18), so reads get 8 s. A genuinely
// down or hanging backend still surfaces as an error+retry, never as fabricated data.
const READ_TIMEOUT_MS = 8000;

/** `bodyOn` lists error statuses whose body is the answer (a readiness probe reports a down store as
 *  a 503 with the per-check detail), so they are read instead of thrown. */
async function getJson<T>(path: string, timeoutMs = READ_TIMEOUT_MS, requireAuth = false, bodyOn: number[] = []): Promise<T> {
  const makeRequest = async () => {
    // `getStrictReadToken()` withholds the token outside strict-auth mode (most reads run on
    // the backend's dev-bypass instead, deliberately a low-privilege "engineer" mock user).
    // A role-gated endpoint can't rely on that bypass to grant it anything — `requireAuth`
    // sends whatever real token is actually in the browser, so a role check is checking the
    // signed-in user's real role, not the dev-bypass default. Without this, /health/model
    // 403'd every time monitoring was toggled on: no header → dev-bypass "engineer" → admin
    // required → denied, 100% reproducible, not a flaky probe.
    const token = requireAuth ? getToken() : await getStrictReadToken();
    return fetch(`${API_BASE}${path}`, {
      cache: "no-store",
      headers: { Accept: "application/json", ...(token ? { Authorization: `Bearer ${token}` } : {}) },
      signal: AbortSignal.timeout(timeoutMs),
    });
  };

  const userId = tokenUserId(getToken());
  let res = await makeRequest();
  const sentToken = isStrictAuth() || requireAuth;
  
  if (res.status === 401 && sentToken) {
    if (!await refreshFor(userId)) {
      expireSession();
      goToLogin();
      throw apiError(401);
    }
    res = await makeRequest();
  }
  if (res.status === 401 && sentToken) {
    expireSession();
    goToLogin();
  }
  if (!res.ok && !bodyOn.includes(res.status)) throw await httpError(res);
  return (await res.json()) as T;
}

// Liveness probe for a single endpoint — returns HTTP status + latency, never throws.
// Used by the System Health page to show each API surface live. Pass only safe read-only GETs.
export type ProbeResult = { ok: boolean; status: number; latencyMs: number };
export async function probeEndpoint(path: string, timeoutMs = 8000): Promise<ProbeResult> {
  const t0 = (typeof performance !== "undefined" ? performance.now() : Date.now());
  try {
    const token = await getStrictReadToken();
    const res = await fetch(`${API_BASE}${path}`, {
      cache: "no-store",
      headers: { Accept: "application/json", ...(token ? { Authorization: `Bearer ${token}` } : {}) },
      signal: AbortSignal.timeout(timeoutMs),
    });
    const latencyMs = (typeof performance !== "undefined" ? performance.now() : Date.now()) - t0;
    return { ok: res.ok, status: res.status, latencyMs };
  } catch {
    const latencyMs = (typeof performance !== "undefined" ? performance.now() : Date.now()) - t0;
    return { ok: false, status: 0, latencyMs };
  }
}

// Opt-in liveness probe for a rate-limited model provider (any synthesis tier, jina, groq). Each call spends
// real quota, so the System Health page only fires this when the provider's toggle is on. Never throws.
export type ModelProbe = { provider: string; ok: boolean; status?: number; model?: string; latencyMs?: number; detail?: string | null };
export async function probeModel(provider: string): Promise<ModelProbe> {
  try {
    const r = await getJson<{ provider: string; ok: boolean; status?: number; model?: string; latency_ms?: number; detail?: string | null }>(
      `/health/model?provider=${encodeURIComponent(provider)}`, 25000, true,
    );
    return { provider: r.provider, ok: r.ok, status: r.status, model: r.model, latencyMs: r.latency_ms, detail: r.detail };
  } catch (e) {
    return { provider, ok: false, detail: e instanceof Error ? e.message : "probe failed" };
  }
}

export async function getBriefs(): Promise<Fetched<BriefsResponse>> {
  // The API maximum. At 20 the inbox stopped there with nothing saying more existed; past 50 the
  // inbox says how many it is not showing (brief-inbox.tsx).
  const data = await getJson<BriefsResponse>("/briefs/?unacknowledged_only=false&limit=50");
  // An empty briefs list from a successful call is a VALID live state — no briefs
  // pending, or the governor has suppressed them. BriefInbox renders an honest
  // empty / "governor suppressed" panel for it, so this is never a fixture fallback.
  return { data: { ...data, briefs: data.briefs ?? [] }, source: "live" };
}

/** The inbox as `lib/offline-copies.ts` keeps it for reading without a signal. */
export const OFFLINE_BRIEFS = "/briefs/?unacknowledged_only=false&limit=50&offline_copy=true";

/** A read that `public/sw.js` may answer from this device, and when that copy was saved: null when it is live. */
export async function getOfflineCopy<T>(path: string): Promise<{ data: T; savedAt: string | null }> {
  const res = await fetchWithSession(path, { method: "GET", cache: "no-store" });
  if (!res.ok) throw await httpError(res);
  return { data: (await res.json()) as T, savedAt: res.headers.get("x-kairos-saved-at") };
}

export async function getBrief(briefId: string): Promise<Fetched<Brief | null>> {
  const data = await getJson<Brief>(`/briefs/${encodeURIComponent(briefId)}`);
  return { data, source: "live" };
}

/** The key a browser subscribes to alerts with, and the subscription it got (lib/alerts.ts). */
export async function getAlertKey(): Promise<string> {
  return (await getJson<{ key: string }>("/alerts/key")).key;
}
export function saveAlertDevice(device: { endpoint: string; p256dh: string; auth: string }): Promise<{ new: boolean }> {
  return postJson("/alerts/device", device);
}

// --- Compliance ---
export async function getComplianceGaps(framework?: string): Promise<Fetched<ComplianceGapsResponse>> {
  // Live-only: compliance gaps are real backend data — never substitute a fixture.
  // This is the heaviest query in the app (assets × regulation clauses in Neo4j,
  // ~1s+ cold), so allow a generous 5s abort. A genuine failure propagates to the
  // caller so the page shows a retry state, not fabricated gaps. An empty result
  // is a valid state ("no gaps found"), not an error.
  // Every finding, page by page: the register filters, counts and sorts on the client, and a single
  // default page of 100 showed "100 of 100" out of 872 with the Major tab empty.
  const PAGE = 500;
  const items: ComplianceGap[] = [];
  let first: ComplianceGapsResponse | null = null;
  for (let offset = 0; ; offset += PAGE) {
    const qs = new URLSearchParams({ limit: String(PAGE), offset: String(offset) });
    if (framework && framework !== "All") qs.set("framework", framework);
    const page = await getJson<ComplianceGapsResponse>(`/compliance/gaps?${qs}`, 10_000);
    first ??= page;
    items.push(...page.items);
    if (page.items.length < PAGE || items.length >= page.total) break;
  }
  return { data: { ...first!, items, total: items.length, limit: items.length, offset: 0 }, source: "live" };
}

// --- Assets ---
// Fixture assets carry a richer shape; project them onto the live list envelope.

/** Every registered asset. The registry searches, filters and counts on the client, so it needs
 *  the whole set: a first slice of 100 hid 68 of 168 assets, the real site's ten among them. */
export async function getAssets(): Promise<Fetched<AssetsResponse>> {
  const page = (offset: number) => new URLSearchParams({ limit: "500", offset: String(offset) }); // 500: the API's maximum
  let qs = page(0);
  // 10 s, not the 4 s read default: each page also counts clause gaps in the graph, and a cold
  // server took just over 4 s and failed the whole registry.
  const first = await getJson<AssetsResponse>(`/assets/?${qs}`, 10000);
  // An empty list is a valid live state: the page renders its own empty state.
  if (!first.items) throw new Error("no items");
  const items = [...first.items];
  while (items.length < (first.total ?? 0)) {
    qs = page(items.length);
    const next = await getJson<AssetsResponse>(`/assets/?${qs}`, 10000);
    if (!next.items?.length) break;
    items.push(...next.items);
  }
  return { data: { ...first, items }, source: "live" };
}

// --- Governance: conflicts + quarantine ---
/** One status (`open`, `pending_moc`, `resolved`), or every conflict when none is given. */
export async function getConflicts(status?: string): Promise<Fetched<ConflictsResponse>> {
  const qs = new URLSearchParams({ limit: "200" });
  if (status) qs.set("status", status);
  const data = await getJson<ConflictsResponse>(`/governance/conflicts?${qs}`);
  if (!data.items) throw new Error("no items");
  return { data, source: "live" };
}

export async function getPendingConflicts(): Promise<Fetched<ConflictsResponse>> {
  const data = await getJson<ConflictsResponse>("/governance/conflicts?status=open,pending_moc&limit=200");
  if (!data.items) throw new Error("no items");
  return { data, source: "live" };
}

/** Totals only (limit=1): the overview tiles read `total` and used to download 200 items each. */
export async function getPendingConflictTotal(): Promise<Fetched<{ total: number | null }>> {
  const d = await getJson<ConflictsResponse>("/governance/conflicts?status=open,pending_moc&limit=1");
  return { data: { total: d.total ?? null }, source: "live" };
}

/** A conflict count from `total` alone (limit=1), e.g. `status=open` or `overdue=true`; none counts all. */
export async function getConflictTotal(filter = ""): Promise<number> {
  const qs = new URLSearchParams(filter);
  qs.set("limit", "1");
  const d = await getJson<ConflictsResponse>(`/governance/conflicts?${qs}`);
  if (typeof d.total !== "number") throw new Error("no total");
  return d.total;
}

export async function getPendingQuarantineTotal(): Promise<Fetched<{ total: number | null }>> {
  const d = await getJson<QuarantineResponse>("/governance/quarantine?review_status=pending&limit=1");
  return { data: { total: d.total ?? null }, source: "live" };
}

export async function getQuarantine(): Promise<Fetched<QuarantineResponse>> {
  // `review_status=all`: the page derives Pending/Promoted/Disputed counts and a Resolved tab from
  // this one list. Fetching only the default (pending) left those permanently at 0.
  const data = await getJson<QuarantineResponse>("/governance/quarantine?review_status=all&limit=200");
  if (!data.items) throw new Error("no items");
  return { data, source: "live" };
}

export async function getPendingQuarantine(): Promise<Fetched<QuarantineResponse>> {
  const data = await getJson<QuarantineResponse>("/governance/quarantine?review_status=pending&limit=200");
  if (!data.items) throw new Error("no items");
  return { data, source: "live" };
}

export function resolveConflict(conflictId: string, resolution: { note?: string; decision?: string }) {
  return postJson<{ status: string; conflict_id: string }>(
    `/governance/conflicts/${encodeURIComponent(conflictId)}/resolve`,
    resolution,
  );
}

const PROMOTE_TIMEOUT_MS = 25_000;

export function promoteQuarantine(itemId: string, body: PromoteQuarantineRequest) {
  // `searchable`: false when the words could not be added to search (send it again), null when there are none.
  return postJson<{ status: string; item_id: string; edge_id: string | null; conflict_detected: boolean; searchable: boolean | null }>(
    `/governance/quarantine/${encodeURIComponent(itemId)}/promote`,
    body,
    // The words are indexed before the reply: the 8 s default gave up on a promotion that had worked.
    PROMOTE_TIMEOUT_MS,
  );
}

export function disputeQuarantine(itemId: string, reason: string) {
  return postJson<{ status: string; item_id: string }>(
    `/governance/quarantine/${encodeURIComponent(itemId)}/dispute`,
    { reason },
  );
}

export function requestQuarantineInfo(itemId: string, note: string) {
  return postJson<{ status: "requested"; item_id: string }>(
    `/governance/quarantine/${encodeURIComponent(itemId)}/request-info`,
    { note },
  );
}

export function settleRecheck(itemId: string, wrongDocumentIds: string[], note?: string, rev?: number) {
  return postJson<{ status: "settled"; item_id: string; facts_disputed: number; limits_kept: number }>(
    `/governance/quarantine/${encodeURIComponent(itemId)}/settle-recheck`,
    { wrong_document_ids: wrongDocumentIds, note, rev },
  );
}

export async function getWaitingForMe(): Promise<Fetched<WaitingForMe>> {
  return { data: await getJson<WaitingForMe>("/elicitation/waiting"), source: "live" };
}

export function answerInfoRequest(itemId: string, answer: string) {
  return postJson<{ status: "answered"; item_id: string }>(
    `/elicitation/info-requests/${encodeURIComponent(itemId)}/answer`,
    { answer },
  );
}

// --- Copilot (POST /search/synthesize) + RCA (POST /search/rca-pack) ---
// Both are read-oriented POSTs. Live first, fixture on any error (backend down / refusal path).

type SynthesizePayload = {
  answer: string | null;
  sources?: { document_id: string; authority_level: number; title?: string; text?: string; content?: string; vault_url?: string | null; status?: string; occurred_at?: string | null }[];
  /** 1-based numbers of the sources the answer cited. */
  sources_used?: number[];
  confidence?: number;
  refused?: boolean;
  refusal_reason?: string;
  safety_critical?: boolean;
  model?: string;
  pending_moc?: CopilotAnswer["pending_moc"];
  old_values?: CopilotAnswer["old_values"];
  message?: string | null;
  uncertainty?: string | null;
  rate_limited?: boolean;
};


/**
 * Maps a `/search/synthesize` payload onto `CopilotAnswer`, re-attaching each cited source to the
 * snippet it came from. Shared by the streamed and non-streamed paths deliberately — the two
 * must not disagree about what a refusal or an empty answer looks like.
 */
function finalizeAnswer(live: SynthesizePayload): CopilotAnswer {
  const cited = new Set(live.sources_used ?? []);
  const sources = (live.sources ?? []).map((s, i) => ({
    document_id: s.document_id,
    title: s.title || s.document_id,
    authority_level: (s.authority_level as CopilotAnswer["sources"][number]["authority_level"]) ?? 5,
    excerpt: (s.text ?? s.content ?? "").slice(0, 200),
    vault_url: s.vault_url ?? undefined,
    // Numbered from 1 in the order the model saw them. Without the list, every source counts.
    cited: live.sources_used ? cited.has(i + 1) : undefined,
    superseded: s.status === "superseded",
    occurred_at: s.occurred_at,
  }));
  if (!live.refused && !live.answer?.trim()) {
    return {
      answer: null,
      sources,
      confidence: null,
      refused: false,
      safety_critical: false,
      model: live.model,
      // The backend says why there is no answer (quota exhausted, no evidence); dropping it
      // left a blank card that read the same as "the knowledge base has nothing".
      message: live.message ?? live.uncertainty ?? null,
      rate_limited: !!live.rate_limited,
    };
  }
  return {
    answer: live.answer,
    sources,
    confidence: live.confidence ?? null,
    refused: !!live.refused,
    refusal_reason: live.refusal_reason,
    safety_critical: !!live.safety_critical,
    model: live.model,
    pending_moc: live.pending_moc ?? [],
    old_values: live.old_values,
    uncertainty: live.uncertainty ?? null,
  };
}

export async function synthesize(
  query: string,
  asOf?: string,
  /** Called when the server starts writing, with why the text may be withheld (safety-critical). */
  onSources?: (partial: CopilotAnswer) => void,
  /** Supply to stream the answer progressively. Receives the accumulated text so far.
   *  PROVISIONAL: safety-critical answers never stream, and the terminal payload may still
   *  be a refusal, so never render this as the final answer. */
  onDelta?: (accumulated: string) => void,
  /** Cancels the paid synthesis call, e.g. when the conversation is abandoned. */
  signal?: AbortSignal,
): Promise<CopilotAnswer> {
  // One request. The server retrieves its own evidence and ignores a client `context`, so a
  // client-side GET /search first ran the same hybrid search twice, two
  // embeddings and three stores per question, for titles the server now returns itself.
  const body = asOf ? { query, as_of: asOf } : { query };
  try {
    // Streamed only when the caller supplies `onDelta`. p95 is ~65 s against NVIDIA's shared
    // endpoint, so progressive render is the only lever left on perceived latency, but the
    // streamed text is PROVISIONAL: `done` is authoritative and this function returns it alone.
    if (onDelta) {
      let streamed: string | null = null;
      let final: Record<string, unknown> | null = null;
      await postSse(
        "/search/synthesize/stream",
        body,
        SYNTHESIS_TIMEOUT_MS,
        (event, data) => {
          if (event === "status" && data.stage === "synthesizing") {
            onSources?.({
              answer: null, sources: [], confidence: null, refused: false, safety_critical: false,
              is_synthesizing: true,
              // Why the text is withheld on a safety-critical question, from the server.
              status_reason: (data.reason as string | null) ?? null,
            });
          } else if (event === "delta") {
            streamed = (streamed ?? "") + String(data.text ?? "");
            onDelta(streamed);
          } else if (event === "restart") {
            // The answer was re-synthesized by the fallback cascade. Keeping the partial text
            // would splice two different answers into one no model produced.
            streamed = "";
            onDelta("");
          } else if (event === "done") {
            final = data;
          } else if (event === "error") {
            throw new Error(String(data.detail ?? data.message ?? "synthesis stream failed"));
          }
        },
        signal,
      );
      if (!final) throw new Error("The answer stream ended before it finished. Try again.");
      return finalizeAnswer(final as SynthesizePayload);
    }

    const live = await postJson<SynthesizePayload>("/search/synthesize", body, SYNTHESIS_TIMEOUT_MS);
    return finalizeAnswer(live);
  } catch (e) {
    // Live-only policy: the copilot must never render fabricated content. A failed
    // retrieval or synthesis surfaces as an error the caller shows with a retry.
    throw e instanceof Error ? e : new Error("Copilot synthesis failed");
  }
}

/**
 * Phase-2 trust loop: record the single-tap rating on a synthesized answer.
 *
 * Fire-and-forget by design — a failed rating must never surface as an error over the answer
 * the user is reading. It resolves to false instead, so the caller can leave the control in its
 * un-sent state rather than claiming a save that did not happen.
 */
export async function submitAnswerFeedback(input: {
  query: string;
  rating: "accurate" | "missing_context" | "incorrect";
  note?: string;
  sourcesUsed?: number[];
  model?: string;
}): Promise<boolean> {
  try {
    await postJson<{ status: string }>(
      "/search/feedback",
      {
        query: input.query,
        rating: input.rating,
        note: input.note,
        sources_used: input.sourcesUsed ?? [],
        model: input.model,
      },
      8000,
    );
    return true;
  } catch {
    return false;
  }
}

export async function getRcaPack(
  assetId: string,
  failureCode: string,
  incidentDate?: string,
  includeQuarantine?: boolean
): Promise<RcaPack> {
  try {
    // SYNTHESIS_TIMEOUT_MS, not the 8s write default. This endpoint runs NIM synthesis and
    // measures ~90s, so the abort always fired first: the page showed retry while the backend
    // request completed normally. `synthesize()` already had this budget; rca-pack hits the same
    // model and was simply never given one.
    const live = await postJson<Partial<RcaPack>>("/search/rca-pack", {
      asset_id: assetId,
      failure_code: failureCode,
      incident_date: incidentDate ?? new Date().toISOString(),
      ...(includeQuarantine !== undefined && { include_quarantine: includeQuarantine }),
    }, SYNTHESIS_TIMEOUT_MS);
    if (!live.timeline) throw new Error("no timeline");
    return {
      asset_id: assetId,
      incident_date: live.incident_date ?? new Date().toISOString(),
      failure_code: failureCode,
      timeline: live.timeline ?? [],
      hypotheses: live.hypotheses ?? [],
      supporting_documents: live.supporting_documents ?? [],
      confidence: live.confidence ?? null,
      refused: !!live.refused,
      synthesis_available: !!live.synthesis_available,
      investigation: live.investigation ?? [],
      dropped_hypotheses: live.dropped_hypotheses ?? [],
      operating_conditions: live.operating_conditions ?? null,
      pending_moc: live.pending_moc ?? [],
    };
  } catch (e) {
    // Same live-only policy as synthesize(): an RCA pack of invented hypotheses is worse
    // than no pack. The RCA page already renders a retry on rejection.
    throw e instanceof Error ? e : new Error("RCA pack generation failed");
  }
}

// --- Documents (GET /documents/, /documents/{id}) ---
export async function getDocuments(opts: { limit?: number; offset?: number; status?: string } = {}): Promise<Fetched<DocumentsResponse>> {
  const { limit = 50, offset = 0, status } = opts;
  const qs = new URLSearchParams({ limit: String(limit), offset: String(offset), ...(status ? { doc_status: status } : {}) });
  const data = await getJson<DocumentsResponse>(`/documents/?${qs}`);
  // An empty list is a valid live state: the page renders its own empty state.
  if (!data.items) throw new Error("no items");
  return { data, source: "live" };
}

/** Every document the caller can see, page by page (the list caps a page at 200). */
export async function getAllDocuments(maxPages = 25): Promise<Fetched<DocumentsResponse>> {
  const first = (await getDocuments({ limit: 200 })).data;
  const items = [...first.items];
  for (let page = 1; page < maxPages && items.length < (first.total ?? 0); page++) {
    const next = (await getDocuments({ limit: 200, offset: items.length })).data;
    if (!next.items.length) break;
    items.push(...next.items);
  }
  return { data: { ...first, items }, source: "live" };
}

export async function getDocument(documentId: string): Promise<Fetched<VaultDocument | null>> {
  const data = await getJson<VaultDocument>(`/documents/${encodeURIComponent(documentId)}`);
  return { data, source: "live" };
}

/** The replaced values a document still gives, or null when its text is not indexed and nobody could look. */
export async function getOldValues(documentId: string): Promise<Fetched<OldValue[] | null>> {
  const raw = await getJson<{ items: OldValue[] | null }>(`/documents/${encodeURIComponent(documentId)}/old-values`);
  return { data: raw.items, source: "live" };
}

/** Short-lived signed URL to open a vault artifact in the browser (the stored
 *  vault_url is the auth-only endpoint that a plain link can't open). */
/** `inline`: a link the browser shows, when the server judges the type safe (PDF, image, text);
 *  `shownAs` is then that type. Otherwise, and by default, the link downloads. */
export async function getArtifactLink(
  documentId: string, inline = false,
): Promise<{ url: string; name: string; shownAs: string | null } | null> {
  try {
    const data = await getJson<{ signed_url?: string; file_name?: string; shown_as?: string | null }>(
      `/documents/${encodeURIComponent(documentId)}/artifact-url${inline ? "?inline=true" : ""}`, 8000,
    );
    // Handed to window.open and a frame: only ever an http(s) link, never a javascript: or data: URL.
    return data.signed_url && /^https?:\/\//i.test(data.signed_url)
      ? { url: data.signed_url, name: data.file_name ?? documentId, shownAs: data.shown_as ?? null }
      : null;
  } catch {
    return null;
  }
}

// --- Compliance dashboard ---
export async function getComplianceDashboard(): Promise<Fetched<ComplianceDashboard | null>> {
  const data = await getJson<ComplianceDashboard>("/compliance/dashboard");
  return { data, source: "live" };
}

// --- Audit pack ---
export async function getAuditPack(framework: string): Promise<Fetched<AuditPack | null>> {
  const data = await getJson<AuditPack>(`/compliance/audit-pack?framework=${encodeURIComponent(framework)}`);
  return { data, source: "live" };
}

// --- Governance: SLA report ---
export async function getSlaReport(): Promise<Fetched<SlaReport | null>> {
  const data = await getJson<SlaReport>("/governance/sla-report");
  return { data, source: "live" };
}

// --- Governance: MoC ---
export async function getMocList(): Promise<Fetched<MocResponse>> {
  const data = await getJson<MocResponse>("/governance/moc");
  return { data, source: "live" };
}

export async function getMoc(mocId: string): Promise<Fetched<MocItem | null>> {
  const data = await getJson<MocItem>(`/governance/moc/${encodeURIComponent(mocId)}`);
  return { data, source: "live" };
}

/** Drafts the MoC's document changes. One model call, so it gets the synthesis budget, not the write default. */
export function draftMoc(mocId: string): Promise<{ moc_id: string; draft: MocDraft; draft_generated_at: string }> {
  return postJson(`/governance/moc/${encodeURIComponent(mocId)}/draft`, {}, SYNTHESIS_TIMEOUT_MS);
}

export async function approveMoc(mocId: string, note?: string): Promise<void> {
  await postJson(`/governance/moc/${encodeURIComponent(mocId)}/approve`, { note: note || undefined });
}

/** Refuse a change, or withdraw your own. The reason is required and stays on the record. */
export async function rejectMoc(mocId: string, reason: string): Promise<void> {
  await postJson(`/governance/moc/${encodeURIComponent(mocId)}/reject`, { reason });
}

// --- Governance: circuit breaker ---
export async function getCircuitBreaker(): Promise<Fetched<CircuitBreakerState | null>> {
  const data = await getJson<CircuitBreakerState>("/governance/circuit-breaker");
  return { data, source: "live" };
}

// --- Governance: model gate ---
/** Raw audit-log row from GET /governance/model-gate/history (contract-locked to {items}). */
interface RawGateRow {
  id: number | string;
  entity_id?: string;
  details?: {
    precision?: number;
    recall?: number;
    f1?: number;
    passed?: boolean;
    corpus_size?: number;
    model_name?: string;
    /** Per-entity-type scores. Written by workers/model_validation.py; previously dropped
     *  by this adapter, which is why no surface could show which entity types the model
     *  actually fails on. */
    by_entity_type?: Record<string, { precision?: number; recall?: number; f1?: number; count?: number }>;
    /** Written by the CLI gate (scripts/run_model_validation.py). Absent on Celery rows and on
     *  every row before 2026-08-15 — a run with no verdict renders without one. */
    validity?: "VALID" | "SUSPECT";
    extraction_paths?: Record<string, number>;
    fallback_extractions?: number;
  } | null;
  timestamp?: string;
}

export async function getModelGateHistory(): Promise<Fetched<ModelGateHistory>> {
  // The backend returns raw audit rows {id, entity_id, details, timestamp}; flatten each to
  // the UI ModelGateResult shape here (adapter layer). Rows without metrics are skipped.
  const raw = await getJson<{ items: RawGateRow[]; total?: number; enforced?: boolean }>("/governance/model-gate/history");
  const history: ModelGateResult[] = (raw.items ?? [])
    .filter((r) => r.details && typeof r.details.f1 === "number")
    .map((r) => ({
      run_id: String(r.id),
      task_id: null,
      precision: r.details!.precision ?? 0,
      recall: r.details!.recall ?? 0,
      f1: r.details!.f1 ?? 0,
      passed: !!r.details!.passed,
      corpus_size: r.details!.corpus_size ?? 0,
      run_at: r.timestamp ?? "",
      // entity_id is the model the gate was asked about; details.model_name agrees with it.
      model_name: r.details!.model_name ?? r.entity_id ?? undefined,
      by_entity_type: r.details!.by_entity_type ?? undefined,
      validity: r.details!.validity ?? undefined,
      extraction_paths: r.details!.extraction_paths ?? undefined,
      fallback_extractions: r.details!.fallback_extractions ?? undefined,
    }));
  return { data: { history, total: raw.total ?? history.length, enforced: !!raw.enforced }, source: "live" };
}

export function runModelGate(): Promise<ModelGateRunResponse> {
  return postJson<ModelGateRunResponse>("/governance/model-gate/run", {});
}

// --- Governance: blast radius ---
export async function getBlastRadius(documentId: string): Promise<Fetched<BlastRadiusReport | null>> {
  // Backend returns { document_id, affected_count, affected: [{edge, target}] }.
  // Normalise the edge/target pairs into the flat BlastRadiusItem shape the UI expects.
  const raw = await getJson<{
    document_id: string;
    affected_count: number;
    affected?: Array<{ edge?: Record<string, unknown>; source?: Record<string, unknown>; target?: Record<string, unknown> }>;
  }>(`/governance/blast-radius/${encodeURIComponent(documentId)}`);
  const links: BlastRadiusItem[] = (raw.affected ?? []).map((a, i) => {
    const edge = a.edge ?? {};
    // The affected entity is whichever endpoint is not this document: the SOURCE for
    // Asset→Document edges (DOCUMENTED_BY), the TARGET for Document→Person/Organisation
    // mentions. Always taking the source labelled every mention "Linked entity".
    const source = a.source ?? {};
    const node = Object.keys(source).length && source.document_id !== documentId ? source : (a.target ?? {});
    const assetId = (node.asset_id as string) ?? (node.tag_number as string) ?? undefined;
    return {
      item_id: (edge.edge_id as string) ?? `br-${i}`,
      item_type: assetId ? "asset" : ((node.element_type as string) ?? (edge.relationship_type as string) ?? "fact"),
      description:
        (node.name as string) ??
        (node.tag_number as string) ??
        assetId ??
        (node.label as string) ??
        (node.fact_text as string) ??
        (node.concept_id as string) ??
        "Linked entity",
      asset_id: assetId,
      flagged_for_review: edge.verification_status !== "verified",
    };
  });
  // Each limit a document sets is a link of its own, so an asset is listed once, unverified if any link is.
  const items = [...links.reduce((seen, item) => {
    const key = item.asset_id ?? item.item_id;
    const before = seen.get(key);
    return seen.set(key, before ? { ...before, flagged_for_review: before.flagged_for_review || item.flagged_for_review } : item);
  }, new Map<string, BlastRadiusItem>()).values()];
  const data: BlastRadiusReport = {
    document_id: raw.document_id,
    affected_count: raw.affected_count ?? items.length,
    items,
    generated_at: new Date().toISOString(),
  };
  return { data, source: "live" };
}

// --- Elicitation ---
export async function getElicitationQuestions(workOrderId: string): Promise<Fetched<ElicitationSession | null>> {
  const raw = await getJson<Omit<ElicitationSession, "questions"> & { questions: Array<string | ElicitationQuestion> }>(
    `/elicitation/${encodeURIComponent(workOrderId)}/questions`,
  );
  // The backend stores and returns questions as plain strings. The page reads `question_text` and
  // keys answers by `question_id`, so un-normalised every question rendered blank and every answer
  // was stored under the same `undefined` key.
  const data: ElicitationSession = {
    ...raw,
    questions: (raw.questions ?? []).map((q, i) =>
      typeof q === "string"
        ? { question_id: `q${i}`, question_text: q, context: "", options: null, question_type: "free_text" as const }
        : q,
    ),
  };
  return { data, source: "live" };
}

export function submitElicitationResponses(
  workOrderId: string,
  // Backend `ElicitationAnswer`: `question_index` and/or the question text. A `question_id` key is
  // not part of the contract and was silently dropped, so stored answers lost their questions.
  responses: Array<{ question_index: number; question: string; answer: string }>,
  // One id per interview: a retry or an offline replay sends it again, and the server answers it
  // with the first submission's result instead of filing the answers twice.
  submissionId: string,
) {
  // The work-order endpoint stores the whole interview as one quarantine item and returns its id.
  return postJson<{ item_id: string; status: string }>(
    `/elicitation/${encodeURIComponent(workOrderId)}/responses`,
    { responses, submission_id: submissionId },
  );
}

/** What a work-order voice note will be filed against. 404 when the tag resolves to nothing the
 *  caller can see, so the page can say so before anyone records. */
export async function getVoiceTarget(workOrderId: string): Promise<Fetched<{ work_order_id: string; asset_id: string }>> {
  const data = await getJson<{ work_order_id: string; asset_id: string }>(`/elicitation/${encodeURIComponent(workOrderId)}/voice`);
  return { data, source: "live" };
}

/** `recordedAt`: when it was recorded, for a note that waited on the device. The server knows the author. */
export function submitVoiceNote(workOrderId: string, blob: Blob, recordedAt?: string, draft?: string) {
  const form = new FormData();
  // Endpoint expects the field named "file" (UploadFile param in elicitation router).
  // Keep an uploaded file's real name: Whisper infers the audio format from the extension, so a WAV or
  // MP3 sent as "recording.webm" was decoded as the wrong container.
  const recorded = `recording.${/mp4/.test(blob.type) ? "m4a" : /ogg/.test(blob.type) ? "ogg" : "webm"}`; // iPhone records MP4
  form.append("file", blob, blob instanceof File ? blob.name : recorded);
  if (recordedAt) form.append("recorded_at", recordedAt);
  if (draft) form.append("device_transcript", draft.slice(0, 20_000)); // the server's limit
  // `status: "duplicate"` means this exact audio is already in quarantine and no transcription runs.
  return postUpload<{ task_id?: string; status: string; message?: string }>(
    `/elicitation/${encodeURIComponent(workOrderId)}/voice`, "/elicitation/upload-link", form,
  );
}

// --- Offboarding ---
export async function getOffboardingList(): Promise<Fetched<OffboardingProgramme[]>> {
  // Backend returns { items, total }; tolerate a bare array too.
  const res = await getJson<{ items?: OffboardingProgramme[] } | OffboardingProgramme[]>("/elicitation/offboarding");
  const data = Array.isArray(res) ? res : (res.items ?? []);
  return { data, source: "live" };
}

export async function getOffboarding(programmeId: string): Promise<Fetched<OffboardingProgramme | null>> {
  const data = await getJson<OffboardingProgramme>(`/elicitation/offboarding/${encodeURIComponent(programmeId)}`);
  return { data, source: "live" };
}

// Backend returns { items: [{ id, questions, ... }] }, where `questions` is a plain
// string[] of question texts (not structured ElicitationQuestion objects). Normalize
// into a map keyed by session-item id.
export async function getOffboardingQuestions(programmeId: string): Promise<Fetched<Record<string, string[]>>> {
  const raw = await getJson<{ items?: Array<{ id: string; questions?: string[] }> }>(
    `/elicitation/offboarding/${encodeURIComponent(programmeId)}/questions`,
  );
  const map: Record<string, string[]> = {};
  for (const it of raw.items ?? []) map[it.id] = it.questions ?? [];
  return { data: map, source: "live" };
}

// POST /offboarding/{programme_id}/responses — item_id in body; responses are
// [{question_index, answer}] (questions are positional strings).
export function submitOffboardingResponses(
  programmeId: string,
  itemId: string,
  responses: Array<{ question_index: number; answer: string }>,
) {
  return postJson<{ quarantine_item_id: string; session_id: string; item_id: string; programme_completed: boolean }>(
    `/elicitation/offboarding/${encodeURIComponent(programmeId)}/responses`,
    { item_id: itemId, responses },
  );
}

// --- Events ---
type EventIngestResponse = { status: string; event_id: string };

export function postTagOut(body: {
  source_system: string; site_id: string; asset_id: string; tag_out_reason: string; performed_by: string; expected_return_date?: string;
}) {
  return postJson<EventIngestResponse>("/events/tag-out", body);
}

export function postInspectionComplete(body: {
  source_system: string; site_id: string; asset_id: string; inspection_type: string;
  result: "passed" | "failed" | "conditional";
  findings?: string; performed_by: string; document_id?: string; confidence?: number;
}) {
  return postJson<EventIngestResponse>("/events/inspection-complete", body);
}

export function postAlarm(body: {
  source_system: string; site_id: string; asset_id: string; alarm_id: string; alarm_tag: string; alarm_description: string; severity: "critical" | "high" | "medium" | "low"; acknowledged_by: string;
}) {
  return postJson<EventIngestResponse>("/events/alarm", body);
}

export function postShiftHandover(body: {
  source_system: string; site_id: string; outgoing_shift_lead_id: string; incoming_shift_lead_id: string; handover_time: string;
}) {
  return postJson<EventIngestResponse>("/events/shift-handover", body);
}

/** Flow A trigger — mirrors backend WorkOrderEvent. The brief goes to `assigned_technician_id`. */
export function postWorkOrder(body: {
  source_system: string; site_id: string; work_order_id: string; asset_id: string; failure_code: string;
  description: string; assigned_technician_id: string; priority?: "critical" | "high" | "normal" | "low";
}) {
  return postJson<EventIngestResponse>("/events/work-order", body);
}

/** Flow B trigger — mirrors backend PTWEvent. The PTW brief goes to `issuing_engineer_id` and waits for a
 *  reliability countersignature. */
export function postPtw(body: {
  source_system: string; site_id: string; ptw_id: string; work_area: string; asset_ids: string[];
  ptw_type: "isolation" | "hot_work" | "confined_space" | "high_pressure_line"; issuing_engineer_id: string;
}) {
  return postJson<EventIngestResponse>("/events/ptw", body);
}

/** `status: "duplicate"`: this flag was filed before, by a send whose answer never arrived. */
export type RaisedFlag = { status: string; item_id: string; asset_id: string; briefs_frozen: number; stream_entry_id: string | null };

export function postDeviationFlag(body: {
  asset_id: string;
  description: string;
  affected_topology_path?: string;
  /** Made by the sender: the same flag sent again is filed once. */
  flag_id?: string;
  flagged_at?: string;
}) {
  return postJson<RaisedFlag>("/events/deviation-flag", body);
}

/** The photo of a flag the signed-in user raised, already shrunk (lib/photo.ts). */
export function postDeviationPhoto(itemId: string, photo: Blob) {
  const form = new FormData();
  form.append("file", photo, "photo.jpg");
  return postUpload<{ status: string; item_id: string }>(
    `/events/deviation-flag/${encodeURIComponent(itemId)}/photo`, "/elicitation/upload-link", form,
  );
}

/** A link to a review item's photo that lasts an hour. */
export async function getItemPhoto(itemId: string): Promise<string> {
  const { signed_url } = await getJson<{ signed_url: string }>(`/governance/quarantine/${encodeURIComponent(itemId)}/photo`);
  // Becomes the address of an image and a link: only ever http(s).
  if (!/^https?:\/\//i.test(signed_url)) throw new Error("The photo could not be opened.");
  return signed_url;
}

export function resolveDeviationFlag(
  flagId: string,
  // Mirrors backend DeviationFlagResolveRequest (models/event.py)
  body: { resolution: "promoted" | "disputed"; moc_warranted?: boolean; notes?: string },
) {
  return postJson<{ status: string }>(`/events/deviation-flag/${encodeURIComponent(flagId)}/resolve`, body);
}

export function setPlantState(body: {
  site_id: string;
  state: PlantOperatingState;
  expires_at?: string;
}) {
  return postJson<PlantState>("/events/plant-state", body);
}

export async function getPlantState(siteId: string): Promise<Fetched<PlantState | null>> {
  const data = await getJson<PlantState>(`/events/plant-state/${encodeURIComponent(siteId)}`);
  return { data, source: "live" };
}

export async function getEvent(eventId: string): Promise<Fetched<OperationalEvent | null>> {
  const data = await getJson<OperationalEvent>(`/events/${encodeURIComponent(eventId)}`);
  return { data, source: "live" };
}

export function ackEvent(eventId: string, body: { user_id: string; role: string; signature?: string; notes?: string }) {
  return postJson<{ status: string }>(`/events/${encodeURIComponent(eventId)}/ack`, body);
}

// Listing briefs records the pushes it delivers, so the Briefs page holds a newer count than the
// rail's pill; it broadcasts the count under this event name and the pill listens.
export const GOVERNOR_UPDATED = "kairos:governor-updated";

export async function getGovernorState(): Promise<Fetched<GovernorEventState | null>> {
  const data = await getJson<GovernorEventState>(`/briefs/governor/status`);
  return { data, source: "live" };
}

// --- Documents: additional endpoints ---
// Backend groups P&ID elements into category arrays (equipment_nodes, isolation_valves,
// isolation_boundaries, instrumentation_loops) with no explicit edges. Flatten into the
// flat {nodes, edges} the viewer expects; synthesise edges from boundary→isolation refs.
const EQUIP_TYPE_MAP: Record<string, string> = { pump: "Pump", vessel: "Vessel" };

export interface OtConnector {
  name: string;
  protocol: string;
  status: "active" | "not_configured" | "registered" | string;
  config_var: string;
  configured: boolean;
  detail: string;
}

export interface OtConnectorRegistry {
  connectors: OtConnector[];
  active_count: number;
  serving_historian: { mock: boolean; note: string };
}

/** Layer 5 historian connector registry. Throws on 503 — an unreachable connector service is not
 *  an empty registry. */
/** True for a read the API refused on role. A server-rendered page for a role-gated route renders
 *  nothing on this: the app shell is already redirecting that role away, so an error screen would
 *  only flash before the redirect. */
export function isForbidden(e: unknown): boolean {
  return errorStatus(e) === 403;
}

/** True for a read of a record that does not exist — render the not-found page, not the error screen. */
export function isNotFound(e: unknown): boolean {
  return errorStatus(e) === 404;
}

/** Reviewer decision on a document held by the OCR gate. Release re-runs extraction; reject closes the
 *  job. Both are reliability/admin and write an audit row. */
export function releaseHeldDocument(documentId: string, note?: string): Promise<{ status: string; job_id: string }> {
  return postJson(`/documents/${encodeURIComponent(documentId)}/ocr-review/release`, { note: note || null });
}

/** Send a form's fields to the review queue (engineer/reliability/admin). Deterministic server-side, no
 *  model call. `no_fields` and `no_text` are honest outcomes, not errors; a repeat is HTTP 409. */
export function extractFormFields(documentId: string): Promise<{ status: "quarantined" | "no_fields" | "no_text"; fields: number }> {
  return postJson(`/documents/${encodeURIComponent(documentId)}/extract-form`, {});
}

export function rejectHeldDocument(documentId: string, note?: string): Promise<{ status: string }> {
  return postJson(`/documents/${encodeURIComponent(documentId)}/ocr-review/reject`, { note: note || null });
}

export async function getOtConnectors(): Promise<Fetched<OtConnectorRegistry>> {
  const data = await getJson<OtConnectorRegistry>("/health/connectors", 8000);
  return { data, source: "live" };
}

// --- Governance reports, document extraction/export, asset hierarchy & scoped search ---

export async function getConflictDetail(conflictId: string): Promise<Fetched<Conflict>> {
  const raw = await getJson<{ conflict: Conflict; still_stated?: StillStated | null; both_can_stand?: boolean }>(`/governance/conflicts/${encodeURIComponent(conflictId)}`, 8000);
  return { data: { ...raw.conflict, still_stated: raw.still_stated, both_can_stand: raw.both_can_stand }, source: "live" };
}

export interface DriftItem {
  compound_event_id: string;
  drift_minutes: number;
  tolerance_minutes?: number;
  reason: string;
  sources: string[];
  canonical_timestamp?: string | null;
  canonical_source?: string | null;
  /** The asset the correlated events concern, and their event types. */
  asset_id?: string | null;
  event_types?: string[];
  /** `reported_only`, or `flagged_at_ingest` when TIMESTAMP_DRIFT_ENFORCE is on. */
  action?: string;
}

export interface TimestampDriftReport {
  compound_events_checked: number;
  drift_detected_count: number;
  tolerance_minutes: number;
  enforcement: string;
  items: DriftItem[];
}

export async function getTimestampDrift(): Promise<Fetched<TimestampDriftReport>> {
  // One alignment query per compound event — slower than a plain read.
  const data = await getJson<TimestampDriftReport>("/governance/timestamp-drift", 15000);
  return { data, source: "live" };
}

export interface PushVolumeGate {
  window_days: number;
  ceiling_per_operator_per_hour: number;
  peak_per_operator_per_hour: number;
  breach_count: number;
  breaches: Array<{ recipient_user_id: string; recipient_name?: string | null; hour: string; count: number }>;
  /** Each operator's figures for the window, busiest first, at most 25. Peak and busiest hour count
   *  governed briefs only; `busiest_hour` is null for an operator who received only exempt briefs. */
  operators: Array<{ recipient_user_id: string; recipient_name?: string | null; briefs: number; exempt: number; peak_per_hour: number; busiest_hour: string | null }>;
  operator_count: number;
  briefs_delivered: number;
  /** Permit and critical briefs: never governed, never counted against the ceiling. */
  exempt_briefs: number;
  within_eemua_norms: boolean;
  current_phase: number;
  enforcement: string;
}

export async function getPushVolumeGate(days: number): Promise<Fetched<PushVolumeGate>> {
  const data = await getJson<PushVolumeGate>(`/governance/push-volume-gate?days=${days}`, 8000);
  // A backend from before the per-operator figures sends neither field.
  return { data: { ...data, operators: data.operators ?? [], operator_count: data.operator_count ?? 0 }, source: "live" };
}

export interface ExtractedEntity {
  entity_type: string;
  value: string;
  confidence: number;
  linked_asset_id?: string | null;
  requires_review: boolean;
}

export interface DocumentExtraction {
  document_id: string;
  extraction_model: string;
  entities: ExtractedEntity[];
  graph_edges_created: number;
  review_items: Array<{ item_id: string; content: string; review_status: string; submitted_at: string }>;
  extraction_path: string;
  handwriting_suspect: boolean;
  /** Names and tags are read from the opening part of a long document. Null when no text is indexed. */
  characters_read?: number | null;
  characters_total?: number | null;
  /** The model did not answer, so the limits in this document were not read. The same file sent again retries. */
  limits_unread?: boolean;
  /** Parts of the file that were seen and not read, such as pictures beside the text. */
  not_read?: string | null;
}

export async function getDocumentExtraction(documentId: string): Promise<Fetched<DocumentExtraction>> {
  const data = await getJson<DocumentExtraction>(`/documents/${encodeURIComponent(documentId)}/extraction`, 8000);
  return { data, source: "live" };
}

export interface RedactedExport {
  document_id: string;
  document_type: string | null;
  redacted_text: string;
  pii_found: boolean;
  pii_counts: Record<string, number>;
  pii_span_count: number;
  note: string;
}

/** Bare value, so it throws on failure. Long timeout: a document never linked to the graph
 *  falls back to live NER on the backend, which can take up to two minutes. */
export async function getRedactedDocument(documentId: string): Promise<RedactedExport> {
  // A POST: each export writes an audit row and may run NER, which a GET must never do.
  return postJson<RedactedExport>(`/documents/${encodeURIComponent(documentId)}/redacted`, {}, 150000);
}

export interface HierarchyAsset {
  asset_id: string;
  name?: string;
  equipment_class?: string;
}

export interface AssetHierarchy {
  asset: HierarchyAsset;
  ancestors: HierarchyAsset[];
  children: HierarchyAsset[];
}

export async function getAssetHierarchy(assetId: string): Promise<Fetched<AssetHierarchy>> {
  const data = await getJson<AssetHierarchy>(`/assets/${encodeURIComponent(assetId)}/hierarchy`, 8000);
  return { data, source: "live" };
}

export interface AssetSearchHit {
  document_id: string;
  document_type: string;
  title: string;
  snippet?: string;
  authority_level: AuthorityLevel;
  relevance_score?: number;
}

/** Bare value, so it throws on failure. */
export async function searchAsset(
  assetId: string,
  q: string,
): Promise<{ results: AssetSearchHit[]; pending_moc: CopilotAnswer["pending_moc"] }> {
  const qs = new URLSearchParams({ q, limit: "10" });
  const data = await getJson<{ results: AssetSearchHit[]; pending_moc?: CopilotAnswer["pending_moc"] }>(
    `/search/assets/${encodeURIComponent(assetId)}?${qs}`, 12000,
  );
  // pending_moc was dropped, so an old SOP value and the bulletin replacing it sat side by side.
  return { results: data.results ?? [], pending_moc: data.pending_moc ?? [] };
}

export async function getDocumentTopology(documentId: string): Promise<Fetched<TopologyGraph | null>> {
  const raw = await getJson<{
    document_id: string;
    verification_status?: string;
    extracted_at?: string;
    topology_source?: string;
    elements?: Record<string, { verification_status?: string; element_group?: string }>;
    elements_total?: number;
    elements_verified?: number;
    elements_disputed?: number;
    safety_critical_total?: number;
    safety_critical_verified?: number;
    canonical_ready?: boolean;
    topology?: {
      equipment_nodes?: Array<Record<string, unknown>>;
      isolation_valves?: Array<Record<string, unknown>>;
      isolation_boundaries?: Array<Record<string, unknown>>;
      instrumentation_loops?: Array<Record<string, unknown>>;
    };
  }>(`/documents/${encodeURIComponent(documentId)}/topology`);

  // Per-element verification, keyed by element id. Every node used to be stamped with one
  // document-level string, so the per-node colour coding was decorative — a reviewer could
  // confirm an element and nothing on screen changed.
  const elements = raw.elements ?? {};
  const statusOf = (id: string): TopologyNode["verification_status"] => {
    const s = elements[id]?.verification_status;
    return s === "verified" || s === "disputed" ? s : "unverified";
  };
  const t = raw.topology ?? {};
  const nodes: TopologyNode[] = [];
  const tagToId = new Map<string, string>(); // tag / boundary_id / loop_id → node_id

  for (const e of t.equipment_nodes ?? []) {
    const id = String(e.id);
    const tag = String(e.tag ?? id);
    tagToId.set(tag, id);
    nodes.push({ node_id: id, node_type: EQUIP_TYPE_MAP[String(e.equipment_class)] ?? "Equipment", label: tag, verification_status: statusOf(id), properties: e });
  }
  for (const v of t.isolation_valves ?? []) {
    const id = String(v.id);
    const tag = String(v.tag ?? id);
    tagToId.set(tag, id);
    nodes.push({ node_id: id, node_type: "Valve", label: tag, verification_status: statusOf(id), properties: v });
  }
  for (const l of t.instrumentation_loops ?? []) {
    const id = String(l.id);
    const label = String(l.loop_id ?? id);
    tagToId.set(label, id);
    nodes.push({ node_id: id, node_type: "Instrument", label, verification_status: statusOf(id), properties: l });
  }
  const edges: TopologyEdge[] = [];
  for (const b of t.isolation_boundaries ?? []) {
    const id = String(b.id);
    nodes.push({ node_id: id, node_type: "Boundary", label: String(b.boundary_id ?? id), verification_status: statusOf(id), properties: b });
    const refs = [...((b.primary_isolations as string[]) ?? []), ...((b.bleed_vents as string[]) ?? [])];
    for (const tag of refs) {
      const targetId = tagToId.get(tag);
      if (targetId) edges.push({ edge_id: `${id}-${targetId}`, source_id: id, target_id: targetId, edge_type: "isolation", label: "isolates" });
    }
  }

  const data: TopologyGraph = {
    document_id: raw.document_id,
    nodes,
    edges,
    generated_at: raw.extracted_at ?? new Date().toISOString(),
    // Carried through so the page can say so when the vision model was unreachable and
    // the pipeline fell back to the demo fixture. The backend already records this;
    // nothing consumed it, so fixture topology rendered as if it were extracted.
    topology_source: raw.topology_source === "vision_model" ? "vision_model" : "demo_fixture",
    verification_status:
      raw.verification_status === "verified" || raw.verification_status === "partially_verified"
        ? raw.verification_status
        : "unverified",
    elements_total: raw.elements_total ?? 0,
    elements_verified: raw.elements_verified ?? 0,
    elements_disputed: raw.elements_disputed ?? 0,
    safety_critical_total: raw.safety_critical_total ?? 0,
    safety_critical_verified: raw.safety_critical_verified ?? 0,
    canonical_ready: raw.canonical_ready ?? false,
  };
  return { data, source: "live" };
}

/**
 * Element-by-element engineer verification of extracted P&ID topology. Confirming an element
 * promotes the edge the ingestion pipeline already wrote from `unverified` to `verified`;
 * topology is not canonical until every safety-critical element is confirmed.
 */
export function verifyTopologyElements(
  documentId: string,
  decisions: { element_id: string; decision: "confirmed" | "rejected"; note?: string }[],
) {
  return postJson<{
    verification_status: "unverified" | "partially_verified" | "verified";
    elements_total: number;
    elements_verified: number;
    elements_disputed: number;
    safety_critical_total: number;
    safety_critical_verified: number;
    canonical_ready: boolean;
    applied: string[];
    unknown_elements: string[];
  }>(`/documents/${encodeURIComponent(documentId)}/topology/verify`, { decisions });
}

/** Supersede takes the id of a replacement that is **already in the vault** — ingest it first
 *  (`ingestDocument`). It used to post the file itself, which the endpoint never accepted, so
 *  every supersede from the UI failed. */
export function supersedeDocument(documentId: string, newDocumentId: string) {
  return postJson<SupersedeResponse>(`/documents/${encodeURIComponent(documentId)}/supersede`, { new_document_id: newDocumentId });
}

/** A document of authority 1 to 3 is not superseded on the first call: the backend answers HTTP 202
 *  with `pending_moc_approval` and a MoC id, and applies the supersede only when the same request is
 *  repeated after that MoC is approved. Callers must branch on `status`, never treat 2xx as done. */
export interface SupersedeResponse {
  status: "superseded" | "pending_moc_approval";
  old_document_id: string;
  new_document_id: string;
  moc_required: boolean;
  moc_id: string | null;
  message?: string;
}

// The live payload names the stage `pipeline_stage` and uses the worker's own vocabulary
// (`ocr_running`, `ner_running`, `pid_topology_queued`); the UI shape is `stage` over
// `DocumentPipelineStage`. Adapt here — same pattern as audit-log/topology. Without this the
// cast silently yields `stage: undefined`, which renders every row "pending" on a document that
// completed AND re-arms the poll forever, since `undefined` never equals "complete".
type RawDocumentStatus = {
  document_id: string;
  pipeline_stage?: string;
  updated_at: string;
  error?: string | null;
};

// Worker stage -> UI stage. Unlisted values pass through, so a stage added backend-side shows up
// as itself rather than vanishing. `pid_topology_queued` is a P&ID-only detour that happens
// during graph linking, so it maps there.
const PIPELINE_STAGE_ALIASES: Record<string, DocumentPipelineStage> = {
  ocr_running: "ocr",
  ner_running: "ner",
  pid_topology_queued: "graph_linking",
};

export async function getDocumentStatus(documentId: string): Promise<Fetched<DocumentStatus | null>> {
  const raw = await getJson<RawDocumentStatus>(`/documents/${encodeURIComponent(documentId)}/status`);
  const stage = raw.pipeline_stage ?? "queued";
  const data: DocumentStatus = {
    document_id: raw.document_id,
    stage: PIPELINE_STAGE_ALIASES[stage] ?? (stage as DocumentPipelineStage),
    updated_at: raw.updated_at,
    details: raw.error ?? null,
  };
  return { data, source: "live" };
}

// --- Audit log ---
export async function getAuditLog(params: {
  entity_type?: string;
  entity_id?: string;
  limit?: number;
  offset?: number;
}): Promise<Fetched<AuditLogResponse>> {
  const qs = new URLSearchParams();
  if (params.entity_type) qs.set("entity_type", params.entity_type);
  if (params.entity_id) qs.set("entity_id", params.entity_id);
  if (params.limit) qs.set("limit", String(params.limit));
  if (params.offset) qs.set("offset", String(params.offset));
  // Live payload uses numeric `id` + `details`; the UI shape is `log_id` +
  // `metadata`. Adapt here (same pattern as blast-radius/topology) so every
  // consumer keeps a stable, unique key.
  type RawAuditEntry = AuditLogEntry & { id?: number; details?: Record<string, unknown> | null };
  const raw = await getJson<{ items: RawAuditEntry[]; total: number }>(`/audit-log/?${qs}`);
  const items = raw.items.map((it, i) => ({
    ...it,
    log_id: it.log_id ?? String(it.id ?? i),
    metadata: it.metadata ?? it.details ?? null,
  }));
  return { data: { items, total: raw.total }, source: "live" };
}

/** Entries per entity type over the whole visible log (under the entity id filter), for the type tabs. */
export async function getAuditSummary(entityId?: string): Promise<Fetched<{ total: number; by_entity_type: Record<string, number> }>> {
  const qs = entityId ? `?${new URLSearchParams({ entity_id: entityId })}` : "";
  return { data: await getJson(`/audit-log/summary${qs}`, 8000), source: "live" };
}

export interface AuditExport {
  items: Array<Record<string, unknown>>;
  total: number;
  exported: number;
  truncated: boolean;
  pii_counts: Record<string, number>;
  note: string;
}

/** Every matching entry (up to the server's cap) with personal identifiers masked. A POST: the
 *  export is recorded in the audit log. */
export function exportAuditLog(filters: { entity_type?: string; entity_id?: string }): Promise<AuditExport> {
  return postJson<AuditExport>("/audit-log/export", filters, 30_000);
}

// --- Health ---
// Backend /health/detailed returns { status, checks: { neo4j: "ok"|"error: …", … } }.
// Adapt to the UI's { overall, services[] } shape here (same adapter pattern as blast-radius).
const _SERVICE_LABELS: Record<string, string> = {
  neo4j: "Neo4j",
  qdrant: "Qdrant",
  elasticsearch: "Elasticsearch",
  redis: "Redis",
  temporal: "Temporal",
  database: "Database",
  opa: "OPA policy",
};

export async function getHealthDetailed(): Promise<Fetched<HealthDetailed | null>> {
  const raw = await getJson<{
    status: string;
    checks: Record<string, string>;
    phase?: number;
    phase_enforced?: { synthesis: boolean; proactive_delivery: boolean };
    // A down store is a 503 carrying the checks, not a failure to throw away. 8 s: the backend's
    // own store checks take up to 5 s, so the read default aborted a slow-but-alive answer.
  }>("/health/detailed", 8000, false, [503]);
  // A 503 from something else in the path (a proxy with the API down) has no checks: not "healthy".
  if (!raw.checks) throw apiError(503, "The health checks did not answer");
  const services: ServiceHealth[] = Object.entries(raw.checks).map(([name, state]) => ({
    name: _SERVICE_LABELS[name] ?? name,
    status: state === "ok" ? "healthy" : "down",
    details: state === "ok" ? null : state,
  }));
  // The API itself answered, so it's up — surface it as the first service.
  services.unshift({ name: "FastAPI", status: "healthy", details: null });
  const anyDown = services.some((s) => s.status !== "healthy");
  return {
    data: {
      overall: anyDown ? "degraded" : "healthy",
      services,
      checked_at: new Date().toISOString(),
      phase: raw.phase,
      phase_enforced: raw.phase_enforced,
    },
    source: "live",
  };
}

/**
 * Instrumentation coverage for an asset (Layer 5), derived from engineer-verified P&ID topology.
 *
 * This used to request `/ot/coverage/{id}` — a route that exists on the Go connector (:8090), not
 * on the API this client talks to, so every call 404'd and the indicator never rendered. The Go
 * handler it pointed at returned hardcoded `VIBE`/`TEMP` tags for every asset anyway.
 */
export async function getOtCoverage(assetId: string): Promise<Fetched<OtCoverage | null>> {
  const data = await getJson<OtCoverage>(`/assets/${encodeURIComponent(assetId)}/ot-coverage`);
  return { data, source: "live" };
}

// --- MDM: confirm a provisional asset identity (Task 20c) ---
// Deterministic human confirmation — never AI-inferred. Sets identity_confirmed_by
// server-side; the asset becomes canonical and linkable.
export function confirmAssetIdentity(body: {
  asset_id: string;
  tag_number: string;
  name: string;
  equipment_class: string;
  criticality: "safety_critical" | "critical" | "non_critical";
  site_id: string;
  facility_id: string;
  confirmed_by_user_id: string;
}) {
  return postJson<{ asset_id: string; tag_number: string; status: "created"; tag_taken?: string[]; looks_like?: string[] }>("/assets/", body);
}

// --- Identity confirmation queues (Layer 1) ---
export interface ProvisionalAsset {
  asset_id: string;
  tag_number: string;
  name: string;
  equipment_class: string;
  criticality: "safety_critical" | "critical" | "non_critical";
  site_id: string;
  facility_id: string;
  eam_source: string;
}

export interface AliasCandidate {
  alias: string;
  canonical_asset_id: string;
  confidence: number;
  alias_source: string;
}

export async function getProvisionalAssets(): Promise<Fetched<ProvisionalAsset[]>> {
  const data = await getJson<{ items: ProvisionalAsset[] }>("/assets/provisional");
  return { data: data.items ?? [], source: "live" };
}

export async function getAliasCandidates(): Promise<Fetched<AliasCandidate[]>> {
  const data = await getJson<{ items: AliasCandidate[] }>("/assets/aliases/pending");
  return { data: data.items ?? [], source: "live" };
}

export function confirmAlias(assetId: string, alias: string) {
  return postJson<{ status: string }>(
    `/assets/${encodeURIComponent(assetId)}/aliases/${encodeURIComponent(alias)}/confirm`,
    {},
  );
}

export function rejectAlias(assetId: string, alias: string) {
  return postJson<{ status: string }>(
    `/assets/${encodeURIComponent(assetId)}/aliases/${encodeURIComponent(alias)}/reject`,
    {},
  );
}

// --- Golden-record bulk import (Layer 1) — mirrors backend AssetImportRow / bulk_import_assets ---
export interface AssetImportRow {
  asset_id?: string;
  tag_number: string;
  name: string;
  equipment_class: string;
  criticality: "safety_critical" | "critical" | "non_critical";
  site_id: string;
  facility_id: string;
  parent_asset_id?: string;
  eam_source?: string;
}

type ImportRowRef = { row?: number; asset_id?: string; error?: string; site_id?: string };

export interface AssetBulkImportResult {
  submitted: number;
  created: number;
  created_asset_ids: string[];
  already_present: ImportRowRef[];
  duplicate_in_payload: ImportRowRef[];
  site_forbidden: ImportRowRef[];
  failed: ImportRowRef[];
  /** Stored, and a person has something to look at. */
  parents_missing?: { row: number; asset_id: string; parent_asset_id: string }[];
  tag_taken?: { row: number; asset_id: string; tag: string }[];
  looks_like?: { row: number; asset_id: string; like: string[] }[];
}

/** Partial success is the contract: every row that did not land comes back with its reason. */
export function bulkImportAssets(assets: AssetImportRow[]) {
  return postJson<AssetBulkImportResult>("/assets/bulk", { assets }, 60_000);
}

// --- Document ingest (multipart) ---
export function ingestDocument(formData: FormData) {
  return postUpload<DocumentIngestResponse>("/documents/ingest", "/documents/upload-link", formData);
}

export interface DocumentIngestResponse {
  status: "accepted" | "duplicate";
  document_id: string;
  sha256: string;
  message: string;
  job_id?: string;
  vault_path?: string;
  workflow?: string;
  /** Level stored, level the uploader asked for, and whether the two differ (levels 1 to 3 are
   *  capped to 4 unless the role is admin or reliability). Absent on a duplicate. */
  authority_level?: number;
  authority_requested?: number;
  authority_capped?: boolean;
}

// --- Events: list ---

type EventFilters = { event_type?: string; priority?: string; q?: string };

function eventFilterParams(params?: EventFilters): URLSearchParams {
  const qs = new URLSearchParams();
  if (params?.event_type) qs.set("event_type", params.event_type);
  if (params?.priority) qs.set("priority", params.priority);
  if (params?.q) qs.set("q", params.q);
  return qs;
}

export async function getEvents(params?: EventFilters & { limit?: number; offset?: number; occurred_after?: string }): Promise<Fetched<EventsResponse>> {
  const qs = eventFilterParams(params);
  if (params?.limit) qs.set("limit", String(params.limit));
  if (params?.offset) qs.set("offset", String(params.offset));
  if (params?.occurred_after) qs.set("occurred_after", params.occurred_after);
  const data = await getJson<EventsResponse>(`/events/?${qs}`);
  // An empty list from a successful call is a VALID live state — no events match the
  // filter. This used to swap in fixtures on empty, which is worse than the catch-branch
  // fallbacks: it fabricated data on a *successful* request. Same defect the briefs
  // fetcher had. The page renders its own empty state.
  return { data, source: "live" };
}

/** Counts for the feed's filter tabs and its daily chart, over every event the caller can see. */
export async function getEventSummary(params?: EventFilters): Promise<Fetched<EventSummary>> {
  const qs = eventFilterParams(params);
  // Days are the viewer's calendar days: a UTC day split an evening's events across two bars.
  qs.set("tz_offset", String(-new Date().getTimezoneOffset()));
  const data = await getJson<EventSummary>(`/events/summary?${qs}`);
  return { data, source: "live" };
}

/** Every event of one type, page by page (the list caps a page at 200). The non-conformance queue
 *  read the latest 50 events of any type and so missed most failed inspections. */
export async function getAllEvents(eventType: string, maxPages = 10): Promise<Fetched<EventsResponse>> {
  const items: OperationalEvent[] = [];
  let total = 0;
  for (let page = 0; page < maxPages; page++) {
    const { data } = await getEvents({ event_type: eventType, limit: 200, offset: page * 200 });
    items.push(...data.items);
    total = data.total;
    if (data.items.length < 200 || items.length >= total) break;
  }
  return { data: { items, total, limit: items.length, offset: 0 }, source: "live" };
}

// --- Asset detail (composes /assets/{id} + /aliases + /knowledge) ---
export interface AssetDetailView {
  asset_id: string;
  name: string;
  equipment_class: string;
  criticalityLabel: string;
  criticalityTone: "danger" | "caution" | "neutral";
  parent: string | null;
  open_work_orders: number | null;
  compliance_gaps: number | null;
  last_inspection: string | null;
  /** `null`: the lookup failed, which is not the same as none recorded. */
  aliases: string[] | null;
  knowledge: KnowledgeEdge[] | null;
}

function normVerification(v: unknown): KnowledgeEdge["verification"] {
  return v === "verified" || v === "disputed" ? v : "unverified";
}

/** Best-effort claim text from a raw graph fact (target has no single claim field). */
function factClaim(target: Record<string, unknown>, edge: Record<string, unknown>): string {
  const t = target;
  return (
    (t.requirement_text as string) ||
    (t.claim as string) ||
    (t.name as string) ||
    (t.title as string) ||
    (edge.parameter as string) ||
    (t.document_id as string) ||
    "Knowledge edge"
  );
}

export async function getAssetDetail(id: string): Promise<Fetched<AssetDetailView | null>> {
  // A missing id is a not-found page, not "Could not load the asset registry" with a Retry that
  // cannot succeed. The API resolves a confirmed alias, so ask it first and use the canonical id.
  const detail = await getJson<AssetDetail>(`/assets/${encodeURIComponent(id)}`).catch((e) => {
    if (isNotFound(e)) return null;
    throw e;
  });
  if (!detail) return { data: null, source: "live" };
  id = detail.asset_id;
  const [aliases, knowledge] = await Promise.all([
    // A failed side lookup must not read as "no knowledge": null, and the page says it failed.
    getJson<AssetAlias[]>(`/assets/${encodeURIComponent(id)}/aliases`).catch(() => null),
    getJson<AssetKnowledgeResponse>(`/assets/${encodeURIComponent(id)}/knowledge`).catch(() => null),
  ]);
  const crit = criticalityMeta(detail.criticality);
  const view: AssetDetailView = {
    asset_id: detail.asset_id,
    name: detail.name,
    equipment_class: detail.equipment_class,
    criticalityLabel: crit.label,
    criticalityTone: crit.tone,
    parent: detail.parent_asset_id ?? null,
    open_work_orders: detail.open_work_orders_count ?? null,
    compliance_gaps: detail.compliance_gap_count ?? null,
    last_inspection: detail.last_inspection_date ?? null,
    aliases: aliases && aliases.map((a) => a.alias),
    knowledge: knowledge && (knowledge.facts ?? []).map((f) => ({
      claim: factClaim(f.target, f.edge),
      relationshipLabel: label(String(f.edge.relationship_type ?? "").toLowerCase()),
      authority_level: ((f.edge.authority_level as AuthorityLevel) ?? 5),
      verification: normVerification(f.edge.verification_status),
      source_doc: (f.edge.document_id as string) ?? "—",
      relationship: String(f.edge.relationship_type ?? ""),
      limit: f.edge.value ? { value: String(f.edge.value), restated: f.edge.restated === true, differs: f.edge.differs === true } : undefined,
    })),
  };
  return { data: view, source: "live" };
}

// --- Knowledge graph (GET /assets/{id}/graph?as_of=) -------------------------------------------
// The asset and its surroundings two hops out: hierarchy, documents, the people and organisations they
// mention, the other assets they cover, and the latest events. The server builds nodes and edges.

const LABEL_ACRONYMS: Record<string, string> = { oem: "OEM", pid: "P&ID", ptw: "PTW", sop: "SOP", moc: "MoC", rca: "RCA", eam: "EAM", sb: "SB" };

/** Document nodes arrive named by their vault filename (`oem_manual_eq1xx_seal.pdf`).
 *  Show a title instead: drop the extension, space the words, restore acronyms.
 *  Identifiers without a separator (EQ-101, ASSET-7) pass through untouched. */
export function readableNodeLabel(raw: string): string {
  if (!/[_]|\.[a-z0-9]{2,4}$/i.test(raw)) return raw;
  const words = raw.replace(/\.[a-z0-9]{2,4}$/i, "").split(/[_\s]+/).filter(Boolean);
  const out = words.map((w) => LABEL_ACRONYMS[w.toLowerCase()] ?? w).join(" ");
  return out.charAt(0).toUpperCase() + out.slice(1);
}

interface AssetGraphResponse {
  asset_id: string;
  requested_id?: string;
  as_of: string;
  nodes: GraphNodeData[];
  edges: GraphEdgeData[];
  excluded_test_documents?: number;
}

export async function getKnowledgeGraph(
  assetId: string,
  asOf?: string
): Promise<Fetched<KnowledgeGraphData>> {
  const qs = asOf ? `?as_of=${encodeURIComponent(asOf)}` : "";
  const raw = await getJson<AssetGraphResponse>(`/assets/${encodeURIComponent(assetId)}/graph${qs}`, 8000);
  return {
    data: {
      asset_id: raw.asset_id,
      requested_id: raw.requested_id ?? assetId,
      as_of: raw.as_of,
      nodes: raw.nodes.map((n) => ({
        ...n,
        // An event reads as it does everywhere else: the server's own wording was "Ptw generated".
        label: n.kind === "Document" ? readableNodeLabel(n.label)
          : n.kind === "Event" && typeof n.properties.event_type === "string" ? label(n.properties.event_type)
          : n.label,
      })),
      edges: raw.edges,
      excluded_test_documents: raw.excluded_test_documents ?? 0,
    },
    source: "live",
  };
}

// --- Cross-site failure patterns (GET /assets/cross-site-patterns) ---
/** Failure families that repeat on one equipment class across sites. Read-only and model-free
 *  server-side; the server already orders shared patterns ahead of advisories. */
export async function getCrossSitePatterns(): Promise<Fetched<CrossSitePatterns>> {
  const data = await getJson<CrossSitePatterns>("/assets/cross-site-patterns", 8000);
  return {
    data: {
      patterns: data.patterns ?? [],
      sites: data.sites ?? [],
      // The page names each site from this map; dropping it here showed raw ids.
      site_names: data.site_names ?? {},
      window_days: data.window_days,
      min_events: data.min_events,
      truncated: Boolean(data.truncated),
    },
    source: "live",
  };
}

// --- Knowledge coverage (GET /assets/coverage) ---
/** Per-asset coverage for the heatmap. Read-only and model-free server-side, so this is cheap to
 *  refresh — no provider quota is spent. Sorted weakest-first: the point of the page is the gaps,
 *  so the thinnest coverage should be the first thing on screen, not buried alphabetically. */
export async function getAssetCoverage(): Promise<Fetched<{ items: AssetCoverage[]; excluded_test_assets: number }>> {
  const data = await getJson<{ items: AssetCoverage[]; excluded_test_assets?: number }>("/assets/coverage", 8000);
  const items = [...(data.items ?? [])].sort(
    (a, b) => a.documents - b.documents || a.authoritative_facts - b.authoritative_facts || a.facts - b.facts || a.asset_id.localeCompare(b.asset_id),
  );
  return { data: { items, excluded_test_assets: data.excluded_test_assets ?? 0 }, source: "live" };
}
