// Display names for coded API values: never render a raw database value such as `he-3xx_series`.

/** Values whose naive humanisation would be wrong — acronyms, hyphenation, domain spelling. */
const OVERRIDES: Record<string, string> = {
  "he-3xx_series": "HE-3xx series",
  non_critical: "Non-critical",
  safety_critical: "Safety-critical",
  pid_drawing: "P&ID drawing",
  oem_manual: "OEM manual",
  ptw: "PTW",
  ptw_generated: "PTW generated",
  moc: "MoC",
  pending_moc: "Pending MoC",
  sla: "SLA",
  rca: "RCA",
  rca_pack_generated: "RCA pack generated",
  eam_source: "EAM source",
  "drift-cal": "Calibration drift",
};

// Acronyms keep their capitals inside a humanised label: "ptw_type" read "Ptw type", "id" read "Id".
const ACRONYMS: Record<string, string> = {
  id: "ID", ids: "IDs", ptw: "PTW", sop: "SOP", oem: "OEM", sla: "SLA", rca: "RCA", eam: "EAM", moc: "MoC",
  ocr: "OCR", ner: "NER", pii: "PII", url: "URL", sha256: "SHA-256", pid: "P&ID", sap: "SAP",
};

/** snake_case / kebab-case → Sentence case. */
function humanise(value: string): string {
  const spaced = value.replace(/[_-]+/g, " ").trim();
  if (!spaced) return "—";
  const words = spaced.split(" ").map((w) => ACRONYMS[w.toLowerCase()] ?? w);
  const text = words.join(" ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** The display form of a coded value. Em dash when absent — never an empty cell. */
export function label(value: string | null | undefined): string {
  if (value === null || value === undefined || value === "") return "—";
  // "MAX_OPERATING_PRESSURE" is a graph name, not an acronym: it would shout on the page.
  return OVERRIDES[value] ?? humanise(/^[A-Z0-9]+(_[A-Z0-9]+)+$/.test(value) ? value.toLowerCase() : value);
}

/**
 * "1 signal", not "1 signals".
 * Pass an explicit plural for irregular nouns.
 */
export function plural(count: number, singular: string, pluralForm?: string): string {
  const word = count === 1 ? singular : (pluralForm ?? `${singular}s`);
  return `${count} ${word}`;
}


/** A regulatory framework as people write it: `PNGRB_2023` → "PNGRB 2023", `OISD_117` → "OISD-117".
 *  One map for every compliance page; the hub said "ISO-45001" and the audit pack "ISO 45001". */
export function frameworkLabel(fw: string | null | undefined): string {
  if (!fw) return "—";
  return fw.startsWith("OISD_") ? fw.replace("_", "-") : fw.replace(/_/g, " ");
}
