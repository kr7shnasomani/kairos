import type { AuthorityLevel, BriefPriority } from "./types";
import { label as displayLabel } from "./labels";

/** Tiny classNames joiner — avoids a dependency for simple conditional classes. */
export function cn(...parts: Array<string | false | null | undefined>): string {
  return parts.filter(Boolean).join(" ");
}

/** An approved voice note, interview or observation, cited by its own id: it has words but no stored file. */
export function isFieldNote(documentId: string | null | undefined): boolean {
  return !!documentId?.startsWith("PROMOTED-");
}

/** Compact relative time, e.g. "2h ago", or "in 2h" for a time still to come. */
export function relativeTime(iso: string): string {
  const then = new Date(iso).getTime();
  if (Number.isNaN(then)) return "";
  const diffMs = Date.now() - then;
  // Floored, not rounded: 1 d 14 h overdue read "2d", which the SLA page (whole days) called 1.
  const min = Math.floor(Math.abs(diffMs) / 60000);
  if (min < 1) return "just now";
  const span = min < 60 ? `${min}m` : min < 1440 ? `${Math.floor(min / 60)}h` : `${Math.floor(min / 1440)}d`;
  return diffMs < 0 ? `in ${span}` : `${span} ago`;
}

/** Today (or `d`) as a local-calendar `YYYY-MM-DD`, for `<input type="date">` bounds.
 *  `toISOString()` is UTC, so it is a day off for the hours around local midnight. */
export function localDateString(d: Date = new Date()): string {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

/** Parse a date-only `YYYY-MM-DD` as local midnight. `new Date("2026-07-14")` is UTC midnight,
 *  which formats as the previous day for users west of UTC. Anything else falls through to `Date`. */
export function parseLocalDate(s: string): Date {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(s);
  return m ? new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3])) : new Date(s);
}

/** Current epoch ms. Lives here (not in render) so components stay pure — reading
 *  the clock during render is non-deterministic and hydration-unsafe. */
export function nowMs(): number {
  return Date.now();
}

/** SLA countdown label + tone class for a due timestamp. */
export function slaCountdown(sla_due_at: string, currentMs = nowMs()): { label: string; tone: string } {
  const hoursLeft = Math.floor((new Date(sla_due_at).getTime() - currentMs) / 3600000);
  if (hoursLeft < 0) return { label: "overdue", tone: "text-danger" };
  const tone = hoursLeft < 4 ? "text-danger" : hoursLeft < 24 ? "text-caution" : "text-muted";
  const label = hoursLeft < 24 ? `${hoursLeft}h left` : `${Math.floor(hoursLeft / 24)}d left`;
  return { label, tone };
}

export interface PriorityMeta {
  label: string;
  /** CSS var color token name */
  color: string;
  /** StatusBadge tone, so a priority reads as the same tinted label as every other category. */
  tone: "danger" | "caution" | "info" | "neutral";
}

export function priorityMeta(p: BriefPriority): PriorityMeta {
  switch (p) {
    case "critical":
      return { label: "Critical", color: "var(--danger)", tone: "danger" };
    case "high":
      return { label: "High", color: "var(--caution)", tone: "caution" };
    case "normal":
      return { label: "Normal", color: "var(--muted)", tone: "neutral" };
    case "medium":
      return { label: "Medium", color: "var(--info)", tone: "info" };
    default:
      return { label: "Low", color: "var(--muted)", tone: "neutral" };
  }
}

const AUTHORITY_NAMES: Record<AuthorityLevel, string> = {
  1: "Regulation",
  2: "Standard",
  3: "OEM",
  4: "Site SOP",
  5: "Field",
};

// Display names for the provider keys the backend returns as `model` on every answer and uses as
// `/health/model?provider=` (backend: services/model_providers.py). One map, so the Copilot badge and
// System Health cannot name the same provider two ways. An unknown key is shown as-is.
const PROVIDER_NAMES: Record<string, string> = {
  tokenfactory: "Nebius Token Factory",
  nim: "NVIDIA NIM",
  openrouter: "OpenRouter",
  gemini: "Google Gemini",
  ollama: "Ollama (local)",
  jina: "Jina",
  groq: "Groq",
};

export function providerName(key: string): string {
  return PROVIDER_NAMES[key] ?? key;
}

export function authorityLabel(level: AuthorityLevel): string {
  return `L${level} ${AUTHORITY_NAMES[level]}`;
}

// The five-level hierarchy from ARCHITECTURE.md (Layer 4). The short names above fit a badge; these
// say what each level actually is, for the badge's hover text.
const AUTHORITY_MEANINGS: Record<AuthorityLevel, string> = {
  1: "a regulatory requirement",
  2: "an engineering standard or site-specific policy",
  3: "an OEM manual or approved technical specification",
  4: "a site operating procedure or maintenance standard",
  5: "a field observation, informal note or unverified report",
};

/** One sentence explaining a level, including which way the scale runs. */
export function authorityDescription(level: AuthorityLevel): string {
  return `Authority level ${level} of 5, where 1 is highest: ${AUTHORITY_MEANINGS[level]}. When sources conflict, higher authority ranks first.`;
}

/** Criticality display — accepts both fixture (high/medium/low) and live
 *  (safety_critical/critical/non_critical) vocabularies. */
export function criticalityMeta(c: string): { label: string; color: string; tone: "danger" | "caution" | "neutral" } {
  switch (c) {
    case "safety_critical":
    case "high":
      return { label: "Safety-critical", color: "var(--danger)", tone: "danger" };
    case "critical":
    case "medium":
      return { label: "Critical", color: "var(--caution)", tone: "caution" };
    case "non_critical":
    case "low":
      return { label: "Non-critical", color: "var(--muted)", tone: "neutral" };
    default:
      return { label: c, color: "var(--muted)", tone: "neutral" };
  }
}

/** Title Case label for a coded value like "work_order_created". Built on `label()`, so its acronym
 *  overrides ("ptw_generated" → "PTW Generated") live in one map, `lib/labels.ts`. */
export function triggerLabel(t: string): string {
  return displayLabel(t).replace(/\b[a-z]/g, (c) => c.toUpperCase());
}

/** First letter uppercased, rest unchanged. Safe on undefined/empty (live data can drift). */
export function capitalize(s?: string | null): string {
  return s ? s.charAt(0).toUpperCase() + s.slice(1) : "";
}

/** A network failure reads "Failed to fetch" and a timeout "signal timed out"; say them in words. */
export function plainError(e: Error): string {
  if (e instanceof TypeError) return "The server could not be reached. Check your connection and try again.";
  if (e.name === "TimeoutError") return "The server took too long to answer. Try again.";
  return e.message;
}

/** A dynamic route segment as it was typed: `useParams` returns it still percent-encoded, and the
 *  fetchers encode it again, so `WO A` was shown as `WO%20A` and requested as `WO%2520A`. */
export function decodeSegment(segment: string): string {
  try {
    return decodeURIComponent(segment);
  } catch {
    return segment; // a stray `%` is not an escape
  }
}

/** The public source repository: the landing footer and the /docs links to files the site does not publish. */
/** What the file pickers offer. The API looks at the file itself, and says what to do with one it cannot read. */
export const ACCEPTED_FILES = ".pdf,.png,.jpg,.jpeg,.tif,.tiff,.webp,.txt,.md,.csv,.xlsx,.xls,.ods,.eml,.mbox";

export const GITHUB_URL = "https://github.com/kr7shnasomani/kairos";
