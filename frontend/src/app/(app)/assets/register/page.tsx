"use client";

import { useProfile, visibleTo } from "@/components/use-role";

// Register assets — one at a time, or the EAM golden record as a CSV (Layer 1).
// Separate from /assets/bootstrap on purpose: registering equipment is a data-entry job for admin and
// engineer, confirming a provisional identity is an admin review. They shared one page and both Assets
// buttons landed on it.
import Link from "next/link";
import { useState } from "react";
import { bulkImportAssets, confirmAssetIdentity, type AssetBulkImportResult, type AssetImportRow } from "@/lib/api";
import { plainError } from "@/lib/utils";
import { Button, PageHeader, BackLink } from "@/components/ui";
import { RouteSkeleton } from "@/components/route-skeleton";
import { MDM_ROLES } from "../identity-action";

type Criticality = AssetImportRow["criticality"];

const CRITICALITY: { value: Criticality; label: string }[] = [
  { value: "critical", label: "Critical" },
  { value: "safety_critical", label: "Safety-critical" },
  { value: "non_critical", label: "Non-critical" },
];

const classCode = (v: string) => v.trim().toLowerCase().replace(/[^\p{L}\p{N}]+/gu, "_").replace(/^_+|_+$/g, "");

const CSV_REQUIRED = ["tag_number", "name", "equipment_class", "criticality", "facility_id"] as const;
const CSV_TEMPLATE = "tag_number,name,equipment_class,criticality,facility_id,site_id,parent_asset_id";
const CSV_COLUMNS = [...CSV_TEMPLATE.split(","), "asset_id", "eam_source"];
const MAX_ROWS = 5000; // the API's own limit for one import
const SHOWN = 10;

const FIELD = "h-9 w-full rounded-lg border border-line bg-surface px-3 text-body text-ink outline-none focus:border-accent";

/** "Safety critical", "safety-critical" and "SAFETY_CRITICAL" all mean the one enum value. */
function normalizeCriticality(raw: string): Criticality | null {
  const v = raw.trim().toLowerCase().replace(/[\s-]+/g, "_");
  return CRITICALITY.some((c) => c.value === v) ? (v as Criticality) : null;
}

/** The cells of a CSV. A cell in quotes may hold the separator and a line break, and Excel in much of Europe
 *  separates with semicolons. */
function csvRows(text: string): string[][] {
  const first = text.slice(0, text.search(/[\r\n]|$/));
  const comma = [",", ";", "\t"].reduce((best, c) => (first.split(c).length > first.split(best).length ? c : best));
  const rows: string[][] = [[""]];
  let quoted = false;
  for (let i = 0; i < text.length; i++) {
    const ch = text[i];
    const row = rows[rows.length - 1];
    if (ch === '"' && quoted && text[i + 1] === '"') { row[row.length - 1] += '"'; i++; }
    else if (ch === '"') quoted = !quoted;
    else if (ch === comma && !quoted) row.push("");
    else if (ch === "\n" && !quoted) rows.push([""]);
    else if (ch !== "\r") row[row.length - 1] += ch;
  }
  return rows.map((row) => row.map((cell) => cell.replace(/\s+/g, " ").trim()));
}

interface ParsedCsv { rows: AssetImportRow[]; /** the line of the file each row came from */ lines: number[]; errors: string[]; unused: string[] }

/** EAM export → import rows. Rows missing a required field or with an unknown criticality are
 *  reported, not silently dropped; the rest still import. `site_id` defaults to the importer's site. */
