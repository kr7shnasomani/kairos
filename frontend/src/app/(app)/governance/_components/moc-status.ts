/** MoC lifecycle (draft → pending_approval → approved | rejected) in words, shared by the list and the case. */
export const MOC_STATUS: Record<string, { tone: "caution" | "verified" | "danger"; label: string }> = {
  draft: { tone: "caution", label: "Draft" },
  pending_approval: { tone: "caution", label: "Awaiting Approval" },
  approved: { tone: "verified", label: "Approved" },
  rejected: { tone: "danger", label: "Rejected" },
};
