"use client";

import { useState } from "react";
import { postAlarm, postInspectionComplete, postPtw, postShiftHandover, postTagOut, postWorkOrder } from "@/lib/api";
import { Button } from "@/components/ui";

// Work order and PTW are the two headline flows (a technician's brief; a permit that needs two
// signatures). The panel used to offer only tag-out, inspection, alarm and handover, so neither could
// be started from the UI, only from the demo loader.
const EMIT_TYPES = [
  { key: "work-order", label: "Work order" },
  { key: "ptw", label: "Permit to work" },
  { key: "tag-out", label: "Tag-out" },
  { key: "inspection-complete", label: "Failed inspection" },
  { key: "alarm", label: "Alarm" },
  { key: "shift-handover", label: "Shift handover" },
] as const;

type Kind = (typeof EMIT_TYPES)[number]["key"];

// The API takes a new work order from the demo account only when its id is marked as showcase.
const manualId = (kind: string, demo: boolean) => `${kind}-${demo ? "DEMO-" : ""}MANUAL-${shortId()}`;
const shortId = () => crypto.randomUUID().slice(0, 8).toUpperCase();

const FIELD = "h-11 w-full rounded-lg border border-line bg-surface px-2.5 text-body lg:h-9";
// A wrapping row, not a fixed grid: the panel shows two to four fields depending on the type.
const CELL = "flex min-w-[160px] flex-1 flex-col gap-1 text-caption";

/** `demo`: the demo account may only emit on the showcase plant (the API refuses any other asset),
 *  so its asset starts on a showcase pump and the field says so. */
export function EmitPanel({ siteId, userId, demo = false, onEmitted }: { siteId: string; userId: string; demo?: boolean; onEmitted: () => void }) {
  const [kind, setKind] = useState<Kind>("work-order");
  const [assetId, setAssetId] = useState(demo ? "DEMO-P-1101A" : "EQ-101");
  const [failureCode, setFailureCode] = useState("MECH-SEAL-FAIL");
  const [note, setNote] = useState("");
  const [outgoingLead, setOutgoingLead] = useState("");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);

  async function emit() {
    setBusy(true);
    setMsg(null);
    const base = { source_system: "manual", site_id: siteId };
    const asset = assetId.trim().toUpperCase();
    try {
      let res: { status: string; event_id: string };
      if (kind === "work-order") {
        // Assigned to the person emitting it, so the brief lands in an inbox someone can open.
        res = await postWorkOrder({ ...base, work_order_id: manualId("WO", demo), asset_id: asset, failure_code: failureCode.trim().toUpperCase(), description: note || "Manual work order", assigned_technician_id: userId, priority: "high" });
      } else if (kind === "ptw") {
        const assets = asset.split(/[\s,]+/).filter(Boolean);
        res = await postPtw({ ...base, ptw_id: manualId("PTW", demo), work_area: note || "Manual isolation", asset_ids: assets, ptw_type: "isolation", issuing_engineer_id: userId });
      } else if (kind === "tag-out") {
        res = await postTagOut({ ...base, asset_id: asset, tag_out_reason: note || "Scheduled isolation", performed_by: userId });
      } else if (kind === "inspection-complete") {
        res = await postInspectionComplete({ ...base, asset_id: asset, inspection_type: "visual", result: "failed", findings: note || "Visual finding", performed_by: userId });
      } else if (kind === "alarm") {
        res = await postAlarm({ ...base, asset_id: asset, alarm_id: manualId("ALM", demo), alarm_tag: `${asset}-PAH`, alarm_description: note || "High pressure", severity: "high", acknowledged_by: userId });
      } else {
        // The handover brief goes to the incoming lead, the person emitting it. The outgoing lead is a
        // real person the user names; a placeholder id here showed as a person on the event page.
        res = await postShiftHandover({ ...base, outgoing_shift_lead_id: outgoingLead.trim(), incoming_shift_lead_id: userId, handover_time: new Date().toISOString() });
      }
      setMsg(res.status === "deduplicated"
        ? "Duplicate suppressed: an identical event arrived within the 10-minute window."
        : kind === "ptw"
          ? "Permit emitted. Its brief will reach your inbox and wait for a reliability countersignature."
          : "Event emitted. Brief assembly has started.");
      setNote("");
      onEmitted();
    } catch (err) {
      setMsg(err instanceof Error ? `Failed: ${err.message}` : "Failed: the server could not be reached.");
    } finally {
      setBusy(false);
    }
  }

  const isHandover = kind === "shift-handover";
  const ready = isHandover ? !!outgoingLead.trim() : !!assetId.trim();

  return (
    <section className="mt-5 rounded-xl border border-line bg-surface p-4 shadow-sm sm:p-5">
      <div>
        <h2 className="text-sm font-semibold text-ink">Emit operational event</h2>
        <p className="mt-0.5 text-caption text-muted">
          Send an event through the live event-to-brief workflow. Briefs are addressed to you, so you can open them.
        </p>
      </div>
      <div className="mt-4 flex flex-wrap items-end gap-3">
        <label className={CELL}>
          <span className="font-semibold text-ink">Type</span>
          <select value={kind} onChange={(e) => setKind(e.target.value as Kind)} className={FIELD}>
            {EMIT_TYPES.map((t) => <option key={t.key} value={t.key}>{t.label}</option>)}
          </select>
        </label>
        {isHandover ? (
          <label className={CELL}>
            <span className="font-semibold text-ink">Outgoing lead</span>
            <input value={outgoingLead} onChange={(e) => setOutgoingLead(e.target.value)} placeholder="Who is handing over" className={FIELD} />
          </label>
        ) : (
          <label className={CELL}>
            <span className="font-semibold text-ink">
              {kind === "ptw" ? "Boundary assets" : "Asset"}
              {demo && <span className="font-normal text-muted">, showcase only</span>}
            </span>
            <input value={assetId} onChange={(e) => setAssetId(e.target.value)}
              placeholder={kind === "ptw" ? (demo ? "DEMO-V-4101, DEMO-XV-3102" : "V-247, XV-203") : (demo ? "DEMO-P-1101A" : "EQ-101")} className={FIELD} />
          </label>
        )}
        {kind === "work-order" && (
          <label className={CELL}>
            <span className="font-semibold text-ink">Failure code</span>
            <input value={failureCode} onChange={(e) => setFailureCode(e.target.value)} className={FIELD} />
          </label>
        )}
        {!isHandover && (
          <label className={CELL}>
            <span className="font-semibold text-ink">{kind === "ptw" ? "Work area" : "Note"}</span>
            <input value={note} onChange={(e) => setNote(e.target.value)} placeholder="Optional" className={FIELD} />
          </label>
        )}
        <Button className="h-11 w-full shrink-0 sm:w-auto lg:h-9" variant="primary" onClick={emit} disabled={busy || !ready}>
          {busy ? "Emitting…" : "Emit"}
        </Button>
      </div>
      {msg ? (
        <p role="status" className="mt-3 text-caption text-muted">{msg}</p>
      ) : !ready && (
        // The disabled Emit button said nothing about what it was waiting for.
        <p className="mt-3 text-caption text-muted">{isHandover ? "Name the outgoing lead to emit." : "Enter an asset to emit."}</p>
      )}
    </section>
  );
}
