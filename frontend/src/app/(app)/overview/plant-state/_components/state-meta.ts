import type { PlantOperatingState } from "@/lib/types";

// What each state does, as the inbox applies it (`routers/briefs.py`, `page_inbox`): Normal delivers
// briefs within the governor's six per operator per hour; every other state delivers only critical
// and permit-to-work briefs and holds the rest until the plant is back to Normal. Nothing else
// changes with the state, so the copy claims nothing else.
const HELD = "Only critical and permit-to-work briefs are delivered. Other briefs wait in the inbox until the plant returns to Normal.";

export const STATE_META: Record<PlantOperatingState, { label: string; tone: "verified" | "caution" | "danger" | "neutral"; desc: string }> = {
  normal:      { label: "Normal",      tone: "verified", desc: "Every brief is delivered, up to six per operator an hour. Critical and permit-to-work briefs are never held." },
  turnaround:  { label: "Turnaround",  tone: "caution",  desc: `Planned maintenance. ${HELD}` },
  shutdown:    { label: "Shutdown",    tone: "caution",  desc: `Operations stopped. ${HELD}` },
  emergency:   { label: "Emergency",   tone: "danger",   desc: `Emergency in progress. ${HELD}` },
};

export const STATES: PlantOperatingState[] = ["normal", "turnaround", "shutdown", "emergency"];

/** Tone → CSS token name ("neutral" has no token; falls back to --muted). */
export function toneToken(tone: "verified" | "caution" | "danger" | "neutral"): string {
  return tone === "neutral" ? "muted" : tone;
}
