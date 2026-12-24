"use client";

// Voice-note capture for one work order, linked from the work order's event and its brief.
import { useParams } from "next/navigation";
import { Button, ButtonLink, NotFoundState, PageHeader } from "@/components/ui";
import { VoiceNoteCapture } from "@/components/voice-note-capture";
import { useIsDemo } from "@/components/use-role";
import { errorStatus, getVoiceTarget, isNotFound } from "@/lib/api";
import { useFetch } from "@/lib/use-fetch";
import { decodeSegment, plainError } from "@/lib/utils";
import { Skeleton } from "@/components/skeleton";

export default function VoicePage() {
  const workOrderId = decodeSegment(useParams<{ workOrderId: string }>().workOrderId);
  // Resolved before anyone records: any id used to get a recorder, and the note was refused (or filed
  // against nothing) only after the upload.
  const state = useFetch(() => getVoiceTarget(workOrderId), [workOrderId]);
  const isDemo = useIsDemo();

  let body;
  if (state.status === "loading") {
    // The recorder's two buttons.
    body = (
      <div role="status" aria-label="Loading the work order" className="flex flex-col gap-3 sm:flex-row">
        <Skeleton className="h-11 shrink-0 sm:flex-1" />
        <Skeleton className="h-11 shrink-0 sm:flex-1" />
      </div>
    );
  } else if (state.status === "error" && (errorStatus(state.error) ?? 500) >= 500) {
    // No signal, or the server is down: the note is kept on the device and checked when it is sent.
    body = (
      <>
        <p role="status" className="rounded-lg bg-surface-2 p-3 text-caption text-muted">
          This work order could not be checked because the server did not answer. You can still record: the note is saved on this device and sent later.
        </p>
        <VoiceNoteCapture target={workOrderId} />
      </>
    );
  } else if (state.status === "error") {
    body = (
      <div className="flex flex-col items-center gap-3 py-8 text-center">
        <p role="alert" className="text-body text-muted">{plainError(state.error)}</p>
        <Button onClick={state.retry}>Retry</Button>
      </div>
    );
  } else if (isDemo && !state.data.asset_id.startsWith("DEMO-")) {
    // The API fences demo writes to the showcase plant; say so instead of offering a recorder it refuses.
    body = (
      <div className="flex flex-col items-center gap-3 py-8 text-center">
        <p className="max-w-sm text-body text-muted">The demo account can record notes only on the showcase plant. This work order is on a real site.</p>
        <ButtonLink href="/field/voice">Record a note by tag</ButtonLink>
      </div>
    );
  } else {
    body = <VoiceNoteCapture target={workOrderId} />;
  }

  const notFound = state.status === "error" && isNotFound(state.error);

  return (
    <div data-testid="work-order-voice-workspace" className="mx-auto max-w-[1400px]">
      <PageHeader
        compact
        className="mb-6"
        title="Voice Note"
        info="Record what you saw on this job in your own words. The recording is transcribed, filed against the work order and held for an engineer to review."
      />

      {notFound ? (
        // On its own, not inside the recorder card, and without the context panel for a record that does not exist.
        <NotFoundState what="work order or asset" id={workOrderId} back={{ label: "Record a note by tag", href: "/field/voice" }} />
      ) : (
      <div data-testid="work-order-voice-layout" className="grid items-start gap-5 lg:grid-cols-[minmax(0,1fr)_300px]">
        <section data-testid="work-order-voice-capture" aria-label="Record a voice note" className="min-w-0 rounded-2xl border border-line bg-surface p-4 shadow-sm sm:p-6">
          {body}
        </section>

        <aside data-testid="work-order-voice-context" className="rounded-xl border border-line bg-surface p-4 shadow-sm lg:sticky lg:top-6">
          <p className="text-label font-semibold text-muted">Work order</p>
          <p className="tabular mt-1 break-all text-title font-semibold text-ink">{workOrderId}</p>
          {state.status === "live" && (
            <p className="mt-1 break-all text-caption text-muted">Asset {state.data.asset_id}</p>
          )}
          <div className="mt-4 border-t border-line pt-4">
            <p className="text-label font-semibold text-ink">Review before use</p>
            <p className="mt-1.5 text-caption leading-relaxed text-muted">The transcription stays linked to this work order, and an engineer reviews it before it is promoted.</p>
          </div>
          <p className="mt-4 rounded-lg bg-surface-2 p-3 text-caption text-muted">State the observed condition, location and timing. Avoid assumptions about the cause.</p>
        </aside>
      </div>
      )}
    </div>
  );
}
