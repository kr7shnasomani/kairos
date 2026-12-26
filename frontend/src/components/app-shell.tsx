"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useMemo, useRef, useState, ViewTransition } from "react";
import { BrandLink } from "./brand-link";
import { MobileAppHeader } from "./mobile-app-header";
import { CommandPalette, ShortcutsHelp, type PaletteItem } from "./command-palette";
import { getMe, logout } from "@/lib/auth";
import { GOVERNOR_UPDATED, expireSession, fetchWithSession, getToken, getGovernorState, getPlantState, isStrictAuth, leaveTo, loginUrl, tokenUserId } from "@/lib/api";
import { flushQueue, pendingWrites, takeRejectedWrites } from "@/lib/idb";
import { savedNotes, sendNotes } from "@/lib/voice-notes";
import { saveForOffline } from "@/lib/offline-copies";
import { RefusedNotesBanner } from "@/components/unsent-voice-notes";
import { useOnline } from "@/components/use-online";
import { getUserInitials } from "@/lib/user-initials";
import { ADMIN_VIEW_ROLES, ProfileContext, routeAllowed, roleHome } from "./use-role";
import type { Role, User, GovernorEventState, GovernorState, PlantState } from "@/lib/types";
import { plural } from "@/lib/labels";
import { capitalize, cn } from "@/lib/utils";
import { ThemeToggle, toggleTheme } from "./theme-toggle";
import { renewAlerts } from "@/lib/alerts";
import { Button, Modal, PageIconContext } from "./ui";
import { RouteSkeleton } from "./route-skeleton";
import { Skeleton } from "./skeleton";
import { Icon as SharedIcon, isIconName, type IconName as SharedIconName } from "./icon";
import { getSearchShortcut } from "@/lib/search-shortcut";

// Staff surfaces (Assure group + RCA) are hidden from field workers. Dev-bypass (no session)
// defaults to engineer, so an unauthenticated demo still sees everything.
const STAFF: Role[] = ["engineer", "reliability", "admin"];
/** Staff plus the read-only compliance auditor — mirrors STAFF_AND_COMPLIANCE in use-role.ts. */
const STAFF_AND_COMPLIANCE: Role[] = [...STAFF, "compliance"];

// Nav keys → the shared Phosphor set (components/icon.tsx). Conventional metaphors
// over clever ones: a sidebar is scanned, not read.
const NAV_ICON = {
  management: "squares-four", briefs: "clipboard-text", copilot: "sparkle", assets: "cube",
  events: "pulse", voice: "waveform", alert: "flag", rca: "target", graph: "graph",
  coverage: "chart-pie-slice", compliance: "shield-check", governance: "scales",
  audit: "clock-counter-clockwise", documents: "file-text", projects: "folders",
  offboarding: "handshake", settings: "gear-six", chevron: "caret-right",
} as const satisfies Record<string, SharedIconName>;
type IconName = keyof typeof NAV_ICON;

/** Active items switch to the filled cut of the same glyph (Linear/Apple convention). */
function Icon({ name, className, active = false }: { name: IconName; className?: string; active?: boolean }) {
  const base = NAV_ICON[name];
  const filled = `${base}-fill`;
  return <SharedIcon name={active && isIconName(filled) ? filled : base} className={className} />;
}

type NavItem = { href: string; label: string; icon: IconName; roles?: Role[] };

/** The demo account sees every nav item an admin sees. */
const navAllowed = (it: NavItem, role: Role) => !it.roles || role === "demo" || it.roles.includes(role);

// group: "" renders ungrouped at the top (no header, no collapse).
const NAV: { group: string; items: NavItem[] }[] = [
  {
    group: "",
    items: [{ href: "/overview", label: "Overview", icon: "management", roles: STAFF }],
  },
  {
    group: "Operate",
    items: [
      { href: "/briefs", label: "Briefs", icon: "briefs" },
      { href: "/copilot", label: "Copilot", icon: "copilot" },
      { href: "/assets", label: "Assets", icon: "assets" },
      { href: "/events", label: "Events", icon: "events", roles: STAFF },
      { href: "/field/voice", label: "Voice", icon: "voice", roles: ["field_worker", "admin"] },
      { href: "/field/deviation", label: "Deviation", icon: "alert", roles: ["field_worker", "admin"] },
    ],
  },
  {
    group: "Analyze",
    items: [
      { href: "/rca", label: "RCA", icon: "rca", roles: STAFF },
      // Open to every role: both read only the `/assets` APIs, which every role may call.
      { href: "/graph", label: "Graph", icon: "graph" },
      { href: "/overview/coverage", label: "Coverage", icon: "coverage" },
    ],
  },
  {
    group: "Assure",
    items: [
      // The compliance auditor sees these two plus Documents (read-only) in the sidebar,
      // matching `read_compliance` / `read_audit` / `read_documents` in kairos.rego and ROUTE_ACCESS.
      { href: "/compliance", label: "Compliance", icon: "compliance", roles: STAFF_AND_COMPLIANCE },
      { href: "/governance", label: "Governance", icon: "governance", roles: STAFF },
      { href: "/audit", label: "Audit Trail", icon: "audit", roles: STAFF_AND_COMPLIANCE },
    ],
  },
  {
    group: "Knowledge",
    items: [
      { href: "/documents", label: "Documents", icon: "documents", roles: STAFF_AND_COMPLIANCE },
      // Projects reads documents, events and assets, all open to the auditor (owner call 2026-12-06).
      { href: "/projects", label: "Engineering Portfolio", icon: "projects", roles: STAFF_AND_COMPLIANCE },
      // Open to every role: the API lists only the programmes a caller may work on, so a departing
      // expert of any role reaches their own handover.
      { href: "/offboarding", label: "Expert Handovers", icon: "offboarding" },
    ],
  },
];

