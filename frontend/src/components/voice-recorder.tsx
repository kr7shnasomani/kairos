"use client";
import { useEffect, useRef, useState } from "react";
import { AudioPlayer, clock } from "@/components/audio-player";
import { Button } from "@/components/ui";
import { deviceSpeech, installSpeech, writeDraft, type DeviceSpeech } from "@/lib/device-speech";

import { Icon } from "@/components/icon";
type State = "idle" | "recording" | "stopped";
/** Why the microphone path is closed: the person refused it, the device has none, or the browser cannot record. */
type MicProblem = "denied" | "missing" | "unsupported";
const MAX_MB = 10;
/** How often a recording in progress is handed over to be saved. */
const PART_MS = 5000;

const MIC_PROBLEM: Record<MicProblem, string> = {
  denied: "The microphone is blocked. Allow it in your browser's site settings and try again, or upload a recording.",
  missing: "No microphone was found on this device. Upload a recording instead.",
  unsupported: "This browser cannot record audio. Upload a recording instead.",
};

/** Stacked on a phone, side by side on a wider screen. */
const ACTION = "min-h-11 sm:flex-1";

interface Props {
  /** The recording to submit, or null when there is none (cleared on Re-record and on a new recording). */
  onBlob: (blob: Blob | null) => void;
  /** What was recorded so far, every few seconds, so an app that is closed meanwhile loses only the end. */
  onPart?: (blob: Blob) => void;
  /** The words so far, where this browser can write them down on the device; the last ones come after `onBlob`. */
  onDraft?: (text: string) => void;
  disabled?: boolean;
}