function parseAssetCsv(text: string, defaultSite: string): ParsedCsv {
  const stop = (error: string): ParsedCsv => ({ rows: [], lines: [], errors: [error], unused: [] });
  const all = csvRows(text.replace(/^\uFEFF/, ""));
  if (!all.some((r) => r.some(Boolean))) return stop("The file is empty.");
  const header = all[0].map((h) => h.toLowerCase().replace(/[\s-]+/g, "_"));
  const missing = CSV_REQUIRED.filter((h) => !header.includes(h));
  if (missing.length) return stop(`Missing column(s): ${missing.join(", ")}.`);

  const rows: AssetImportRow[] = [];
  const lines: number[] = [];
  const errors: string[] = [];
  all.slice(1).forEach((cells, i) => {
    if (!cells.some(Boolean)) return;
    const get = (key: string) => cells[header.indexOf(key)] ?? "";
    const rowNo = i + 2;
    const empty = CSV_REQUIRED.filter((k) => !get(k));
    if (empty.length) { errors.push(`Row ${rowNo}: missing ${empty.join(", ")}.`); return; }
    const criticality = normalizeCriticality(get("criticality"));
    if (!criticality) { errors.push(`Row ${rowNo}: criticality "${get("criticality")}" is not critical, safety_critical or non_critical.`); return; }
    const tag = get("tag_number").toUpperCase();
    lines.push(rowNo);
    rows.push({
      asset_id: get("asset_id").toUpperCase() || tag,
      tag_number: tag,
      name: get("name"),
      equipment_class: classCode(get("equipment_class")),
      criticality,
      site_id: get("site_id") || defaultSite,
      facility_id: get("facility_id"),
      ...(get("parent_asset_id") ? { parent_asset_id: get("parent_asset_id").toUpperCase() } : {}),
      eam_source: get("eam_source") || "csv_import",
    });
  });
  if (rows.length > MAX_ROWS) return stop(`This file has ${rows.length.toLocaleString("en-GB")} rows. Up to ${MAX_ROWS.toLocaleString("en-GB")} can be imported at a time, so split it.`);
  return { rows, lines, errors, unused: header.filter((h) => h && !CSV_COLUMNS.includes(h)) };
}

/** Excel saves a CSV in the Windows letters unless it is told otherwise, and read as UTF-8 they are lost. */
async function readCsv(file: File): Promise<string> {
  const bytes = await new Promise<ArrayBuffer>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result as ArrayBuffer);
    reader.onerror = () => reject(reader.error);
    reader.readAsArrayBuffer(file);
  });
  const mark = new Uint8Array(bytes.slice(0, 2));
  if (mark[0] === 0xff && mark[1] === 0xfe) return new TextDecoder("utf-16le").decode(bytes);
  try {
    return new TextDecoder("utf-8", { fatal: true }).decode(bytes);
  } catch {
    return new TextDecoder("windows-1252").decode(bytes);
  }
}

function RegisterAssetForm({ userId, siteId }: { userId: string; siteId: string }) {
  const [form, setForm] = useState({ tag_number: "", name: "", equipment_class: "", criticality: "critical" as Criticality, facility_id: "" });
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ ok: boolean; text: string; id?: string } | null>(null);
  const update = (key: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) =>
    setForm((f) => ({ ...f, [key]: e.target.value }));

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    const tag = form.tag_number.trim().toUpperCase();
    setBusy(true);
    setMessage(null);
    try {
      const made = await confirmAssetIdentity({
        asset_id: tag,
        tag_number: tag,
        name: form.name.trim(),
        // Stored as a code (centrifugal_pump) like every other class, so a typed label does not
        // become a separate filter option.
        equipment_class: classCode(form.equipment_class),
        criticality: form.criticality,
        site_id: siteId,
        facility_id: form.facility_id.trim().toUpperCase(),
        confirmed_by_user_id: userId,
      });
      const alike = made.looks_like?.length ? ` It is written almost like ${made.looks_like.join(", ")}. Check that it is not the same equipment.` : "";
      const taken = made.tag_taken?.length ? ` ${made.tag_taken.join(", ")} already means another asset, so this one is found by its id, ${made.asset_id}.` : "";
      setMessage({ ok: true, text: `${tag} registered with a confirmed identity.${taken}${alike}`, id: made.asset_id });
      setForm((f) => ({ ...f, tag_number: "", name: "" }));
    } catch (err) {
      // The server's own reason (a duplicate tag, a site you cannot write to), not a generic hint.
      setMessage({ ok: false, text: `${tag} was not registered. ${err instanceof Error ? plainError(err) : "Try again."}` });
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="grid gap-3 p-4 sm:grid-cols-2 sm:p-5">
      <label className="grid gap-1">
        <span className="text-label font-semibold text-muted">Tag number</span>
        <input required value={form.tag_number} onChange={update("tag_number")} placeholder="e.g. P-205" maxLength={200} className={FIELD} />
      </label>
      <label className="grid gap-1">
        <span className="text-label font-semibold text-muted">Name</span>
        <input required value={form.name} onChange={update("name")} placeholder="e.g. Centrifugal Feed Pump" className={FIELD} />
      </label>
      <label className="grid gap-1">
        <span className="text-label font-semibold text-muted">Equipment class</span>
        <input required value={form.equipment_class} onChange={update("equipment_class")} placeholder="e.g. centrifugal_pump" className={FIELD} />
      </label>
      <label className="grid gap-1">
        <span className="text-label font-semibold text-muted">Criticality</span>
        <select value={form.criticality} onChange={update("criticality")} className={FIELD}>
          {CRITICALITY.map((c) => <option key={c.value} value={c.value}>{c.label}</option>)}
        </select>
      </label>
      <label className="grid gap-1">
        <span className="text-label font-semibold text-muted">Facility</span>
        <input required value={form.facility_id} onChange={update("facility_id")} placeholder="Facility code, e.g. RPC" className={FIELD} />
      </label>
      {/* Site is read-only, so it reads as a field, and the button sits on its own row: beside
          Facility it stretched into a 500 px bar that looked like a sixth input. */}
      <div className="grid gap-1">
        <span className="text-label font-semibold text-muted">Site</span>
        <p className="flex h-9 items-center rounded-lg border border-dashed border-line px-3 text-body text-muted">
          <span className="tabular font-semibold text-ink">{siteId || "None"}</span>&nbsp;(from your account)
        </p>
      </div>
      <div className="flex sm:col-span-2 sm:justify-end">
        <Button type="submit" variant="primary" className="w-full sm:w-auto" disabled={busy || !siteId}>
          {busy ? "Registering…" : "Register asset"}
        </Button>
      </div>
      {message && (
        <p role="status" className={`text-caption sm:col-span-2 ${message.ok ? "text-verified" : "text-danger"}`}>
          {message.text}
          {message.id && (
            <> <Link href={`/assets/${encodeURIComponent(message.id)}`} className="font-semibold text-link hover:underline">Open {message.id}</Link></>
          )}
        </p>
      )}
    </form>
  );
}