/** The icon beside a page's title: its section's, by the longest nav path that contains it. */
export function pageIcon(pathname: string): SharedIconName | null {
  if (pathname === "/settings") return "gear-six";
  if (pathname === "/system-health") return "heartbeat";
  if (pathname.startsWith("/field/elicitation")) return NAV_ICON.briefs; // opened from a brief, in no nav item
  const item = NAV.flatMap((g) => g.items)
    .filter((it) => pathname === it.href || pathname.startsWith(`${it.href}/`))
    .sort((a, b) => b.href.length - a.href.length)[0];
  return item ? NAV_ICON[item.icon] : null;
}

function GovernorPill({ userId }: { userId?: string }) {
  const [gov, setGov] = useState<GovernorEventState | null>(null);
  useEffect(() => {
    if (!userId) return;
    let alive = true;
    getGovernorState().then((r) => { if (alive && r.data) setGov(r.data); }).catch(() => {}); // the pill stays hidden
    return () => { alive = false; };
  }, [userId]);
  useEffect(() => {
    const onUpdate = (event: Event) => {
      const fresh = (event as CustomEvent<GovernorState>).detail;
      setGov((g) => (g ? { ...g, ...fresh } : g));
    };
    window.addEventListener(GOVERNOR_UPDATED, onUpdate);
    return () => window.removeEventListener(GOVERNOR_UPDATED, onUpdate);
  }, []);
  // Until the state arrives the pill keeps its place (invisible), so the spread-out nav above it
  // does not shift down by a few pixels when it appears.
  if (!gov) {
    return (
      <div aria-hidden="true" className="invisible mx-3 my-1 flex px-2.5 py-1.5 text-label">
        <span className="font-semibold">Governor active</span>
      </div>
    );
  }
  const suppressed = gov.state === "suppressed";
  return (
    <div
      title={`Governor: ${gov.push_count_last_hour}/${gov.ceiling} briefs/hr`}
      className={cn(
        "rail-link mx-3 my-1 flex items-center justify-between px-2.5 py-1.5 text-label",
        suppressed
          ? "bg-[color-mix(in_srgb,var(--danger)_10%,transparent)] text-danger"
          : "bg-surface-2 text-muted",
      )}
    >
      <span className="font-semibold">{suppressed ? "Governor suppressed" : "Governor active"}</span>
      <span className="tabular font-medium">{gov.push_count_last_hour}/{gov.ceiling}</span>
    </div>
  );
}

/** Global actions the rail owns on desktop (there is no top bar): search, the primary
 *  action, and the account. Optional so the rail renders standalone in tests. */
export type RailActions = { onSearch: () => void; onCreate?: () => void; onOpenUser: () => void; accountName: string; accountInitials: string };

