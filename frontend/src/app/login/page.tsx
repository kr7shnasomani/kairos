"use client";

import Image from "next/image";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useRef, useState } from "react";
import { ThemeToggle } from "@/components/theme-toggle";
import { getMe, login } from "@/lib/auth";
import { getToken, leaveTo, safeNext } from "@/lib/api";

import { Icon } from "@/components/icon";
import { Button, ButtonLink } from "@/components/ui";
import { roleHome } from "@/components/use-role";

// The one-click demo signs in as the read-only `demo` user. Both values are baked into the bundle,
// so they are public by design: they must only ever be that account's credentials. Unset = no button.
const DEMO_EMAIL = process.env.NEXT_PUBLIC_DEMO_EMAIL;
const DEMO_PASSWORD = process.env.NEXT_PUBLIC_DEMO_PASSWORD;
const DEMO_ENABLED = Boolean(DEMO_EMAIL && DEMO_PASSWORD);

export default function LoginPage() {
  // useSearchParams needs a Suspense boundary in a statically rendered route.
  return (
    <Suspense>
      <LoginForm />
    </Suspense>
  );
}

function LoginForm() {
  const params = useSearchParams();
  // Where to go back to after signing in, and whether the last session simply ran out.
  const next = safeNext(params.get("next"));
  const expired = params.get("expired") === "1";
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  // Which button started the sign-in, so "Signing in…" shows on the one that was pressed.
  const [busy, setBusy] = useState<"form" | "demo" | null>(null);
  const [signedIn, setSignedIn] = useState(false);
  const passwordRef = useRef<HTMLInputElement>(null);

  // Deliberately no "already signed in → skip to workspace" auto-redirect here: every visit to
  // /login shows the sign-in form, even with a valid stored token, because a leftover session
  // silently swapping the page mid-view is the wrong thing to happen while presenting. The page
  // does say so, with a way in. Read after mount: the server render has no token to see.
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- reading browser storage on mount is what effects are for
    setSignedIn(!!getToken());
  }, []);

  // Real login → POST /auth/login (Supabase). Stores tokens, then routes directly in.
  async function doLogin(em: string, pw: string, source: "form" | "demo") {
    if (busy) return;
    setError(null);
    setBusy(source);
    try {
      await login(em, pw);
      const user = await getMe();
      // A full load that replaces this entry: Back must not return to the sign-in form, nor to pages
      // still in memory from whoever used this tab before.
      // Back to the page the user was on; the shell still sends a role to its own home if that
      // page is not one it may open.
      leaveTo(next ?? (user ? roleHome(user.role) : "/overview"));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Sign-in failed.");
      setBusy(null);
      // The submit button was disabled while busy and dropped focus to <body>.
      passwordRef.current?.focus();
    }
  }

  function signIn(e: React.FormEvent) {
    e.preventDefault();
    void doLogin(email, password, "form");
  }

  // One-click demo → signs into the read-only demo account (never an admin credential).
  function tryDemo() {
    if (DEMO_EMAIL && DEMO_PASSWORD) void doLogin(DEMO_EMAIL, DEMO_PASSWORD, "demo");
  }

  return (
    // pt-20 keeps the card clear of the two corner controls on a short screen (they touched it).
    <main className="relative grid min-h-dvh place-items-center bg-canvas px-5 pb-10 pt-20">
      <Link href="/" aria-label="Back to landing page" className="absolute left-5 top-5 grid size-11 place-items-center border border-line bg-surface text-muted transition-colors hover:border-[color-mix(in_srgb,var(--accent)_45%,var(--line))] hover:text-ink focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent">
        <Icon name="caret-left" className="size-4" />
      </Link>
      <div className="absolute right-5 top-5">
        {/* Bordered like the back link opposite, so the corners match and the hover shows on the page. */}
        <ThemeToggle className="border border-line bg-surface" />
      </div>

      <div
        data-testid="login-workspace"
        className="grid w-full max-w-5xl overflow-hidden border border-line bg-surface lg:min-h-[620px] lg:grid-cols-[minmax(0,1fr)_minmax(360px,0.72fr)]"
      >
        {/* Permanently dark, like the nav rail and the landing's dark bands:
            `sidebar-scope` remaps the tokens, so this panel does not invert with the theme. */}
        <section
          data-testid="login-context"
          className="sidebar-scope relative hidden p-10 lg:flex lg:flex-col lg:justify-between"
        >
          <div>
            {/* A paragraph, not an h2: it came before the page's h1 in reading order. */}
            <p className="display max-w-lg text-display text-balance text-ink">
              Enter the workspace with the context your role needs.
            </p>
            <p className="mt-5 max-w-md text-body leading-relaxed text-muted text-pretty">
              Every answer carries its source document, its authority level and the date it was
              last verified. Sign-in decides where you land and what you can open.
            </p>
          </div>

          {/* Was a fake skeleton mock — grey placeholder bars say nothing. This says what
              each role actually gets, which is also what `routeAllowed` enforces. */}
          <div className="mesh stagger mt-10">
            {[
              { icon: "squares-four", title: "Reliability and admin", desc: "Plant overview: conflicts, quarantine backlog, overdue decisions." },
              { icon: "scales", title: "Engineers", desc: "Evidence and governance: trace any claim back to its document." },
              { icon: "waveform", title: "Field teams", desc: "Briefs and voice capture, sized for a phone at the asset." },
              { icon: "shield-check", title: "Compliance auditors", desc: "Compliance gaps, audit packs and the audit trail, read-only." },
            ].map((row) => (
              <div key={row.title} className="flex items-start gap-3 bg-surface px-4 py-3.5">
                <Icon name={row.icon as "squares-four"} className="mt-0.5 size-[18px] shrink-0 text-accent" />
                <span className="min-w-0">
                  <span className="block text-body font-medium text-ink">{row.title}</span>
                  <span className="mt-0.5 block text-caption leading-relaxed text-muted">{row.desc}</span>
                </span>
              </div>
            ))}
          </div>
        </section>

        {/* Top-aligned with the same padding as the dark panel: centred, the logo sat 47 px below the
            headline opposite and the whole block jumped when an error or notice appeared. */}
        <section data-testid="login-form-panel" className="flex items-start justify-center border-line px-5 py-8 sm:px-10 lg:border-l lg:py-10">
          <div className="w-full max-w-sm">
            {/* The mark with the name, as in the landing header and the rail: the bare logo left the
                product unnamed on a phone. */}
            <div className="flex items-center gap-2.5">
              <Image src="/logo.png" alt="" width={40} height={40} priority className="size-10 object-cover" />
              <span className="text-subtitle font-semibold tracking-tight text-ink">Kairos</span>
            </div>
            <h1 className="display mt-6 text-display text-ink lg:text-hero">Sign In</h1>
            <p className="mt-2 text-body text-muted">The right knowledge, at the moment of action.</p>

            {expired && (
              <p role="status" className="mt-6 border border-line bg-canvas px-3 py-2 text-caption text-ink text-pretty">
                Your session ended. Sign in again to pick up where you were.
              </p>
            )}
            {signedIn && !expired && (
              <div role="status" className="mt-6 flex flex-wrap items-center justify-between gap-2 border border-line bg-canvas px-3 py-2 text-caption text-ink">
                <span>You are already signed in.</span>
                <ButtonLink href={next ?? "/overview"} className="min-h-9 px-3 text-caption">Continue</ButtonLink>
              </div>
            )}
            <form onSubmit={signIn} className="mt-8 flex flex-col gap-4">
              <label className="flex flex-col gap-1.5">
                <span className="text-label font-semibold uppercase tracking-[0.08em] text-muted">Email</span>
                <input
                  type="email"
                  name="email"
                  autoComplete="email"
                  required
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder="name@company.com"
                  className="min-h-11 border border-[color-mix(in_srgb,var(--muted)_65%,var(--line))] bg-canvas px-3.5 text-base text-ink outline-none transition-colors placeholder:text-muted hover:border-[color-mix(in_srgb,var(--accent)_60%,var(--muted))] sm:text-sm focus-visible:border-accent focus-visible:outline-solid focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-accent"
                  aria-invalid={error ? true : undefined}
                  aria-describedby={error ? "login-error" : undefined}
                />
              </label>
              <label className="flex flex-col gap-1.5">
                <span className="text-label font-semibold uppercase tracking-[0.08em] text-muted">Password</span>
                <input
                  type="password"
                  name="password"
                  autoComplete="current-password"
                  required
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  ref={passwordRef}
                  className="min-h-11 border border-[color-mix(in_srgb,var(--muted)_65%,var(--line))] bg-canvas px-3.5 text-base text-ink outline-none transition-colors placeholder:text-muted hover:border-[color-mix(in_srgb,var(--accent)_60%,var(--muted))] sm:text-sm focus-visible:border-accent focus-visible:outline-solid focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-accent"
                  aria-invalid={error ? true : undefined}
                  aria-describedby={error ? "login-error" : undefined}
                />
              </label>
              {error && (
                <p id="login-error" role="alert" className="border border-[color-mix(in_srgb,var(--danger)_35%,var(--line))] bg-[color-mix(in_srgb,var(--danger)_8%,var(--surface))] px-3 py-2 text-caption text-danger">
                  {error}
                </p>
              )}
              {/* Not `disabled` while busy: that faded the label to about 2.2:1 and read as unavailable.
                  doLogin ignores a second press instead. */}
              <Button
                type="submit"
                variant="primary"
                aria-disabled={busy !== null}
                aria-busy={busy === "form"}
                disabled={busy === "demo"}
                className="mt-1 min-h-11 w-full"
              >
                {busy === "form" ? "Signing in…" : "Sign in"}
                {busy !== "form" && <span aria-hidden="true">›</span>}
              </Button>
              {DEMO_ENABLED && (
                <div className="mt-2 border-t border-line pt-4">
                  <Button
                    type="button"
                    onClick={tryDemo}
                    aria-disabled={busy !== null}
                    aria-busy={busy === "demo"}
                    disabled={busy === "form"}
                    aria-describedby="demo-hint"
                    className="min-h-11 w-full bg-surface"
                  >
                    {busy === "demo" ? "Opening the demo…" : "Explore the live demo"}
                  </Button>
                  <p id="demo-hint" className="mt-2 text-center text-caption text-muted">No account needed. Opens the demo plant.</p>
                </div>
              )}
            </form>
          </div>
        </section>
      </div>
    </main>
  );
}
