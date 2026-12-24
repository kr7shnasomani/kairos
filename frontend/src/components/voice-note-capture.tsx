"use client";

// Record or upload a voice note and send it for transcription. Shared by the ad-hoc page (the worker
// types the tag) and the work-order page (the tag is the work order), so both get the same states.
//
// The recording is stored on the device while it is being made, before anything is sent, so a dead zone, a
// closed app or a refused tag cannot lose it (lib/voice-notes.ts).
import { useEffect, useRef, useState, type ReactNode } from "react";
import { VoiceRecorder } from "@/components/voice-recorder";
import { DeviceDraft, UnsentVoiceNotes } from "@/components/unsent-voice-notes";
import { getToken, submitVoiceNote, tokenUserId } from "@/lib/api";
import { VOICE_NOTES_CHANGED, VOICE_NOTE_SENT, growNote, removeNote, saveNote, savedNotes, submitNote, type SentNote } from "@/lib/voice-notes";
import { Button } from "@/components/ui";
import { plainError } from "@/lib/utils";
import { Icon } from "@/components/icon";
import { Spinner } from "@/components/skeleton";

type Stage = "record" | "submitting" | "done" | "saved" | "error";

/** The copy on this device. Not `whole` when the device filled up while recording: it then holds only the start. */
type Copy = { id: number | null; whole: boolean };
const NO_COPY: Copy = { id: null, whole: false };

/** The only copy is the one on screen. */
const UNSAVED = "This device could not save the recording. Keep this screen open until it is sent.";

interface Props {
  /** The work order or asset tag the note is filed against; blank keeps Submit disabled. */
  target: string;
  /** Fields shown above the recorder (the ad-hoc page's tag input). */
  children?: ReactNode;
  onRecordAnother?: () => void;
}

export function VoiceNoteCapture(props: Props) {
  /** The saved copy of the recording on screen, which the list below leaves out. */
  const [current, setCurrent] = useState<number | null>(null);
  return (
    <>
      <Capture {...props} onSaved={setCurrent} />
      <UnsentVoiceNotes hide={current} />
    </>
  );
}