/** What a person has to look at, each with its row in the file. Long lists are counted, never cut in silence. */
function RowList({ title, items, tone = "text-muted", testId }: { title: string; items: string[]; tone?: string; testId: string }) {
  if (!items.length) return null;
  return (
    <div data-testid={testId} className="text-caption">
      <p className={`font-semibold ${tone}`}>{title}</p>
      <ul className="mt-1 list-disc space-y-0.5 pl-5 text-ink">
        {items.slice(0, SHOWN).map((item) => <li key={item}>{item}</li>)}
        {items.length > SHOWN && <li className="text-muted">and {items.length - SHOWN} more</li>}
      </ul>
    </div>
  );
}

function BulkImportPanel({ siteId }: { siteId: string }) {
  const [parsed, setParsed] = useState<(ParsedCsv & { file: string }) | null>(null);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<AssetBulkImportResult | null>(null);
  const [failure, setFailure] = useState<string | null>(null);

  async function choose(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    setResult(null);
    setFailure(null);
    if (!file) { setParsed(null); return; }
    setParsed({ file: file.name, ...parseAssetCsv(await readCsv(file), siteId) });
  }

  async function runImport() {
    if (!parsed?.rows.length) return;
    setBusy(true);
    setFailure(null);
    try {
      setResult(await bulkImportAssets(parsed.rows));
    } catch (err) {
      // Some rows can be stored already. Sending the file again skips those, so that is always safe.
      setFailure(`The import did not finish. ${err instanceof Error ? plainError(err) : "Try again."} You can import the same file again: rows already stored are skipped.`);
    } finally {
      setBusy(false);
    }
  }

  const skipped = result ? result.already_present.length + result.duplicate_in_payload.length : 0;
  const at = (r: { row?: number }) => `Row ${parsed?.lines[r.row ?? 0] ?? "?"}`;
  const refused = result ? [
    ...result.failed.map((r) => ({ ...r, why: r.error ?? "it could not be stored" })),
    ...result.site_forbidden.map((r) => ({ ...r, why: "its site is not yours" })),
  ].sort((a, b) => (a.row ?? 0) - (b.row ?? 0)) : [];

  return (
    <div className="grid gap-3 p-4 sm:p-5">
      <p className="text-caption text-muted">
        Columns: <code className="tabular break-all text-ink">{CSV_TEMPLATE}</code>. <code className="tabular">site_id</code> and{" "}
        <code className="tabular">parent_asset_id</code> are optional. Assets already registered are skipped, not overwritten.
      </p>
      <label className="grid gap-1">
        <span className="text-label font-semibold text-muted">EAM export (CSV)</span>
        <input type="file" accept=".csv,text/csv" onChange={choose} className="text-caption text-muted file:mr-3 file:rounded-md file:border file:border-line file:bg-surface-2 file:min-h-11 file:px-2.5 file:py-1 file:text-label md:file:min-h-0 file:font-semibold file:text-ink" />
      </label>
      {parsed && (
        <div className="grid gap-2">
          <p className="text-caption text-ink">
            <span className="font-semibold">{parsed.file}</span>, {parsed.rows.length} row(s) ready
            {parsed.errors.length > 0 && <span className="text-danger">, {parsed.errors.length} row(s) need fixing</span>}
          </p>
          <RowList testId="rows-to-fix" title="Not in this import until they are fixed" tone="text-danger" items={parsed.errors} />
          {parsed.unused.length > 0 && <p className="text-caption text-muted">Columns not used: {parsed.unused.join(", ")}.</p>}
          <>
            <div>
              <Button variant="primary" disabled={busy || parsed.rows.length === 0} onClick={runImport}>
                {busy ? "Importing…" : `Import ${parsed.rows.length} asset${parsed.rows.length === 1 ? "" : "s"}`}
              </Button>
            </div>
          </>
        </div>
      )}
      {failure && <p role="alert" className="text-caption text-danger">{failure}</p>}
      {result && (
        <div role="status" className="grid gap-3">
          <p className="text-caption text-ink">
            <span className="font-semibold text-verified">{result.created} created</span>
            {skipped > 0 && <span className="text-muted">, {skipped} already registered or duplicated</span>}
            {refused.length > 0 && <span className="text-danger">, {refused.length} not stored</span>}
          </p>
          <RowList testId="rows-refused" title="Not stored" tone="text-danger" items={refused.map((r) => `${at(r)}${r.asset_id ? `, ${r.asset_id}` : ""}: ${r.why}.`)} />
          <RowList testId="parents-missing" title="Stored without their parent, because it is not registered" items={(result.parents_missing ?? []).map((r) => `${at(r)}, ${r.asset_id}: parent ${r.parent_asset_id}.`)} />
          <RowList testId="tags-taken" title="Stored, but the tag already means another asset" items={(result.tag_taken ?? []).map((r) => `${at(r)}, ${r.asset_id}: ${r.tag}.`)} />
          <RowList testId="looks-like" title="Written almost like another asset. Check that they are not the same equipment" items={(result.looks_like ?? []).map((r) => `${at(r)}, ${r.asset_id}: like ${r.like.join(", ")}.`)} />
        </div>
      )}
    </div>
  );
}

