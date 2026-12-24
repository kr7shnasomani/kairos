"use client";

import { useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { PageHeader } from "@/components/ui";
import { VoiceNoteCapture } from "@/components/voice-note-capture";

// Ad-hoc voice capture (no work order in the URL). The observation is tagged to an asset or work order
// the worker types, then routed to the knowledge quarantine, the same pipeline as the work-order page.
export default function VoiceCapturePage() {
  return <Suspense><VoiceCapture /></Suspense>;
}

function VoiceCapture() {
  // Offline, the service worker sends a work order's voice page here with its id (public/sw.js).
  const asked = useSearchParams()?.get("tag") ?? "";
  const [tag, setTag] = useState(asked);

  return (
    <div data-testid="field-voice-workspace" className="mx-auto max-w-[1400px]">
      <PageHeader
        className="mb-6"
        title="Voice Note"
        info="Say what you see in your own words. The recording is transcribed, tagged to the equipment you name and held for an engineer to review before anyone relies on it."
      />

      <div data-testid="field-voice-layout" className="grid items-start gap-5 lg:grid-cols-[minmax(0,1fr)_300px]">
        <section data-testid="field-voice-capture" aria-label="Record a voice note" className="min-w-0 rounded-2xl border border-line bg-surface p-4 shadow-sm sm:p-6">
          <VoiceNoteCapture target={tag.trim()} onRecordAnother={() => setTag("")}>
            <div>
              <label htmlFor="voice-tag" className="block text-body font-semibold text-ink">
                Asset or work order tag <span aria-hidden="true" className="text-danger">*</span>
              </label>
              <input
                id="voice-tag"
                value={tag}
                onChange={(e) => setTag(e.target.value)}
                placeholder="e.g. HE-302 or WO-2026-0714"
                required
                aria-required="true"
                autoComplete="off"
                className="mt-1.5 min-h-[52px] sm:min-h-10 w-full rounded-xl border border-line bg-surface px-4 text-[16px] text-ink focus-visible:outline-2 focus-visible:outline-accent sm:text-body"
              />
            </div>
          </VoiceNoteCapture>
        </section>

        <aside data-testid="field-voice-context" className="rounded-xl border border-line bg-surface p-4 shadow-sm lg:sticky lg:top-6">
          <h2 className="text-subtitle font-semibold text-ink">From field note to governed fact</h2>
          <ol className="mt-4 space-y-3 text-caption text-muted">
            <li><span className="font-semibold text-ink">1. Capture</span><br />Record one clear observation and tag its asset or work order.</li>
            <li><span className="font-semibold text-ink">2. Transcribe</span><br />The recording is turned into text an engineer can review.</li>
            <li><span className="font-semibold text-ink">3. Review</span><br />An engineer checks it before it enters governed knowledge.</li>
          </ol>
        </aside>
      </div>
    </div>
  );
}
