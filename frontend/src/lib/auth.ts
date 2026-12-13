import { API_BASE, clearSession, expireSession, fetchWithSession, getToken, storeSession, wipeCaches } from "./api";
import type { User } from "./types";

// Real auth against POST /auth/login (Supabase-backed). Tokens live in localStorage;
// client-side writes attach the access token via api.ts. Server reads use dev-bypass.

interface LoginResponse {
  access_token: string;
  refresh_token: string;
  token_type: string;
  user_id: string;
}

export async function login(email: string, password: string): Promise<void> {
  let res: Response;
  try {
    res = await fetch(`${API_BASE}/auth/login`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify({ email, password }),
      // Bounded like every other call — a hung backend must not spin the sign-in button forever.
      signal: AbortSignal.timeout(8000),
    });
  } catch {
    throw new Error("Cannot reach the server. Check your connection and try again.");
  }
  if (!res.ok) {
    throw new Error(
      res.status === 401
        ? "Invalid email or password."
        : res.status === 429
          ? "Too many failed attempts. Try again in 15 minutes."
          : res.status === 503
            ? "Sign-in is unavailable right now. Try again shortly."
            : "Sign-in failed. Try again shortly.",
    );
  }
  const data = (await res.json()) as LoginResponse;
  // Saved pages are not keyed by user, so the last user's must be gone before this one can go offline.
  await wipeCaches();
  // A fresh sign-in is a clean slate for this tab. Signing in over a live session used to keep
  // the previous user's Copilot history and leave their session unrevoked; expireSession ends it
  // but keeps the offline queue, whose entries only replay for their own user (idb.ts).
  if (getToken()) expireSession();
  try { sessionStorage.clear(); } catch { /* storage disabled */ }
  storeSession(data.access_token, data.refresh_token);
  // The shell sends this user's offline writes once it loads; waiting for them here held the sign-in
  // button for 8 s per write when the server was slow.
}

let meRequest: { token: string; user: Promise<User | null> } | null = null;

/** The signed-in user, fetched once per access token. About twenty components each called
 *  /auth/me on mount, so one page load sent twenty requests and, at token expiry, twenty refreshes.
 *  A failed lookup is not kept, so the next caller retries. */
export function getMe(): Promise<User | null> {
  const token = getToken();
  if (!token) return Promise.resolve(null);
  if (meRequest?.token !== token) {
    const user = fetchMe();
    meRequest = { token, user };
    void user.then((u) => {
      if (!u && meRequest?.user === user) meRequest = null;
    });
  }
  return meRequest.user;
}

async function fetchMe(): Promise<User | null> {
  try {
    const res = await fetchWithSession("/auth/me", { method: "GET" });
    if (!res.ok) return null;
    return (await res.json()) as User;
  } catch {
    return null;
  }
}

export function logout(): Promise<void> {
  return clearSession();
}
