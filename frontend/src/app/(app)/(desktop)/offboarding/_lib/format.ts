// Shared by the list (a server component) and the detail page, so the two never word or date a
// retirement differently. Plain functions only: nothing here may need the client.
import { plural } from "@/lib/labels";

const DAY_MS = 86_400_000;

/** `28 Feb 2027`, read in UTC: a date-only value parsed as local time showed a day early west of UTC. */
export function shortDate(value: string | null | undefined): string | null {
  if (!value) return null;
  const date = new Date(/^\d{4}-\d{2}-\d{2}$/.test(value) ? `${value}T00:00:00Z` : value);
  if (Number.isNaN(date.getTime())) return null;
  return date.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });
}

/** `Retires 28 Feb 2027` with `in 84 days`, or `Retired 3 Nov 2026` with `33 days ago`. */
export function retirementTiming(value: string | null | undefined, now = new Date()) {
  const absolute = shortDate(value);
  if (!absolute || !value) return null;
  const todayUtc = Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate());
  const days = Math.round((new Date(`${value.slice(0, 10)}T00:00:00Z`).getTime() - todayUtc) / DAY_MS);
  return {
    label: `${days < 0 ? "Retired" : "Retires"} ${absolute}`,
    relative: days < 0 ? `${plural(-days, "day")} ago` : days === 0 ? "today" : `in ${plural(days, "day")}`,
    past: days < 0,
    urgent: days >= 0 && days <= 30,
  };
}

/** Families come as asset-class keys (`ROTATING_CENTRIFUGAL_PUMP`, `HEAT EXCHANGER`, `HE-3XX_SERIES`) or as
 *  readable names (`Control valves`). Keys read as a sentence; a word with a digit is a tag and keeps its case. */
export function familyLabel(family: string): string {
  if (/[a-z]/.test(family)) return family;
  const words = family.split(/[\s_]+/).filter(Boolean).map((w) => (/\d/.test(w) ? w : w.toLowerCase()));
  const text = words.join(" ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}
