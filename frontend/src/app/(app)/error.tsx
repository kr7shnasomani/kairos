"use client";

import { useEffect, useRef, useSyncExternalStore, useTransition } from "react";
import { useRouter } from "next/navigation";
import { RouteSkeleton } from "@/components/route-skeleton";
import { Button } from "@/components/ui";
import { accessTokenExpired, expireSession, loginUrl, refreshAccessToken, refreshedJustNow } from "@/lib/api";

const noSubscribe = () => () => {};
const RELOAD_GUARD = "kairos-error-reload";

function reloadedJustNow(): boolean {
  try {
    const at = Number(sessionStorage.getItem(RELOAD_GUARD) || 0);
    return Date.now() - at < 20_000;
  } catch {
    return false;
  }
}

/** A server page failed and a session refresh can fix it: the token has expired, or it was refreshed
 *  in the last minute (the shell refreshes before it renders the page, so by the time this boundary
 *  renders the token already looks valid, but the server rendered with the old cookie).
 *  Never twice within 20 s, so a page that fails for another reason shows its error instead of looping. */
function sessionRecoverable(): boolean {
  return !reloadedJustNow() && (accessTokenExpired() || refreshedJustNow());
}

function reloadOnce(): void {
  try { sessionStorage.setItem(RELOAD_GUARD, String(Date.now())); } catch { /* storage disabled */ }
  window.location.reload();
}

// Shared error boundary for all (app) routes. Next bubbles a render/fetch error here.
export default function Error({
  error,
  reset,
  retry,
}: {
  error: Error & { digest?: string };
  reset: () => void;
  /** Next 16: refetch the route, then reset. `reset` alone re-renders the payload that already failed. */
  retry?: () => void;
}) {
  // Read on the client only (null on the server and at hydration), so a recoverable expiry never
  // flashes the error and the server HTML still matches.
  const recoverable = useSyncExternalStore(noSubscribe, sessionRecoverable, () => null);
  const router = useRouter();
  const heading = useRef<HTMLHeadingElement>(null);
  const [retrying, startRetry] = useTransition();

  useEffect(() => {
    // Surface for debugging; no PII in these errors.
    console.error(error);
    // Production redacts server error messages, so a 401 cannot be read from `error`; the session's
    // state is the signal. A full reload, not router.refresh() + reset(): reset re-rendered from the
    // payload that had already failed, so the error came straight back (seen in the browser).
    if (!recoverable) return;
    if (!accessTokenExpired()) {
      reloadOnce();
      return;
    }
    void refreshAccessToken().then((ok) => {
      if (ok) {
        reloadOnce();
      } else {
        expireSession();
        router.replace(loginUrl(true)); // back to this page after signing in, with the "session expired" note
      }
    }).catch(() => {
      // Sign-in service unavailable: the session may still be good, so stay here with the retry.
    });
  }, [error, recoverable, router]);

  // Focus the message, so a keyboard or screen-reader user lands on it rather than on the page behind.
  useEffect(() => {
    if (recoverable === false) heading.current?.focus();
  }, [recoverable]);

  // A session refresh and reload are under way (or not yet decided): the page's skeleton, not a blank.
  if (recoverable !== false) return <RouteSkeleton />;

  return (
    <div className="mx-auto max-w-[1400px]">
      <div
        role="alert"
        className="max-w-3xl rounded-xl border border-[color-mix(in_srgb,var(--danger)_35%,var(--line))] bg-[color-mix(in_srgb,var(--danger)_8%,var(--surface))] p-6"
      >
        <h1 ref={heading} tabIndex={-1} className="text-title font-semibold text-danger outline-none">Something Went Wrong</h1>
        <p className="mt-1.5 text-body leading-relaxed text-muted">
          This screen failed to load. Retry, or open another screen from the menu.
        </p>
        <div className="mt-4">
          <Button variant="primary" disabled={retrying} aria-busy={retrying} onClick={() => startRetry(() => (retry ?? reset)())}>
            {retrying ? "Retrying" : "Retry"}
          </Button>
        </div>
      </div>
    </div>
  );
}