export function SidebarContent({ onNavigate, role, user, actions }: { onNavigate?: () => void; role: Role; user: User | null; actions?: RailActions }) {
  const pathname = usePathname();
  const homeHref = role ? roleHome(role) : "/overview";
  const shortcut = getSearchShortcut(typeof navigator === "undefined" ? undefined : navigator.platform);
  const sections = NAV
    .map((s) => ({ ...s, items: s.items.filter((it) => navAllowed(it, role)) }))
    .filter((s) => s.items.length > 0);
  const activeHref = sections
    .flatMap((s) => s.items.map((it) => it.href))
    .filter((href) => pathname === href || pathname.startsWith(href + "/"))
    .sort((a, b) => b.length - a.length)[0];

  return (
    <div className="flex h-full flex-col">
      <div className="rail-brand-row flex h-14 shrink-0 items-center gap-2 border-b border-line px-5">
        <BrandLink href={homeHref} />
      </div>

      {actions && (
        <div className="flex shrink-0 gap-2 px-3 pt-4">
          <button
            type="button"
            onClick={actions.onSearch}
            aria-label="Search workspace"
            title={`Search (${shortcut})`}
            className="rail-link flex h-9 min-w-0 flex-1 items-center gap-3 border border-line px-2.5 text-body text-muted transition-colors hover:bg-surface-2 hover:text-ink"
          >
            <SharedIcon name="magnifying-glass" className="size-4 shrink-0" />
            <span className="flex-1 text-left">Search</span>
            <kbd className="border border-line px-1.5 font-sans text-micro text-muted">{shortcut}</kbd>
          </button>
          {actions.onCreate && (
            <Button
              type="button"
              variant="primary"
              onClick={actions.onCreate}
              aria-label="Ingest document"
              title="Ingest document"
              className="size-9 shrink-0 px-0"
            >
              <SharedIcon name="plus" className="size-4" />
            </Button>
          )}
        </div>
      )}

      {/* One list, spread evenly down the whole rail so no empty band sits above the governor.
          No section headings or section gaps; the ⌘K palette still groups its results by the
          NAV section names. On a short screen the rows keep their height and the list scrolls. */}
      <nav aria-label="Main" className="rail-nav flex flex-1 flex-col overflow-y-auto px-3 pb-2 pt-5 scrollbar-none">
        <ul className="flex flex-1 flex-col justify-between gap-1">
          {sections.flatMap((section) => section.items).map((item) => {
            // One active item: the longest href that matches. /overview/coverage used to light
            // both Overview and Coverage.
            const active = item.href === activeHref;
            return (
              <li key={item.href}>
                <Link
                  href={item.href}
                  prefetch
                  onClick={onNavigate}
                  aria-label={item.label}
                  aria-current={active ? "page" : undefined}
                  title={item.label}
                  className={cn(
                    "rail-link flex items-center gap-3 px-2.5 py-2 text-body transition-colors",
                    // Square row with a 2px accent rule, the landing's active-cell mark.
                    active
                      ? "bg-surface-2 font-semibold text-ink shadow-[inset_2px_0_0_var(--accent)] [&>svg]:text-accent"
                      : "text-muted hover:bg-surface-2 hover:text-ink",
                  )}
                >
                  <Icon name={item.icon} active={active} />
                  <span>{item.label}</span>
                </Link>
              </li>
            );
          })}
        </ul>
      </nav>

      <GovernorPill userId={user?.user_id} />

      {/* Account lives at the foot of the rail, as in Linear / Notion.
          Settings, System Health (admins) and sign-out are inside the menu it opens. */}
      <div className="mx-3 mb-3 mt-2 flex items-center gap-2 border-t border-line pt-3">
      {actions ? (
        <button
          type="button"
          onClick={actions.onOpenUser}
          aria-label={`Open user menu, ${actions.accountInitials} ${actions.accountName} ${role.replace(/_/g, " ")}`}
          className="rail-link flex min-w-0 flex-1 items-center gap-3 px-2 py-1 text-left transition-colors hover:bg-surface-2 hover:text-ink"
        >
          <span className="grid size-8 shrink-0 place-items-center rounded-full bg-surface-2 text-label font-bold text-ink">{actions.accountInitials}</span>
          <span className="min-w-0 flex-1 leading-tight">
            <span className="block truncate text-body text-ink">{actions.accountName}</span>
            <span className="block text-micro capitalize text-muted">{role.replace(/_/g, " ")}</span>
          </span>
          <SharedIcon name="caret-up-down" className="size-4 shrink-0 text-muted" />
        </button>
      ) : (
        <Link href="/settings" prefetch onClick={onNavigate} aria-label="System Settings" title="System Settings" className="rail-link flex min-w-0 flex-1 items-center gap-3 px-2.5 py-2 text-body text-muted transition-colors hover:bg-surface-2 hover:text-ink">
          <Icon name="settings" /><span>System Settings</span>
        </Link>
      )}
      </div>

    </div>
  );
}

/** The rail while the sign-in check runs: the search row, the links and the account, as bars. */
function RailSkeleton() {
  return (
    <div className="flex h-[calc(100%-3.5rem)] flex-col px-3 pt-4">
      <Skeleton className="h-9 shrink-0" />
      <div className="flex flex-1 flex-col justify-between overflow-hidden px-2.5 pb-14 pt-7">
        {[14, 10, 12, 11, 12, 10, 14, 7, 10, 14, 16, 17, 16, 16, 22, 21].map((w, i) => <Skeleton key={i} className="h-3 shrink-0" style={{ width: `${w * 0.4}rem` }} />)}
      </div>
      <div className="mb-3 flex shrink-0 items-center gap-3 border-t border-line px-2 pb-1 pt-4">
        <Skeleton className="size-8 shrink-0" style={{ borderRadius: "50%" }} />
        <Skeleton className="h-3 w-28" />
      </div>
    </div>
  );
}