function Capture({ target, children, onRecordAnother, onSaved }: Props & { onSaved: (id: number | null) => void }) {
  const [stage, setStage] = useState<Stage>("record");
  const [blob, setBlob] = useState<Blob | null>(null);
  const [duplicate, setDuplicate] = useState(false);
  const [error, setError] = useState("");
  /** Why the server refused the note, once it is in the list. */
  const [problem, setProblem] = useState("");
  const [unsaved, setUnsaved] = useState(false);
  // Read when the page opens: a session that ends during a recording must not leave it without an owner.
  const [author] = useState(() => tokenUserId(getToken()));
  const saved = useRef<Promise<Copy> | null>(null);
  const [draft, setDraft] = useState("");
  const latestDraft = useRef("");
  /** The whole recording while it is on screen: the last words of the draft arrive after it. */
  const finished = useRef<Blob | null>(null);
  // The recorder calls back with the function it was given when recording began; the tag may be typed since.
  const latestTarget = useRef(target);
  useEffect(() => { latestTarget.current = target; }, [target]);

  /** The note this card reports on once it is in the list, where it can be sent, refused, corrected or deleted. */
  const following = useRef<number | null>(null);
  useEffect(() => {
    const onSent = (e: Event) => {
      const { id, duplicate } = (e as CustomEvent<SentNote>).detail;
      if (id !== following.current) return;
      following.current = null;
      setDuplicate(duplicate);
      setStage("done");
    };
    const onChange = async () => {
      const id = following.current;
      if (id === null) return;
      const notes = await savedNotes().catch(() => null);
      // An ended session reads as an empty list, which is not a deletion.
      if (!notes || following.current !== id || tokenUserId(getToken()) !== author) return;
      const note = notes.find((n) => n.id === id);
      if (note) {
        setProblem(note.problem ?? "");
        setError(note.reason ?? "");
        return;
      }
      following.current = null;
      setBlob(null);
      setStage("record");
    };
    window.addEventListener(VOICE_NOTE_SENT, onSent);
    window.addEventListener(VOICE_NOTES_CHANGED, onChange);
    return () => {
      window.removeEventListener(VOICE_NOTE_SENT, onSent);
      window.removeEventListener(VOICE_NOTES_CHANGED, onChange);
    };
  }, [author]);

  // Leaving now would lose the only copy, so the browser asks first.
  useEffect(() => {
    if (!unsaved) return;
    const ask = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener("beforeunload", ask);
    return () => window.removeEventListener("beforeunload", ask);
  }, [unsaved]);

  function drafted(text: string) {
    latestDraft.current = text;
    setDraft(text);
    if (finished.current) store(finished.current);
  }

  function record(next: Blob | null) {
    finished.current = next;
    setBlob(next);
    setUnsaved(false);
    if (next) return store(next);
    latestDraft.current = "";
    setDraft("");
    void saved.current?.then(({ id }) => (id === null ? undefined : removeNote(id))).catch(() => {});
    saved.current = null;
    onSaved(null);
  }

  /** Keep what was recorded so far: a new note first, then the same one, longer. */
  function store(audio: Blob) {
    const before = saved.current;
    const copy = (async (): Promise<Copy> => {
      const { id } = (await before) ?? NO_COPY;
      try {
        const words = latestDraft.current || undefined;
        if (id !== null && (await growNote(id, audio, latestTarget.current, words))) return { id, whole: true };
        return { id: await saveNote(audio, latestTarget.current, author, words), whole: true };
      } catch {
        return { id, whole: false };
      }
    })();
    saved.current = copy;
    void copy.then(({ id, whole }) => {
      if (saved.current !== copy) return;
      onSaved(id);
      setUnsaved(!whole);
    });
  }

  async function submit() {
    if (!blob || !target) return;
    finished.current = null; // words that arrive from here are too late: the note is on its way
    setStage("submitting");
    try {
      const { id, whole } = (await saved.current) ?? NO_COPY;
      const res = id === null || !whole ? null : await submitNote(id, target).catch(() => null); // storage failed
      if (res && res.status !== "gone") {
        saved.current = null; // from here the note belongs to the list, or is with the server
        onSaved(null);
        setDuplicate(res.status === "duplicate");
        const inList = res.status === "waiting" || res.status === "refused";
        following.current = inList ? id : null;
        setError(res.status === "waiting" ? res.reason ?? "" : "");
        setProblem(res.status === "refused" ? res.problem : "");
        setStage(inList ? "saved" : "done");
        return;
      }
      // No copy on the device to send from, so this screen holds the recording: send it straight from here.
      if (res) setUnsaved(true);
      if (tokenUserId(getToken()) !== author) throw new Error("Your session has ended. Sign in again to send it."); // never under someone else's name
      const direct = await submitVoiceNote(target, blob, undefined, latestDraft.current || undefined);
      if (id !== null) void removeNote(id).catch(() => {});
      setUnsaved(false);
      setDuplicate(direct.status === "duplicate");
      setStage("done");
    } catch (e) {
      // The server's reason (an unknown tag, a demo fence, a file it refused) is what the worker needs;
      // only a request that never got an answer is a connection problem.
      setError(e instanceof Error ? plainError(e) : "The note could not be sent. Try again.");
      setStage("error");
    }
  }

  function startOver() {
    saved.current = null; // a copy that was not sent shows in the list from here
    following.current = null; // it goes out on its own: that must not close the next recording
    onSaved(null);
    setUnsaved(false);
    setBlob(null);
    latestDraft.current = "";
    setDraft("");
    setError("");
    setStage("record");
  }

  const another = (
    <Button
      className="mt-4"
      onClick={() => {
        startOver();
        onRecordAnother?.();
      }}
    >
      Record another
    </Button>
  );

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
        {another}
      </div>
    );
  }

  if (stage === "saved") {
    return (
      <div role="status" className="flex flex-col items-center py-8 text-center">
        <h2 className="text-title font-semibold">{problem ? "The note was not accepted" : "Saved on this device"}</h2>
        <p className="mt-2 max-w-sm text-body text-muted">
          {problem
            ? `${problem}. The recording is kept below, so you can correct it and send it again.`
            : `It has not been sent yet. ${error && `${error.replace(/\.$/, "")}. `}Kairos sends it when the signal returns or you open the app again.`}
        </p>
        {another}
      </div>
    );
  }

  if (stage === "error") {
    return (
      <div className="flex flex-col gap-5">
      {children /* the tag field: a refused tag is corrected here when the recording is only on this screen */}
      <div className="rounded-xl border border-[color-mix(in_srgb,var(--danger)_30%,var(--line))] bg-[color-mix(in_srgb,var(--danger)_8%,var(--surface))] p-4 text-center">
        <p className="text-body font-semibold text-danger">The note was not sent</p>
        <p role="alert" className="mt-1 text-caption text-muted">{error}</p>
        {unsaved && <p className="mt-1 text-caption text-muted">{UNSAVED}</p>}
        <div className="mt-3 flex flex-wrap justify-center gap-2">
          <Button variant="primary" onClick={submit} disabled={!target}>Try again</Button>
          <Button onClick={startOver}>Start over</Button>
        </div>
      </div>
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-5">
      {children}
      <div className="flex flex-col items-center gap-6 py-4">
        <VoiceRecorder onBlob={record} onPart={store} onDraft={drafted} />
        {draft && <DeviceDraft text={draft} />}
        {unsaved && <p role="alert" className="text-center text-body text-danger-ink">{UNSAVED}</p>}
        {blob && (
          <Button variant="primary" onClick={submit} disabled={!target} className="h-[52px] w-full text-subtitle sm:h-10">
            {target ? "Submit for transcription" : "Enter a tag to submit"}
          </Button>
        )}
      </div>
    </div>
  );
}
