"use client";

// The recordings still on this device: waiting for a connection, refused, or never submitted.
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import { AudioPlayer } from "@/components/audio-player";
import { getToken } from "@/lib/api";
import { Button, Modal, StatusBadge } from "@/components/ui";
import { VOICE_NOTES_CHANGED, removeNote, savedNotes, submitNote, type VoiceNote } from "@/lib/voice-notes";

const SHOWN = 5;
/** On a phone the two buttons share a row under the field, at its height. */
const ACTION = "min-h-11 flex-1 sm:min-h-9 sm:flex-none";

/** The signed-in user's saved notes, kept up to date. */
function useVoiceNotes(): VoiceNote[] {
  const [notes, setNotes] = useState<VoiceNote[]>([]);
  useEffect(() => {
    let alive = true;
    // A failed read, or a session that ended, keeps the list: an empty one would say the recordings are gone.
    const load = () => void savedNotes().then((n) => { if (alive && getToken()) setNotes(n); }, () => {});
    load();
    window.addEventListener(VOICE_NOTES_CHANGED, load);
    return () => {
      alive = false;
      window.removeEventListener(VOICE_NOTES_CHANGED, load);
    };
  }, []);
  return notes;
}

export function UnsentVoiceNotes({ hide }: { /** The recording on screen above, which is not listed twice. */ hide: number | null }) {
  const notes = useVoiceNotes().filter((n) => n.id !== hide);
  const [all, setAll] = useState(false);
  const [sent, setSent] = useState("");

  if (!notes.length && !sent) return null;
  return (
    <section aria-labelledby="unsent-notes" className="mt-6 border-t border-line pt-5">
      <h2 id="unsent-notes" className="text-subtitle font-semibold text-ink">{notes.length ? "Not Sent Yet" : "Nothing Waiting"}</h2>
      <p role="status" className="mt-1 text-caption text-muted">
        {sent || "Saved on this device. A submitted note is sent when the signal returns or you open Kairos again."}
      </p>
      <ul className="mt-3 divide-y divide-line border-y border-line">
        {(all ? notes : notes.slice(0, SHOWN)).map((n) => <Row key={n.id} note={n} onSent={setSent} />)}
      </ul>
      {notes.length > SHOWN && !all && <Button className="mt-3" onClick={() => setAll(true)}>Show all {notes.length}</Button>}
    </section>
  );
}

function Row({ note, onSent }: { note: VoiceNote; onSent: (message: string) => void }) {
  const [tag, setTag] = useState(note.target);
  const [busy, setBusy] = useState(false);
  const [asking, setAsking] = useState(false);
  const [failed, setFailed] = useState("");
  // Read once: each reload of the list hands over a new copy of the audio, which would stop the playback.
  const [audio] = useState(note.audio);

  const recorded = new Date(note.savedAt).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
  const waiting = note.submitted && !note.problem;
  // What the last try left on the note, which a background send can change: it replaces what this row said before.
  const why = note.problem ?? note.reason;
  const [seen, setSeen] = useState(why);
  if (seen !== why) {
    setSeen(why);
    if (why) setFailed("");
  }

  async function sendAgain() {
    setBusy(true);
    setFailed("");
    onSent("");
    try {
      const res = await submitNote(note.id, tag.trim());
      if (res.status === "sent") onSent(`The note for ${tag.trim()} was sent.`);
      if (res.status === "duplicate") onSent(`Kairos already had this note for ${tag.trim()}.`);
      if (res.status === "gone") onSent("This note was already sent or deleted.");
      if (res.status === "waiting") setFailed(res.reason ?? "There is no connection. Kairos sends it when the signal returns.");
    } catch {
      setFailed("This device could not save the change. The recording is still here: try again.");
    } finally {
      setBusy(false);
    }
  }

  async function remove() {
    try {
      await removeNote(note.id);
    } catch {
      setAsking(false);
      setFailed("This device could not delete the recording. Try again.");
    }
  }

  return (
    <li className="flex flex-col gap-3 py-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="text-body font-medium tabular-nums text-ink">{recorded}</span>
        <StatusBadge tone={note.problem ? "danger" : waiting ? "info" : "caution"}>
          {note.problem ? "Not accepted" : waiting ? "Waiting to send" : "Not submitted"}
        </StatusBadge>
      </div>
      {(failed || why) && <p role="alert" className="text-body text-danger-ink">{failed || why}</p>}
      <AudioPlayer audio={audio} label={`Recording from ${recorded}`} />
      <div className="flex flex-wrap items-end gap-2">
        <label className="min-w-0 basis-full text-caption font-medium text-ink sm:flex-1 sm:basis-48">
          Asset or work order tag
          <input
            value={tag}
            onChange={(e) => setTag(e.target.value)}
            disabled={busy}
            autoComplete="off"
            className="mt-1 block min-h-11 w-full rounded-lg border border-line bg-surface px-3 text-[16px] text-ink focus-visible:outline-2 focus-visible:outline-accent sm:min-h-9 sm:text-body"
          />
        </label>
        <Button variant="primary" className={ACTION} onClick={sendAgain} disabled={busy || !tag.trim()}>{busy ? "Sending…" : "Send"}</Button>
        <Button className={ACTION} onClick={() => setAsking(true)} disabled={busy}>Delete</Button>
      </div>
      {asking && (
        <Modal title="Delete This Recording?" onClose={() => setAsking(false)}>
          <p className="text-body text-muted">Kairos has not confirmed this note. Once deleted here, it cannot be brought back.</p>
          <div className="mt-5 flex flex-wrap justify-end gap-2">
            <Button onClick={() => setAsking(false)}>Keep it</Button>
            <Button variant="danger" onClick={remove}>Delete</Button>
          </div>
        </Modal>
      )}
    </li>
  );
}

/** Told on every page: a note sent in the background can be refused while its author is somewhere else. */
export function RefusedNotesBanner() {
  const refused = useVoiceNotes().filter((n) => n.problem).length;
  const pathname = usePathname();
  if (!refused || pathname.startsWith("/field/voice")) return null;
  return (
    <div role="alert" className="bg-[color-mix(in_srgb,var(--danger)_10%,var(--surface))] px-5 py-2.5 text-body text-danger">
      {refused === 1 ? "A voice note was" : `${refused} voice notes were`} not accepted and {refused === 1 ? "is" : "are"} still on this
      device. <Link href="/field/voice" className="font-semibold underline">Correct {refused === 1 ? "it" : "them"}</Link>
    </div>
  );
}