/** The account menu: who is signed in, and sign-out. */
function AccountMenu({ open, panelRef, onClose, name, role, onSignOut }: { open: boolean; panelRef: React.RefObject<HTMLDivElement | null>; onClose: () => void; name: string; role: string; onSignOut: () => void }) {
  if (!open) return null;
  return (
    <div className="fixed inset-0 z-50" role="dialog" aria-modal="true" aria-label="User menu">
      <button className="absolute inset-0" aria-label="Close user menu" onClick={onClose} />
      <div ref={panelRef} tabIndex={-1} className="sidebar-scope absolute right-4 top-16 w-64 border border-line p-2 shadow-xl outline-none animate-[overlay-in_150ms_ease-out] lg:bottom-3 lg:left-[calc(var(--rail-w)+0.5rem)] lg:right-auto lg:top-auto">
        <div className="flex items-start justify-between gap-3 px-3 py-2"><div className="min-w-0"><p className="truncate text-sm font-semibold">{name}</p><p className="text-caption text-muted">{role.replace(/_/g, " ")}</p></div><ThemeToggle className="-mr-1 -mt-1 shrink-0" /></div>
        <Link href="/settings" prefetch onClick={onClose} className="flex items-center gap-2.5 px-3 py-2 text-sm transition-colors hover:bg-surface-2"><SharedIcon name="gear-six" className="size-4 text-muted" />System Settings</Link>
        {ADMIN_VIEW_ROLES.includes(role as Role) && (
          <Link href="/system-health" prefetch onClick={onClose} className="flex items-center gap-2.5 px-3 py-2 text-sm transition-colors hover:bg-surface-2"><SharedIcon name="heartbeat" className="size-4 text-muted" />System Health</Link>
        )}
        <button type="button" onClick={onSignOut} className="flex w-full items-center gap-2.5 px-3 py-2 text-left text-sm text-danger transition-colors hover:bg-surface-2"><SharedIcon name="sign-out" className="size-4" />Sign out</button>
      </div>
    </div>
  );
}


const wait = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));

/** Says when the screen may be old: a saved brief looked exactly like a live one, including one that
 *  had since been withdrawn. `sw.js` reports each saved copy it hands out, with the time it was saved. */
function SavedCopyBanner() {
  const pathname = usePathname();
  const online = useOnline();
  const [saved, setSaved] = useState<{ pathname: string; at: string } | null>(null);

  useEffect(() => {
    // The oldest copy on the page is the one that matters.
    const note = (at: string) => setSaved((s) => (s?.pathname === pathname && s.at < at ? s : { pathname, at }));
    const page = document.documentElement.dataset.savedAt;
    delete document.documentElement.dataset.savedAt; // this document only, not the next in-app page
    if (page) note(page);
    const onMessage = (e: MessageEvent) => {
      if (e.data?.type === "SAVED_COPY" && e.data.at) note(e.data.at);
    };
    navigator.serviceWorker?.addEventListener("message", onMessage);
    return () => navigator.serviceWorker?.removeEventListener("message", onMessage);
  }, [pathname]);

  const at = saved?.pathname === pathname ? saved.at : null;
  if (online && !at) return null;
  return (
    <div role="status" className="flex items-center gap-3 bg-[color-mix(in_srgb,var(--caution)_18%,var(--surface))] px-5 py-2.5 text-body text-caution">
      <span className="min-w-0 flex-1">
        {at
          ? `Kairos could not be reached. This is the copy saved on this device on ${new Date(at).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })}, and it may have changed since.`
          : "You are offline. What is on screen may have changed since it loaded."}
      </span>
      {online && <Button className="h-8 text-caption" onClick={() => window.location.reload()}>Reload</Button>}
    </div>
  );
}

/** The pages that must open without a signal though nobody opened them before. The `saved` ones show the briefs
 *  and assets that `saveForOffline` keeps. */
const OFFLINE_PAGES = ["/field/voice", "/field/deviation", "/briefs/saved", "/assets/saved"];
const savePages = (worker: ServiceWorker | null) => OFFLINE_PAGES.forEach((path) => worker?.postMessage({ type: "SAVE_PAGE", path }));