export function VoiceRecorder({ onBlob, onPart, onDraft, disabled: locked }: Props) {
  // The permission prompt can stay open for a while: a second tap started a second recorder on top of the first.
  const [starting, setStarting] = useState(false);
  const disabled = locked || starting;
  const [state, setState] = useState<State>("idle");
  const [seconds, setSeconds] = useState(0);
  const [blob, setBlob] = useState<Blob | null>(null);
  const [micProblem, setMicProblem] = useState<MicProblem | null>(null);
  const [fileProblem, setFileProblem] = useState<string | null>(null);
  const [announce, setAnnounce] = useState("");
  const mediaRef = useRef<MediaRecorder | null>(null);
  const mountedRef = useRef(true);
  const fileRef = useRef<HTMLInputElement>(null);
  const [speech, setSpeech] = useState<DeviceSpeech | null>(null);
  const [fetching, setFetching] = useState<"no" | "yes" | "failed">("no");

  useEffect(() => {
    let alive = true;
    void deviceSpeech().then((s) => { if (alive) setSpeech(s); }, () => {});
    return () => { alive = false; };
  }, []);

  async function fetchPack(lang: string) {
    setFetching("yes");
    const done = await installSpeech(lang);
    if (!mountedRef.current) return;
    setFetching(done ? "no" : "failed");
    if (done) setSpeech({ lang, ready: true });
  }

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      mediaRef.current?.stop();
    };
  }, []);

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
    setStarting(true);
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch (err) {
      const name = err instanceof DOMException ? err.name : "";
      setMicProblem(name === "NotFoundError" || name === "OverconstrainedError" ? "missing" : name === "NotAllowedError" || name === "SecurityError" ? "denied" : "unsupported");
      return;
    } finally {
      setStarting(false);
    }
    // Allowed only after the page was left: do not record where nobody can stop it.
    if (!mountedRef.current) return stream.getTracks().forEach((t) => t.stop());
    let mr: MediaRecorder;
    try {
      mr = new MediaRecorder(stream);
      mr.start(250);
    } catch {
      stream.getTracks().forEach((t) => t.stop()); // or the microphone stays on with nothing on screen to stop it
      setMicProblem("unsupported");
      return;
    }
    const stopDraft = onDraft && speech?.ready ? writeDraft(stream.getAudioTracks()[0], speech.lang, onDraft) : null;
    const began = Date.now();
    // Read from the clock, not counted: a phone in the background skips ticks.
    const timer = setInterval(() => setSeconds((Date.now() - began) / 1000), 1000);
    const chunks: Blob[] = [];
    const soFar = () => new Blob(chunks, { type: mr.mimeType || "audio/webm" });
    let size = 0;
    let handedOver = began;
    mr.ondataavailable = (e) => {
      if (e.data.size > 0) chunks.push(e.data);
      size += e.data.size;
      if (mr.state !== "recording") return;
      // Stopped and kept: a recording over the limit used to be thrown away. The server takes more than this.
      if (size >= MAX_MB * 1024 * 1024) {
        stopRecording();
        setFileProblem(`The recording reached ${MAX_MB} MB and was stopped. Record the rest as a second note.`);
      } else if (Date.now() - handedOver >= PART_MS) {
        handedOver = Date.now();
        onPart?.(soFar());
      }
    };
    mr.onstop = () => {
      clearInterval(timer);
      stopDraft?.();
      stream.getTracks().forEach((t) => t.stop());
      setAnnounce("Recording stopped.");
      const b = soFar();
      if (!b.size) {
        setFileProblem("Nothing was recorded. Check the microphone and try again.");
        setState("idle");
        return;
      }
      // Still the current recorder: nobody pressed Stop.
      if (mediaRef.current === mr) setFileProblem("The microphone was disconnected and the recording stopped. What was recorded is kept.");
      setBlob(b);
      onBlob(b);
      setState("stopped");
    };
    mediaRef.current = mr;
    setState("recording");
    setAnnounce("Recording started.");
  }

  function acceptFile(f: File | undefined) {
    if (!f) return;
    clear();
    // `accept` only steers the picker; any file can still be chosen.
    if (!f.type.startsWith("audio/")) {
      setFileProblem("That is not an audio file. Choose a WAV, MP3, M4A, AAC, OGG or WEBM recording.");
      return;
    }
    if (!f.size) {
      setFileProblem("That file is empty. Choose another recording.");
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
    mediaRef.current?.stop();
    mediaRef.current = null;
  }

  function reset() {
    setState("idle");
    clear();
  }

  const upload = (
    <>
      <Button className={ACTION} onClick={() => fileRef.current?.click()} disabled={disabled}>
        <Icon name="upload-simple" /> Upload a recording
      </Button>
      <input
        ref={fileRef}
        type="file"
        accept="audio/*"
        className="hidden"
        aria-label="Recording file"
        onChange={(e) => {
          acceptFile(e.target.files?.[0]);
          e.target.value = "";
        }}
      />
    </>
  );

  return (
    <div className="flex w-full flex-col items-center gap-4">
      <p className="sr-only" aria-live="polite">{announce}</p>

      {state === "idle" && micProblem && <p role="alert" className="max-w-sm text-center text-body text-muted">{MIC_PROBLEM[micProblem]}</p>}

      {/* Upload is always offered: a desktop without a microphone, or a browser that never answers the
          permission prompt, had no other way to submit a note. */}
      {state === "idle" && (
        <div className="flex w-full flex-col gap-2 sm:flex-row">
          {micProblem !== "unsupported" && (
            <Button variant="primary" className={ACTION} onClick={startRecording} disabled={disabled}>
              <Icon name="microphone" /> {micProblem ? "Try the microphone again" : "Start recording"}
            </Button>
          )}
          {upload}
        </div>
      )}
      {state === "idle" && onDraft && speech && !speech.ready && (
        <div className="flex w-full flex-col gap-2 border border-line p-3 text-caption text-muted sm:flex-row sm:items-center">
          <p role="status" className="min-w-0 flex-1">
            {fetching === "failed"
              ? "The browser could not fetch the language pack. You can record without it."
              : "This browser can write a draft of your words while you speak. It works on this device and sends the sound nowhere, but needs a language pack first."}
          </p>
          <Button className="shrink-0" disabled={fetching === "yes"} onClick={() => fetchPack(speech.lang)}>
            {fetching === "yes" ? "Fetching…" : fetching === "failed" ? "Try again" : "Get the language pack"}
          </Button>
        </div>
      )}

      {/* The same box as the player that follows it, so nothing moves on Stop. */}
      {state === "recording" && (
        <div className="flex min-h-11 w-full items-center border border-line bg-surface">
          <button
            type="button"
            onClick={stopRecording}
            aria-label="Stop recording"
            className="fill-hover flex h-11 shrink-0 items-center gap-2 border-r border-line px-4 text-body font-semibold text-ink focus-visible:outline-2 focus-visible:outline-accent"
          >
            <span className="size-3 bg-danger" aria-hidden="true" /> Stop
          </button>
          <span className="flex flex-1 items-center gap-2 px-4 text-body text-ink">
            <span className="size-2 animate-pulse rounded-full bg-danger" aria-hidden="true" /> Recording
          </span>
          {/* Not a live region: announced every second, it drowned out everything else. */}
          <span className="tabular pr-3 text-body font-semibold text-ink">{clock(seconds)}</span>
        </div>
      )}

      {state === "stopped" && blob && (
        <div className="flex w-full flex-col items-center gap-3">
          <AudioPlayer audio={blob} label="Your recording" />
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
