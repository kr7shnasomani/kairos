// A plain module, not "use client": server components (the document page) call statusTone too, and
// calling a function exported from the client-only ui.tsx on the server throws at render.
export type Tone = "danger" | "caution" | "verified" | "info" | "validation" | "neutral";

/**
 * status string -> Tone. DESIGN.md 2.3, review items 13 and 26.
 *
 * Callers used to hand-pick a tone per call site, which is how `low` ended
 * up rendered in black — giving the least-severe level the most visual
 * weight. Severity now maps in one place.
 */
export function statusTone(status: string | null | undefined): Tone {
  if (!status) return "neutral";
  return STATUS_TONE[status.toLowerCase()] ?? "neutral";
}

const STATUS_TONE: Record<string, Tone> = {
  // fault / refusal / missed deadline
  open: "danger", overdue: "danger", critical: "danger", failed: "danger",
  disputed: "danger", rejected: "danger", safety_critical: "danger", refused: "danger",
  // awaiting action or review
  pending: "caution", pending_approval: "caution", pending_moc: "caution",
  quarantined: "caution", unverified: "caution", high: "caution", major: "caution",
  draft: "caution",
  // under monitoring / in flight
  monitor: "info", in_progress: "info", scheduled: "info", normal: "info",
  // under validation
  validation: "validation", under_review: "validation", questions_ready: "validation",
  // settled / healthy
  verified: "verified", approved: "verified", promoted: "verified",
  active: "verified", completed: "verified", resolved: "verified",
  // least weight — never danger
  low: "neutral", non_critical: "neutral", archived: "neutral",
  superseded: "neutral", cancelled: "neutral", decommissioned: "neutral",
};
