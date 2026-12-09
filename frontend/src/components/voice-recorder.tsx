"use client";
import { useEffect, useRef, useState } from "react";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui";

import { Icon } from "@/components/icon";
type State = "idle" | "recording" | "stopped";
/** Why the microphone path is closed: the person refused it, the device has none, or the browser cannot record. */
type MicProblem = "denied" | "missing" | "unsupported";
const MAX_MB = 10;

const MIC_PROBLEM: Record<MicProblem, string> = {
  denied: "The microphone is blocked. Allow it in your browser's site settings and try again, or upload a recording.",
  missing: "No microphone was found on this device. Upload a recording instead.",
  unsupported: "This browser cannot record audio. Upload a recording instead.",
};

interface Props {
  /** The recording to submit, or null when there is none (cleared on Re-record and on a new recording). */
  onBlob: (blob: Blob | null) => void;
  disabled?: boolean;
}

export function VoiceRecorder({ onBlob, disabled }: Props) {
  const [state, setState] = useState<State>("idle");
  const [seconds, setSeconds] = useState(0);
  const [blob, setBlob] = useState<Blob | null>(null);
  const [micProblem, setMicProblem] = useState<MicProblem | null>(null);
  const [fileProblem, setFileProblem] = useState<string | null>(null);
  const [announce, setAnnounce] = useState("");
  const [audioUrl, setAudioUrl] = useState<string | null>(null);
  const mediaRef = useRef<MediaRecorder | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const timerRef = useRef<ReturnType<typeof setInterval> | null>(null);

  useEffect(
    () => () => {
      if (timerRef.current) clearInterval(timerRef.current);
      mediaRef.current?.stop();
    },
    [],
  );

  // One object URL per blob, revoked on replacement/unmount — avoids leaking a
  // blob: URL on every render (createObjectURL is not idempotent).
  useEffect(() => {
    if (!blob) {
      // eslint-disable-next-line react-hooks/set-state-in-effect -- clearing the URL for an external Blob resource, not derived React state
      setAudioUrl(null);
      return;
    }
    const url = URL.createObjectURL(blob);
    // Defensive: an object URL is always a `blob:` URL. Refuse anything else before it
    // can reach the <audio src> sink, so no non-blob scheme can ever be rendered.
    setAudioUrl(url.startsWith("blob:") ? url : null);
    return () => URL.revokeObjectURL(url);
  }, [blob]);

  // The parent renders Submit from its own copy of the recording, so every clear goes through it too:
  // a Re-record used to leave Submit on screen holding the recording just thrown away.
  function clear() {
    setBlob(null);
    onBlob(null);
    setSeconds(0);
    setFileProblem(null);
  }

  async function startRecording() {
    clear();
    setMicProblem(null);
    if (typeof MediaRecorder === "undefined" || !navigator.mediaDevices?.getUserMedia) {
      setMicProblem("unsupported");
      return;
    }
    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch (err) {
      const name = err instanceof DOMException ? err.name : "";
      setMicProblem(name === "NotFoundError" || name === "OverconstrainedError" ? "missing" : name === "NotAllowedError" || name === "SecurityError" ? "denied" : "unsupported");
      return;
    }
    const mr = new MediaRecorder(stream);
    chunksRef.current = [];
    mr.ondataavailable = (e) => {
      if (e.data.size > 0) chunksRef.current.push(e.data);
    };
    mr.onstop = () => {
      stream.getTracks().forEach((t) => t.stop());
      setAnnounce("Recording stopped.");
      const b = new Blob(chunksRef.current, { type: mr.mimeType || "audio/webm" });
      if (b.size > MAX_MB * 1024 * 1024) {
        setFileProblem(`The recording is over ${MAX_MB} MB. Record a shorter clip.`);
        setState("idle");
        return;
      }
      setBlob(b);
      onBlob(b);
      setState("stopped");
    };
    mr.start(250);
    mediaRef.current = mr;
    setState("recording");
    setAnnounce("Recording started.");
    timerRef.current = setInterval(() => setSeconds((s) => s + 1), 1000);
  }

  function acceptFile(f: File | undefined) {
    if (!f) return;
    clear();
    // `accept` only steers the picker; any file can still be chosen.
    if (!f.type.startsWith("audio/")) {
      setFileProblem("That is not an audio file. Choose a WAV, MP3, M4A, AAC, OGG or WEBM recording.");
      return;
    }
    if (f.size > MAX_MB * 1024 * 1024) {
      setFileProblem(`The file is over ${MAX_MB} MB. Choose a shorter recording.`);
      return;
    }
    setBlob(f);
    onBlob(f);
    setState("stopped");
  }

  function stopRecording() {
    if (timerRef.current) {
      clearInterval(timerRef.current);
      timerRef.current = null;
    }
    mediaRef.current?.stop();
    mediaRef.current = null;
  }

  function reset() {
    setState("idle");
    clear();
  }

  const mm = String(Math.floor(seconds / 60)).padStart(2, "0");
  const ss = String(seconds % 60).padStart(2, "0");

  const upload = (
    <label
      className={cn(
        "inline-flex min-h-11 items-center gap-1.5 rounded-lg px-3 text-body font-medium text-link underline focus-within:outline-2 focus-within:outline-offset-2 focus-within:outline-accent sm:min-h-9",
        disabled ? "pointer-events-none opacity-50" : "cursor-pointer hover:no-underline",
      )}
    >
      <Icon name="upload-simple" size={16} />
      {micProblem ? "Upload a recording" : "or upload a recording"}
      <input
        type="file"
        accept="audio/*"
        className="sr-only"
        disabled={disabled}
        onChange={(e) => {
          acceptFile(e.target.files?.[0]);
          e.target.value = "";
        }}
      />
    </label>
  );

  return (
    <div className="flex w-full flex-col items-center gap-4">
      <p className="sr-only" aria-live="polite">{announce}</p>

      {state === "idle" && micProblem && (
        <div className="flex w-full max-w-sm flex-col items-center gap-3 text-center">
          <p role="alert" className="text-body text-muted">{MIC_PROBLEM[micProblem]}</p>
          <div className="flex flex-wrap items-center justify-center gap-2">
            {micProblem !== "unsupported" && (
              <Button onClick={startRecording} disabled={disabled}>Try the microphone again</Button>
            )}
            {upload}
          </div>
        </div>
      )}

      {state === "idle" && !micProblem && (
        <>
          <button
            type="button"
            onClick={startRecording}
            disabled={disabled}
            aria-label="Start voice recording"
            className={cn(
              "grid size-16 place-items-center rounded-full transition-transform focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent active:scale-95",
              disabled
                ? "cursor-not-allowed bg-line text-muted"
                : "bg-danger text-on-danger transition-colors hover:brightness-90",
            )}
          >
            <Icon name="microphone" className="size-7" />
          </button>
          {/* A desktop without a microphone (or a browser that never answers the permission prompt) had
              no way to submit a note at all: the upload path only appeared after an explicit denial. */}
          {upload}
        </>
      )}

      {state === "recording" && (
        <div className="flex flex-col items-center gap-3">
          {/* Not a live region: announced every second, it drowned out everything else. */}
          <span className="tabular text-display font-semibold text-danger">
            {mm}:{ss}
          </span>
          <div className="size-3 animate-pulse rounded-full bg-danger" aria-hidden="true" />
          <button
            type="button"
            onClick={stopRecording}
            aria-label="Stop recording"
            className="grid size-14 place-items-center rounded-full border-4 border-danger bg-surface transition-transform focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent active:scale-95"
          >
            <span className="size-5 rounded-sm bg-danger" aria-hidden="true" />
          </button>
          <span className="text-caption text-muted">Tap the square to stop</span>
        </div>
      )}

      {state === "stopped" && blob && audioUrl && (
        <div className="flex w-full max-w-xs flex-col items-center gap-3">
          <audio
            controls
            src={audioUrl}
            className="w-full rounded-lg"
            aria-label="Playback of your recording"
          />
          <Button variant="ghost" onClick={reset}>
            Re-record
          </Button>
        </div>
      )}

      {fileProblem && (
        <p role="alert" className="text-center text-body text-danger">
          {fileProblem}
        </p>
      )}
    </div>
  );
}