export default function RegisterAssetPage() {
  const me = useProfile();
  if (me === undefined) return <RouteSkeleton />;
  // Same rule as the header button: demo may register, and the API fences it to showcase rows.
  const allowed = visibleTo(MDM_ROLES, me?.role ?? null);

  return (
    <div data-testid="register-workspace" className="mx-auto max-w-[1400px]">
      <BackLink href="/assets">Assets</BackLink>

      <PageHeader
        className="mt-4"
        title="Register Assets"
        info="Add equipment to the canonical registry one asset at a time, or import the whole master record from your asset management system. A registered tag becomes the anchor that documents and events are linked to."
      />

      {!allowed && (
        <div className="mt-6 rounded-xl border border-line bg-surface p-5 text-body text-muted">
          Registering assets requires the <span className="font-semibold text-ink">engineer</span> or{" "}
          <span className="font-semibold text-ink">admin</span> role.
        </div>
      )}

      {allowed && (
        <div className="mt-6 space-y-6">
          <section data-testid="register-asset" className="overflow-hidden rounded-xl border border-line bg-surface shadow-sm">
            <div className="border-b border-line px-4 py-4 sm:px-5">
              <h2 className="text-sm font-semibold text-ink">Register an asset</h2>
              <p className="mt-0.5 text-caption text-muted">One piece of equipment, confirmed by you as it is created.</p>
            </div>
            <RegisterAssetForm userId={me?.user_id ?? ""} siteId={me?.site_id ?? ""} />
          </section>

          <section data-testid="import-assets" className="overflow-hidden rounded-xl border border-line bg-surface shadow-sm">
            <div className="border-b border-line px-4 py-4 sm:px-5">
              <h2 className="text-sm font-semibold text-ink">Import from an EAM export</h2>
              <p className="mt-0.5 text-caption text-muted">Bulk-register the golden record. Rows that cannot land are reported; the rest still import.</p>
            </div>
            <BulkImportPanel siteId={me?.site_id ?? ""} />
          </section>
        </div>
      )}
    </div>
  );
}
