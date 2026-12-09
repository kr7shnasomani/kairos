"use client";

// The landing page's only interactive parts, so the page itself can stay a server component and
// ship its ~1,500 lines of copy as HTML rather than as JavaScript. A tab group holds which tab is
// active; buttons expose it as `data-on` (styled with `data-[on=true]:` / `group-data-[on=true]:`
// variants), and every panel is rendered on the server, mounted only while its tab is active.
import { createContext, useContext, useEffect, useState } from "react";

const TabCtx = createContext<{ active: number; set: (i: number) => void } | null>(null);

export function TabGroup({ children }: { children: React.ReactNode }) {
  const [active, set] = useState(0);
  return <TabCtx.Provider value={{ active, set }}>{children}</TabCtx.Provider>;
}

function useTab() {
  const ctx = useContext(TabCtx);
  if (!ctx) throw new Error("TabButton and TabPanel must sit inside a TabGroup");
  return ctx;
}

/** Below lg the tab list sits above its panel, so on a phone a tap changed a panel off screen. */
function revealPanel(panelId: string) {
  if (window.matchMedia("(min-width: 1024px)").matches) return;
  requestAnimationFrame(() => document.getElementById(panelId)?.scrollIntoView({ behavior: "smooth", block: "start" }));
}

export function TabButton({ index, panelId, className, children }: { index: number; panelId: string; className: string; children: React.ReactNode }) {
  const { active, set } = useTab();
  const on = active === index;
  return (
    <button
      type="button"
      aria-pressed={on}
      aria-controls={panelId}
      data-on={on}
      onClick={() => { set(index); revealPanel(panelId); }}
      className={`group ${className}`}
    >
      {children}
    </button>
  );
}

/** Mounted only while active, so its enter animation (`lp-swap`) replays on every switch. */
export function TabPanel({ index, className, children }: { index: number; className?: string; children: React.ReactNode }) {
  const { active } = useTab();
  return active === index ? <div className={className}>{children}</div> : null;
}

/** Adds .lp-anim, then reveals each [data-reveal] block as it scrolls in. */
export function Reveal() {
  useEffect(() => {
    const root = document.querySelector<HTMLElement>(".landing");
    if (!root) return;
    const targets = root.querySelectorAll("[data-reveal]");
    // Anything already on screen (the hero) is shown before the animation class goes on, so the
    // server-painted content does not blink out and fade back in after hydration.
    targets.forEach((t) => {
      const r = t.getBoundingClientRect();
      if (r.top < window.innerHeight && r.bottom > 0) t.classList.add("is-in");
    });
    // Gated on JS so a failed hydrate never leaves the page invisible.
    root.classList.add("lp-anim");
    const io = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (!entry.isIntersecting) continue;
          entry.target.classList.add("is-in");
          io.unobserve(entry.target);
        }
      },
      { rootMargin: "0px 0px -12% 0px", threshold: 0.05 },
    );
    targets.forEach((t) => io.observe(t));
    return () => io.disconnect();
  }, []);
  return null;
}
