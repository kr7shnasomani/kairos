"use client";

// Record or upload a voice note and send it for transcription. Shared by the ad-hoc page (the worker
// types the tag) and the work-order page (the tag is the work order), so both get the same states.
import { useState, type ReactNode } from "react";
import { VoiceRecorder } from "@/components/voice-recorder";
import { submitVoiceNote } from "@/lib/api";
import { Button } from "@/components/ui";
import { useMe } from "@/components/use-role";
import { plainError } from "@/lib/utils";
import { Icon } from "@/components/icon";
import { Spinner } from "@/components/skeleton";

type Stage = "record" | "submitting" | "done" | "error";

export function VoiceNoteCapture({ target, children, onRecordAnother }: {
  /** The work order or asset tag the note is filed against; blank keeps Submit disabled. */
  target: string;
  /** Fields shown above the recorder (the ad-hoc page's tag input). */
  children?: ReactNode;
  onRecordAnother?: () => void;
}) {
  const [stage, setStage] = useState<Stage>("record");
  const [blob, setBlob] = useState<Blob | null>(null);
  const [duplicate, setDuplicate] = useState(false);
  const [error, setError] = useState("");
  const me = useMe();

  async function submit() {
    if (!blob || !target) return;
    setStage("submitting");
    try {
      // The server files the note under the signed-in user whatever is sent here.
      const res = await submitVoiceNote(target, blob, me?.email || me?.user_id || "");
      setDuplicate(res.status === "duplicate");
      setStage("done");
    } catch (e) {
      // The server's reason (an unknown tag, a demo fence, a file it refused) is what the worker needs;
      // only a request that never got an answer is a connection problem.
      setError(e instanceof Error ? plainError(e) : "The note could not be sent. Try again.");
      setStage("error");
    }
  }

  function startOver() {
    setBlob(null);
    setError("");
    setStage("record");
  }

  if (stage === "submitting") {
    return (
      <div role="status" className="flex min-h-[200px] flex-col items-center justify-center gap-3">
        <Spinner />
        <p className="text-body text-muted">Uploading…</p>
      </div>
    );
  }

  if (stage === "done") {
    return (
      <div className="flex flex-col items-center py-8 text-center">
        <div className="mx-auto grid size-14 place-items-center rounded-full bg-[color-mix(in_srgb,var(--verified)_12%,transparent)]">
          <Icon name="check" className="size-7 text-verified" />
        </div>
        {/* A duplicate used to read "Transcription is processing" for a note that would never appear. */}
        <h2 className="mt-4 text-title font-semibold">{duplicate ? "Already submitted" : "Submitted"}</h2>
        <p className="mt-2 max-w-sm text-body text-muted">
          {duplicate
            ? "This exact recording is already in the review queue, so it was not transcribed again."
            : "The recording is being transcribed. The text will wait in the review queue until an engineer checks it."}
        </p>
        <Button
          className="mt-4"
          onClick={() => {
            startOver();
            onRecordAnother?.();
          }}
        >
          Record another
        </Button>
      </div>
    );
  }

  if (stage === "error") {
    return (
      <div className="rounded-xl border border-[color-mix(in_srgb,var(--danger)_30%,var(--line))] bg-[color-mix(in_srgb,var(--danger)_8%,var(--surface))] p-4 text-center">
        <p className="text-body font-semibold text-danger">The note was not sent</p>
        <p role="alert" className="mt-1 text-caption text-muted">{error}</p>
        {/* The recording is still here, so a retry sends it again instead of asking for a new one. */}
        <div className="mt-3 flex flex-wrap justify-center gap-2">
          <Button variant="primary" onClick={submit}>Try again</Button>
          <Button onClick={startOver}>Start over</Button>
        </div>
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-5">
      {children}
      <div className="flex flex-col items-center gap-6 py-4">
        <VoiceRecorder onBlob={setBlob} />
        {blob && (
          <Button variant="primary" onClick={submit} disabled={!target} className="h-[52px] w-full text-subtitle sm:h-10">
            {target ? "Submit for transcription" : "Enter a tag to submit"}
          </Button>
        )}
      </div>
    </div>
  );
}