export function AppShell({ children }: { children: React.ReactNode }) {
  const [mobileDrawerOpen, setMobileDrawerOpen] = useState(false);
  const [accountOpen, setAccountOpen] = useState(false);
  const [palette, setPalette] = useState(false);
  const [helpOpen, setHelpOpen] = useState(false);
  const goSeqRef = useRef<number | null>(null);
  const [user, setUser] = useState<User | null>(null);
  const [authed, setAuthed] = useState<boolean | null>(null);
  const [unreachable, setUnreachable] = useState(false);
  const [retrying, setRetrying] = useState(false);
  const unreachableHeading = useRef<HTMLHeadingElement>(null);
  const [plantState, setPlantState] = useState<PlantState | null>(null);
  // Offline writes the server refused on replay. They were removed from the queue, so the person who
  // made them has to hear about it: the screen had told them the write was saved.
  const [rejectedWrites, setRejectedWrites] = useState<string[]>([]);
  // Unsent answers, voice notes and deviation flags of a user who asked to sign out, which would delete them.
  const [unsent, setUnsent] = useState("");
  const drawerRef = useRef<HTMLDivElement>(null);
  const accountRef = useRef<HTMLDivElement>(null);
  const router = useRouter();
  const pathname = usePathname();


  // Central role guard: no staff/admin page is reachable by URL without the right role.
  // Only enforced once a real user is resolved (anonymous dev sessions = backend engineer default).
  useEffect(() => {
    if (user && !routeAllowed(pathname, user.role)) {
      router.replace(roleHome(user.role));
    }
  }, [pathname, user, router]);
  // While that redirect is in flight, render nothing of the page: a field worker on /overview
  // used to mount it and fire six API reads (five answered 403) before being sent to /briefs.
  const routeBlocked = !!user && !routeAllowed(pathname, user.role);
  const framed = pathname !== "/copilot";
  // The unreachable screen replaces the skeleton: move focus to it, or a screen reader stays silent.
  useEffect(() => {
    if (unreachable) unreachableHeading.current?.focus();
  }, [unreachable]);

  useEffect(() => {
    let alive = true;
    // No profile. A rejected token is already gone (`fetchWithSession` ends the session on a 401
    // its refresh could not fix), so re-authenticate. A token still present means the API did not
    // answer: say so and keep the session, or an outage signed every user out.
    function noProfile() {
      if (getToken()) {
        setUnreachable(true);
        return;
      }
      // expireSession, not logout: a failed profile lookup must not wipe the offline queue.
      expireSession();
      router.replace(loginUrl(true));
    }
    async function authorize() {
      const token = getToken();
      if (isStrictAuth()) {
        if (!token) {
          router.replace(loginUrl());
          return;
        }
        const profile = await getMe();
        if (!alive) return;
        if (!profile) return noProfile();
        setUser(profile);
      } else if (token) {
        const profile = await getMe();
        if (!alive) return;
        // A token exists but is stale/expired (past its one hour). Don't silently
        // fall back to the engineer dev-default: that reads as a surprise account switch
        // (field_worker to engineer) and hides field nav. The no-token demo bypass is untouched.
        if (!profile) return noProfile();
        setUser(profile);
      }
      if (!alive) return;
      setAuthed(true);
      // On every load, not only on `online`: answers queued before the app was closed were never sent,
      // because the next visit started with a connection and the event never fired.
      void sendQueued();
      void renewAlerts().catch(() => {}); // offline, or the server is down: the next visit does it
      if (process.env.NODE_ENV === "production" && "serviceWorker" in navigator) {
        void navigator.serviceWorker.ready.then((r) => savePages(r.active));
      }
    }
    void authorize();
    // The tab must not outlive its user: after a sign-out or another sign-in in a second tab, this one
    // kept showing the first user's pages and sent its writes under the new user's name.
    const userId = tokenUserId(getToken());
    function onSessionChange() {
      const token = getToken();
      if (tokenUserId(token) === userId) return;
      try { sessionStorage.clear(); } catch { /* storage disabled */ }
      if (token) window.location.reload();
      else leaveTo(loginUrl(true));
    }
    function onPageShow(e: PageTransitionEvent) {
      if (e.persisted) onSessionChange(); // restored whole from the back/forward cache
    }
    window.addEventListener("storage", onSessionChange);
    window.addEventListener("pageshow", onPageShow);
    // Service worker: production only. In dev it caches the app shell and fights
    // HMR — stale chunk hashes trigger a hard reload that re-serves the stale
    // cache, an infinite refresh loop. Unregister any stale SW so dev self-heals.
    if ("serviceWorker" in navigator) {
      if (process.env.NODE_ENV === "production") {
        // Named after the API: a worker may only call the address its file's headers allowed on the day it was
        // installed, and a browser keeps it while the file is the same. When the API moved, that worker blocked
        // every profile read and no reload helped. Once a new one takes over, load the page again through it.
        const worker = `/sw.js?api=${encodeURIComponent(process.env.NEXT_PUBLIC_API_URL ?? "")}`;
        const old = navigator.serviceWorker.controller?.scriptURL;
        navigator.serviceWorker.addEventListener("controllerchange", () => {
          if (old && !old.endsWith(worker)) return window.location.reload();
          // A worker that took over just now saw none of this page's reads: without a saved profile the app
          // cannot open offline.
          savePages(navigator.serviceWorker.controller);
          void saveForOffline();
          if (getToken()) fetchWithSession("/auth/me", { method: "GET" }).catch(() => {}); // getMe() would answer from memory
        }, { once: true });
        navigator.serviceWorker.register(worker).catch(() => {});
      } else {
        navigator.serviceWorker.getRegistrations().then((regs) => regs.forEach((r) => r.unregister()));
      }
    }
    async function sendQueued() {
      void saveForOffline();
      void sendNotes().catch(() => {}); // not awaited: slow uploads would hold back the refusals below, which live only in memory
      await flushQueue().catch(() => {}); // IndexedDB blocked: nothing can be sent now
      if (!alive) return;
      const refused = takeRejectedWrites();
      if (refused.length) setRejectedWrites((shown) => [...shown, ...refused]);
    }
    // Coming back to the tab retries what a server error or rate limit left queued.
    function onVisible() {
      if (document.visibilityState === "visible") void sendQueued();
    }
    window.addEventListener("online", sendQueued);
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      alive = false;
      window.removeEventListener("online", sendQueued);
      document.removeEventListener("visibilitychange", onVisible);
      window.removeEventListener("storage", onSessionChange);
      window.removeEventListener("pageshow", onPageShow);
    };
  }, [router]);

  useEffect(() => {
    if (!user?.site_id) return;
    let alive = true;
    getPlantState(user.site_id).then((r) => {
      if (!alive) return;
      if (r.data && r.data.state !== "normal") setPlantState(r.data);
      else setPlantState(null);
    }).catch(() => {}); // offline: the saved-copy banner speaks for the page
    return () => { alive = false; };
  }, [user]);

  // The mobile menu drawer and the account menu move focus in, trap Tab, close on Escape and hand
  // focus back to whatever opened them.
  useModalFocus(mobileDrawerOpen, drawerRef, setMobileDrawerOpen);
  useModalFocus(accountOpen, accountRef, setAccountOpen);

  const role: Role = user?.role ?? "engineer";

  const paletteItems = useMemo<PaletteItem[]>(() => {
    const nav = NAV.flatMap((g) =>
      g.items
        .filter((i) => navAllowed(i, role))
        .map((i) => ({ group: g.group || "Go to", label: i.label, href: i.href })),
    );
    return [
      ...nav,
      {
        group: "Actions",
        label: "Toggle dark mode",
        action: toggleTheme,
      },
      { group: "Actions", label: "System Settings", href: "/settings" },
      { group: "Actions", label: "Keyboard shortcuts", hint: "?", action: () => setHelpOpen(true) },
    ];
  }, [role]);

  // Global keys: ⌘K palette, ? help, g-then-letter navigation. Ignored while typing.
  useEffect(() => {
    const GO: Record<string, string> = {
      b: "/briefs", c: "/copilot", a: "/assets", e: "/events", g: "/graph",
      d: "/documents", q: "/governance/quarantine", v: "/governance", m: "/overview",
    };
    const isTyping = (t: EventTarget | null) =>
      t instanceof HTMLElement &&
      (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || t.isContentEditable);
    function onKey(e: KeyboardEvent) {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setPalette((p) => !p);
        return;
      }
      if (isTyping(e.target) || e.metaKey || e.ctrlKey || e.altKey) return;
      if (e.key === "?") { setHelpOpen(true); return; }
      const now = Date.now();
      if (goSeqRef.current && now - goSeqRef.current < 1500) {
        goSeqRef.current = null;
        const href = GO[e.key.toLowerCase()];
        if (href) { e.preventDefault(); router.push(href); }
        return;
      }
      if (e.key.toLowerCase() === "g") goSeqRef.current = now;
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [router]);

  async function endSignedInSession() {
    await Promise.race([logout(), wait(2000)]); // a blocked storage API must not block sign-out
    leaveTo("/login");
  }

  async function signOut() {
    setAccountOpen(false);
    const unsentNow = async () => {
      // null: the read failed or never answered, so something may be there
      const orNull = <T,>(read: Promise<T>) => Promise.race([read, wait(1000).then(() => null)]).catch(() => null);
      const [answers, held] = await Promise.all([orNull(pendingWrites()), orNull(savedNotes())]);
      const flags = held?.filter((n) => n.kind === "flag").length;
      const notes = held && held.length - flags!;
      const list = (parts: unknown[], last: string) => parts.filter(Boolean).join(", ").replace(/, (?=[^,]*$)/, ` ${last} `);
      const found = list([
        answers && (answers === 1 ? "1 set of answers" : `${answers} sets of answers`),
        notes && plural(notes, "voice note"),
        flags && plural(flags, "deviation flag"),
      ], "and");
      const unread = list([answers === null && "answers", held === null && "voice notes", held === null && "deviation flags"], "or");
      return [
        found && `You have ${found} on this device that Kairos does not have yet.`,
        unread && `Kairos could not check this device for unsent ${unread}.`,
      ].filter(Boolean).join(" ");
    };
    if (await unsentNow()) {
      await Promise.race([Promise.all([flushQueue().catch(() => {}), sendNotes().catch(() => {})]), wait(3000)]);
      const left = await unsentNow();
      if (left) return setUnsent(left);
    }
    await endSignedInSession();
  }

  const canIngest = routeAllowed("/documents/ingest", role);
  const railActions: RailActions = {
    onSearch: () => setPalette(true),
    // Hidden from roles that cannot open the ingest page (field worker, compliance auditor).
    onCreate: canIngest ? () => router.push("/documents/ingest") : undefined,
    onOpenUser: () => setAccountOpen((open) => !open),
    accountName: user?.email ?? "Kairos user",
    accountInitials: getUserInitials(user?.email),
  };

// Auth gate: never blank. The shell's own frame (rail brand row, mobile header bar, page padding)
  // with a skeleton until the token resolves, so nothing moves when the real shell replaces it.
  if (authed !== true) {
    return (
      <div className="flex min-h-dvh">
        <aside data-rail className="sidebar-scope hidden w-[var(--rail-w)] shrink-0 border-r border-line lg:block" aria-hidden="true">
          <div className="sticky top-0 h-dvh">
            <div className="rail-brand-row flex h-14 shrink-0 items-center gap-2 border-b border-line px-5">
              <BrandLink href="/overview" />
            </div>
            <RailSkeleton />
          </div>
        </aside>
        <div className="flex min-w-0 flex-1 flex-col">
          <div className="sticky top-0 z-30 flex h-16 shrink-0 items-center gap-1.5 border-b border-line bg-surface px-2 shadow-sm sm:gap-3 sm:px-4 lg:hidden" aria-hidden="true">
            <Skeleton className="mx-2.5 size-5 shrink-0" />
            <Skeleton className="h-10 flex-1 sm:h-11" />
            <Skeleton className="size-9 shrink-0" style={{ borderRadius: "50%" }} />
          </div>
          {unreachable ? (
            <main id="main" className="grid min-w-0 flex-1 place-items-center px-5">
              <div role="alert" className="max-w-md border border-line bg-surface px-6 py-10 text-center">
                <h1 ref={unreachableHeading} tabIndex={-1} className="text-title font-semibold text-ink outline-none">Server Unavailable</h1>
                <p className="mt-2 text-body text-muted">
                  You are still signed in, but Kairos could not load your profile: the server did not answer, or answered with an error. Retry in a moment.
                </p>
                <Button
                  variant="primary"
                  className="mt-5"
                  disabled={retrying}
                  aria-busy={retrying}
                  onClick={() => { setRetrying(true); window.location.reload(); }}
                >
                  {retrying ? "Retrying" : "Retry"}
                </Button>
              </div>
            </main>
          ) : (
            <main id="main" className="flex min-w-0 flex-1 flex-col overflow-x-clip" aria-busy="true">
              <PageIconContext.Provider value={pageIcon(pathname)}>
                {/* The same frame as the signed-in shell below, which the Copilot opts out of. */}
                <div className={pathname === "/copilot" ? "flex-1" : "mx-auto w-full max-w-[1464px] flex-1 px-5 py-8 sm:px-8 sm:py-10 xl:border-x"}>
                  <RouteSkeleton pathname={pathname} />
                </div>
              </PageIconContext.Provider>
            </main>
          )}
        </div>
      </div>
    );
  }

  return (
    <div className="flex min-h-dvh">
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:absolute focus:left-4 focus:top-4 focus:z-[60] focus:rounded-lg focus:bg-surface focus:px-3 focus:py-2 focus:text-body focus:font-semibold focus:text-ink focus:shadow-lg focus:outline-none focus-visible:outline-2 focus-visible:outline-accent"
      >
        Skip to content
      </a>

      <CommandPalette open={palette} onClose={() => setPalette(false)} items={paletteItems} />
      <ShortcutsHelp open={helpOpen} onClose={() => setHelpOpen(false)} />

      {/* Desktop sidebar — all roles; sidebar-scope remaps tokens to the dark rail palette.
          There is no desktop top bar: search, Ingest and the account live in the rail. */}
      <aside data-rail className="sidebar-scope hidden w-[var(--rail-w)] shrink-0 border-r border-line lg:block print:hidden">
        <div className="sticky top-0 h-dvh">
          <SidebarContent role={role} user={user} actions={railActions} />
        </div>
      </aside>

      {mobileDrawerOpen && (
        <div className="fixed inset-0 z-50 lg:hidden" role="dialog" aria-modal="true" aria-label="Navigation menu">
          <button className="absolute inset-0 animate-[overlay-in_150ms_ease-out] bg-[var(--scrim)]" aria-label="Close menu" onClick={() => setMobileDrawerOpen(false)} />
          <div ref={drawerRef} tabIndex={-1} className="sidebar-scope absolute inset-y-0 left-0 w-[316px] max-w-[86vw] overflow-y-auto border-r border-line outline-none animate-[drawer-in_250ms_ease-out]">
            <SidebarContent onNavigate={() => setMobileDrawerOpen(false)} role={role} user={user} />
          </div>
        </div>
      )}

      {/* Safe-area padding on phones; inert while the menu drawer is open so screen readers can't
          wander behind it */}
      <div
        inert={mobileDrawerOpen || undefined}
        className="flex min-w-0 flex-1 flex-col pb-[env(safe-area-inset-bottom)] lg:pb-0 print:pb-0"
      >
        <MobileAppHeader
          onOpenMenu={() => setMobileDrawerOpen(true)}
          onOpenSearch={() => setPalette(true)}
          onCreate={railActions.onCreate}
          onOpenUser={() => setAccountOpen((open) => !open)}
          userInitial={getUserInitials(user?.email)}
        />

        {/* Plant operating state banner */}
        {plantState && (
          <div
            role="alert"
            className={cn(
              "flex items-center gap-3 px-5 py-2.5 text-body font-semibold",
              plantState.state === "emergency"
                ? "bg-danger text-on-danger"
                : "bg-[color-mix(in_srgb,var(--caution)_18%,var(--surface))] text-caution",
            )}
          >
            <span className="size-2 shrink-0 animate-pulse bg-current" aria-hidden="true" />
            {capitalize(plantState.state)} mode active
            {", only critical briefs are being delivered"}
          </div>
        )}
        <SavedCopyBanner />
        <RefusedNotesBanner />
        {rejectedWrites.length > 0 && (
          <div role="alert" className="flex items-center gap-3 bg-[color-mix(in_srgb,var(--danger)_10%,var(--surface))] px-5 py-2.5 text-body text-danger">
            <span className="min-w-0 flex-1">
              The server did not accept what you saved offline for {[...new Set(rejectedWrites)].join(", ")}, so it was
              not saved. Open {rejectedWrites.length === 1 ? "it" : "them"} again to check whether answers are still needed.
            </span>
            <Button className="h-8 text-caption" onClick={() => setRejectedWrites([])}>Dismiss</Button>
          </div>
        )}
        {/* Shell owns page padding; /copilot opts out (full-bleed sticky composer).
            Every other route sits in the landing's frame: hairline rails either side
            of a centred column, visible once the viewport is wider than the column. */}
        <PageIconContext.Provider value={pageIcon(pathname)}>
        <main id="main" className="flex min-w-0 flex-1 flex-col overflow-x-clip">
          <div className={cn("flex w-full flex-1 flex-col", framed && "relative mx-auto max-w-[1464px] xl:border-x print:border-0")}>
            {/* The old page dissolves into the new one (`page` in globals.css), and a page's outline into its
                content (`arrive`, use-fetch.ts). Keyed by path, so a filter in the address does not set it off. */}
            <ViewTransition key={pathname} name="page" share="page" update={{ arrive: "page", default: "none" }} default="none">
              <div className={cn("app-route flex-1", framed && "px-5 py-8 sm:px-8 sm:py-10 print:p-0")}>
                <ProfileContext.Provider value={user}>
                  {routeBlocked ? <RouteSkeleton pathname={pathname} /> : children}
                </ProfileContext.Provider>
              </div>
            </ViewTransition>
          </div>
        </main>
        </PageIconContext.Provider>
      </div>

      <AccountMenu open={accountOpen} panelRef={accountRef} onClose={() => setAccountOpen(false)} name={user?.email ?? "Kairos user"} role={role} onSignOut={signOut} />
      {unsent && (
        <Modal title="Not Sent Yet" onClose={() => setUnsent("")}>
          <p className="text-body text-muted">
            {unsent} Signing out deletes anything that was not sent.
          </p>
          <div className="mt-5 flex flex-wrap justify-end gap-2">
            <Button variant="ghost" onClick={() => setUnsent("")}>Stay signed in</Button>
            <Button variant="danger" onClick={endSignedInSession}>Delete and sign out</Button>
          </div>
        </Modal>
      )}
    </div>
  );
}

function useModalFocus(open: boolean, panelRef: React.RefObject<HTMLDivElement | null>, setOpen: (open: boolean) => void) {
  useEffect(() => {
    if (!open) return;
    const trigger = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    panelRef.current?.focus();
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
      if (event.key === "Tab" && panelRef.current) {
        const focusable = panelRef.current.querySelectorAll<HTMLElement>(
          'a[href], button:not([disabled]), [tabindex]:not([tabindex="-1"])',
        );
        const first = focusable[0];
        const last = focusable[focusable.length - 1];
        if (!first || !last) {
          event.preventDefault();
        } else if (event.shiftKey && (document.activeElement === first || document.activeElement === panelRef.current)) {
          event.preventDefault();
          last.focus();
        } else if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault();
          first.focus();
        }
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      trigger?.focus();
    };
  }, [open, panelRef, setOpen]);
}
