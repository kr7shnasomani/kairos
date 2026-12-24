"use client";

import { useSyncExternalStore } from "react";
import { cn } from "@/lib/utils";

import { Icon } from "@/components/icon";
type Theme = "light" | "dark";

// The <html> attributes are the one source of truth: the pre-hydration script sets them, these
// controls and the command palette change them. A control that kept its own copy went stale when
// the palette flipped the theme, and its next click did nothing.
function subscribe(onChange: () => void) {
  const observer = new MutationObserver(onChange);
  observer.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme", "data-contrast"] });
  // Another tab changed the preference: apply it here too.
  function onStorage(e: StorageEvent) {
    if (e.key === "kairos-theme" && (e.newValue === "dark" || e.newValue === "light")) {
      document.documentElement.setAttribute("data-theme", e.newValue);
    } else if (e.key === "kairos-contrast") {
      if (e.newValue === "high") document.documentElement.setAttribute("data-contrast", "high");
      else document.documentElement.removeAttribute("data-contrast");
    }
  }
  window.addEventListener("storage", onStorage);
  return () => {
    observer.disconnect();
    window.removeEventListener("storage", onStorage);
  };
}

const isDarkNow = () => document.documentElement.getAttribute("data-theme") === "dark";
const isHighNow = () => document.documentElement.getAttribute("data-contrast") === "high";

/** Flips light and dark, from whatever the page shows now. Shared with the command palette. */
export function toggleTheme() {
  const next: Theme = isDarkNow() ? "light" : "dark";
  const apply = () => {
    document.documentElement.setAttribute("data-theme", next);
    try { localStorage.setItem("kairos-theme", next); } catch { /* no-op */ }
  };
  // Crossfade the palette flip where the browser supports it. A hard swap of every surface at once
  // reads as a glitch; the snapshot fade reads as a change of light. Unsupported browsers and
  // reduced-motion users get the instant swap.
  const startViewTransition = document.startViewTransition?.bind(document);
  if (!startViewTransition || window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
    apply();
    return;
  }
  startViewTransition(apply);
}

function toggleContrast() {
  const next = !isHighNow();
  if (next) document.documentElement.setAttribute("data-contrast", "high");
  else document.documentElement.removeAttribute("data-contrast");
  try { localStorage.setItem("kairos-contrast", next ? "high" : ""); } catch { /* no-op */ }
}

/** A labelled on/off switch with a visible thumb, for a settings row. */
export function PillSwitch({ on, onClick, label, disabled }: { on: boolean; onClick: () => void; label: string; disabled?: boolean }) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={on}
      aria-label={label}
      onClick={onClick}
      disabled={disabled}
      className="inline-flex min-h-11 shrink-0 items-center gap-2.5 rounded-lg px-1 text-caption font-medium text-muted disabled:opacity-60"
    >
      <span aria-hidden="true" className="tabular w-6 text-right">{on ? "On" : "Off"}</span>
      <span
        aria-hidden="true"
        className={cn(
          "relative inline-flex h-6 w-11 items-center border transition-colors duration-150 ease-out",
          on ? "border-accent bg-accent" : "border-muted bg-surface",
        )}
      >
        <span className={cn("inline-block size-4 transition-transform duration-150 ease-out", on ? "translate-x-[22px] bg-canvas" : "translate-x-[3px] bg-muted")} />
      </span>
    </button>
  );
}

/** Light or dark. `appearance="switch"` is the settings row; the default is the compact icon button
 *  in the account menu and on the login page. */
export function ThemeToggle({ className = "", appearance = "icon" }: { className?: string; appearance?: "icon" | "switch" }) {
  const isDark = useSyncExternalStore(subscribe, isDarkNow, () => false);
  if (appearance === "switch") return <PillSwitch on={isDark} onClick={toggleTheme} label="Dark mode" />;

  return (
    <button
      type="button"
      onClick={toggleTheme}
      role="switch"
      aria-checked={isDark}
      // A switch announces its own on/off state, so the name stays fixed; a label that also
      // flipped ("Switch to light mode") said the state twice and contradicted itself.
      aria-label="Dark mode"
      title={`Switch to ${isDark ? "light" : "dark"} mode`}
      className={cn("grid size-11 place-items-center text-muted transition-colors hover:bg-surface-2 hover:text-ink", className)}
    >
      {isDark ? <Icon name="sun" size={15} /> : <Icon name="moon" size={15} />}
    </button>
  );
}

/** High contrast: a switch on top of light or dark, not a third theme. Stronger text, borders and
 *  status colours for a tablet read in direct sun. */
export function ContrastToggle() {
  const high = useSyncExternalStore(subscribe, isHighNow, () => false);
  return <PillSwitch on={high} onClick={toggleContrast} label="High contrast" />;
}
