"use client";

// Field form to flag a physical deviation from the P&ID. While the flag is open the asset's briefs
// are held: the unread ones already out, and any assembled afterwards (`brief_engine.deliver`).
import { useState } from "react";
import { postDeviationFlag } from "@/lib/api";
import { Button, PageHeader } from "@/components/ui";
import { plainError } from "@/lib/utils";
import { plural } from "@/lib/labels";

import { Icon } from "@/components/icon";

const MAX_DESCRIPTION = 4000; // models/event.py DeviationFlagEvent
const INPUT = "mt-1.5 w-full rounded-xl border border-line bg-surface px-4 text-[16px] outline-none transition-colors focus-visible:border-accent sm:text-body";

type Raised = Awaited<ReturnType<typeof postDeviationFlag>>;

export default function DeviationPage() {
  const [assetId, setAssetId] = useState("");
  const [description, setDescription] = useState("");
  const [topology, setTopology] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");
  const [raised, setRaised] = useState<Raised | null>(null);
  const ready = !!assetId.trim() && !!description.trim();

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!ready) return;
    setSubmitting(true);
    setError("");
    try {
      setRaised(
        await postDeviationFlag({
          asset_id: assetId.trim(),
          description: description.trim(),
          affected_topology_path: topology.trim() || undefined,
        }),
      );
    } catch (err) {
      // The server's reason (an unknown asset, the demo fence) is what the worker needs to fix the form.
      setError(err instanceof Error ? plainError(err) : "The flag was not raised. Try again.");
    } finally {
      setSubmitting(false);
    }
  }

  function flagAnother() {
    setRaised(null);
    setAssetId("");
    setDescription("");
    setTopology("");
  }

  return (
    <div data-testid="deviation-workspace" className="mx-auto max-w-[1400px]">
      <PageHeader
        className="mb-6"
        title="Deviation Flag"
        info="Flag equipment whose physical state does not match its P&ID or procedure. The asset's briefs are held until an engineer reviews and resolves the flag."
      />

      <div data-testid="deviation-layout" className="grid items-start gap-5 xl:grid-cols-[minmax(0,1fr)_300px]">
        {raised ? (
          <section aria-label="Flag raised" className="rounded-2xl border border-line bg-surface px-5 py-8 text-center shadow-sm sm:px-8">
            <div className="mx-auto grid size-14 place-items-center rounded-full bg-[color-mix(in_srgb,var(--caution)_14%,transparent)]">
              <Icon name="warning" className="size-7 text-caution" />
            </div>
            <h2 className="mt-4 text-title font-semibold">Deviation flag raised on {raised.asset_id}</h2>
            <p className="mx-auto mt-3 max-w-md text-body leading-relaxed text-muted">
              {raised.briefs_frozen > 0
                ? `${plural(raised.briefs_frozen, "unread brief")} for ${raised.asset_id} ${raised.briefs_frozen === 1 ? "is" : "are"} now held`
                : `No unread brief for ${raised.asset_id} was out`}
              , and any new brief for it is held too until an engineer resolves the flag.
            </p>
            <p className="mt-2 text-caption text-muted">
              Reference <span className="tabular font-medium text-ink">{raised.item_id}</span>
            </p>
            <Button className="mt-5" onClick={flagAnother}>Flag another</Button>
          </section>
        ) : (
          <form data-testid="deviation-form" onSubmit={submit} className="flex min-w-0 flex-col gap-5 rounded-2xl border border-line bg-surface p-4 shadow-sm sm:p-6" noValidate>
            <div>
              <label htmlFor="asset-id" className="block text-body font-semibold">
                Asset or tag number <span aria-hidden="true" className="text-danger">*</span>
              </label>
              <input
                id="asset-id"
                type="text"
                value={assetId}
                onChange={(e) => setAssetId(e.target.value)}
                placeholder="e.g. HE-302"
                required
                aria-required="true"
                autoComplete="off"
                className={`${INPUT} min-h-[52px] sm:min-h-10`}
              />
            </div>

            <div>
              <label htmlFor="description" className="block text-body font-semibold">
                What you observed <span aria-hidden="true" className="text-danger">*</span>
              </label>
              <textarea
                id="description"
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                placeholder="How the equipment differs from the drawing or procedure"
                rows={4}
                maxLength={MAX_DESCRIPTION}
                required
                aria-required="true"
                aria-describedby="description-count"
                className={`${INPUT} resize-none py-3 leading-relaxed`}
              />
              <p id="description-count" className="tabular mt-1 text-right text-label text-muted">
                {description.length} of {MAX_DESCRIPTION}
              </p>
            </div>

            <div>
              <label htmlFor="topology" className="block text-body font-semibold">
                Affected topology path <span className="font-normal text-muted">(optional)</span>
              </label>
              <input
                id="topology"
                type="text"
                value={topology}
                onChange={(e) => setTopology(e.target.value)}
                placeholder="e.g. suction valve, isolation boundary"
                autoComplete="off"
                className={`${INPUT} min-h-[52px] sm:min-h-10`}
              />
            </div>

            {error && (
              <p role="alert" className="text-body text-danger">
                The flag was not raised. {error}
              </p>
            )}

            <div className="mt-2">
              <Button type="submit" variant="danger" disabled={!ready || submitting} className="h-[52px] w-full text-subtitle sm:h-10">
                {submitting ? "Raising flag…" : ready ? "Raise deviation flag" : "Enter the asset and what you observed"}
              </Button>
              <p className="mt-2 text-center text-caption text-muted">
                This holds the asset&apos;s briefs until engineering resolves the flag.
              </p>
            </div>
          </form>
        )}

        <aside data-testid="deviation-context" className="rounded-xl border border-line bg-surface p-4 shadow-sm xl:sticky xl:top-6">
          <h2 className="text-subtitle font-semibold text-ink">What happens next</h2>
          <ol className="mt-4 space-y-4 text-caption text-muted">
            <li><span className="font-semibold text-ink">Briefs are held</span><br />Unread briefs for the asset, and any new ones, are held so nobody acts on guidance for equipment that has changed.</li>
            <li><span className="font-semibold text-ink">Engineering investigates</span><br />The physical condition is compared with the governed P&amp;ID and procedure.</li>
            <li><span className="font-semibold text-ink">Resolution is audited</span><br />Normal delivery resumes only after the deviation is resolved.</li>
          </ol>
          <p className="mt-4 border-t border-line pt-4 text-caption text-muted">Describe only what you observed. Include the topology path when it helps locate the condition.</p>
        </aside>
      </div>
    </div>
  );
}
