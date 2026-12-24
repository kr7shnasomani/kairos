"use client";

// The recordings and deviation flags still on this device: waiting for a connection, refused, or never submitted.
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { AudioPlayer } from "@/components/audio-player";
import { getToken } from "@/lib/api";
import { Button, Modal, StatusBadge } from "@/components/ui";
import { VOICE_NOTES_CHANGED, removeNote, savedNotes, submitNote, type HeldItem } from "@/lib/voice-notes";

const SHOWN = 5;
/** On a phone the two buttons share a row under the field, at its height. */
const ACTION = "min-h-11 flex-1 sm:min-h-9 sm:flex-none";

/** The signed-in user's saved notes and flags, kept up to date. */
function useVoiceNotes(): HeldItem[] {
  const [notes, setNotes] = useState<HeldItem[]>([]);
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

export function UnsentVoiceNotes({ hide }: { /** The recording or flag on screen above, which is not listed twice. */ hide: number | null }) {
  const notes = useVoiceNotes().filter((n) => n.id !== hide);
  const [all, setAll] = useState(false);
  const [sent, setSent] = useState("");

  if (!notes.length && !sent) return null;
  return (
    <section aria-labelledby="unsent-notes" className="mt-6 border-t border-line pt-5">
      <h2 id="unsent-notes" className="text-subtitle font-semibold text-ink">{notes.length ? "Not Sent Yet" : "Nothing Waiting"}</h2>
      <p role="status" className="mt-1 text-caption text-muted">
        {sent || "Saved on this device. What you submitted is sent when the signal returns or you open Kairos again."}
      </p>
      {notes.length > 0 && (
        <ul className="mt-3 divide-y divide-line border-y border-line">
          {(all ? notes : notes.slice(0, SHOWN)).map((n) => <Row key={n.id} note={n} onSent={setSent} />)}
        </ul>
      )}
      {notes.length > SHOWN && !all && <Button className="mt-3" onClick={() => setAll(true)}>Show all {notes.length}</Button>}
    </section>
  );
}

/** Text the browser wrote on this device, never to be taken for the reviewed transcript. */
export function DeviceDraft({ text }: { text: string }) {
  return (
    <div className="w-full border-l-2 border-line pl-3">
      <p className="text-label font-semibold text-muted">Draft written on this device</p>
      <p className="mt-1 max-h-40 overflow-y-auto whitespace-pre-wrap break-words text-body text-ink">{text}</p>
      <p className="mt-1 text-caption text-muted">Not checked. Kairos writes its own text from the recording, and an engineer reviews that one.</p>
    </div>
  );
}

/** A photo that is still on this device. */
export function LocalPhoto({ photo, alt, className }: { photo: Blob; alt: string; className?: string }) {
  const picture = useRef<HTMLImageElement>(null);
  useEffect(() => {
    const url = URL.createObjectURL(photo);
    // Always a blob: URL. Anything else must never reach the image.
    if (picture.current && url.startsWith("blob:")) picture.current.src = url;
    return () => URL.revokeObjectURL(url);
  }, [photo]);
  // eslint-disable-next-line @next/next/no-img-element -- a file on this device, nothing to optimise
  return <img ref={picture} alt={alt} className={className} />;
}

function Row({ note, onSent }: { note: HeldItem; onSent: (message: string) => void }) {
  const [tag, setTag] = useState(note.target);
  const [busy, setBusy] = useState(false);
  const [asking, setAsking] = useState(false);
  const [failed, setFailed] = useState("");
  const flag = note.kind === "flag" ? note : null;
  // Read once: each reload of the list hands over a new copy of the file, which would stop the playback.
  const [file] = useState(note.kind === "flag" ? note.photo : note.audio);
  const name = flag ? "flag" : "note";
  /** The server has the flag, on this asset: only the photo is left, so there is no tag to correct. */
  const photoOnly = !!flag?.itemId;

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
      if (res.status === "sent") onSent(`The ${photoOnly ? "photo" : name} for ${tag.trim()} was sent.`);
      if (res.status === "duplicate") onSent(`Kairos already had this ${name} for ${tag.trim()}.`);
      if (res.status === "gone") onSent(`This ${name} was already sent or deleted.`);
      if (res.status === "waiting") setFailed(res.reason ?? "There is no connection. Kairos sends it when the signal returns.");
    } catch {
      setFailed(`This device could not save the change. The ${flag ? "flag" : "recording"} is still here: try again.`);
    } finally {
      setBusy(false);
    }
  }

  async function remove() {
    try {
      await removeNote(note.id);
    } catch {
      setAsking(false);
      setFailed(`This device could not delete the ${flag ? "flag" : "recording"}. Try again.`);
    }
  }

  return (
    <li className="flex flex-col gap-3 py-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="text-body font-medium tabular-nums text-ink">{flag ? "Deviation flag" : "Voice note"}, {recorded}</span>
        <StatusBadge tone={note.problem ? "danger" : waiting ? "info" : "caution"}>
          {note.problem ? "Not accepted" : waiting ? (photoOnly ? "Photo waiting to send" : "Waiting to send") : "Not submitted"}
        </StatusBadge>
      </div>
      {(failed || why) && <p role="alert" className="text-body text-danger-ink">{failed || why}</p>}
      {flag ? (
        <div className="flex items-start gap-3">
          {file && <LocalPhoto photo={file} alt="Photo of the deviation" className="size-20 shrink-0 border border-line object-cover" />}
          <p className="line-clamp-4 min-w-0 whitespace-pre-wrap break-words text-body text-ink">{flag.description}</p>
        </div>
      ) : (
        <>
          {file && <AudioPlayer audio={file} label={`Recording from ${recorded}`} />}
          {"draft" in note && note.draft && <DeviceDraft text={note.draft} />}
        </>
      )}
      <div className="flex flex-wrap items-end gap-2">
        {photoOnly ? (
          <p className="min-w-0 basis-full text-caption text-muted sm:flex-1 sm:basis-48">Kairos has the flag on {note.target}. Only its photo is still here.</p>
        ) : (
        <label className="min-w-0 basis-full text-caption font-medium text-ink sm:flex-1 sm:basis-48">
          {flag ? "Asset or tag number, checked when the flag is sent" : "Asset or work order tag"}
          <input
            value={tag}
            onChange={(e) => setTag(e.target.value)}
            disabled={busy}
            autoComplete="off"
            className="mt-1 block min-h-11 w-full rounded-lg border border-line bg-surface px-3 text-[16px] text-ink focus-visible:outline-2 focus-visible:outline-accent sm:min-h-9 sm:text-body"
          />
        </label>
        )}
        <Button variant="primary" className={ACTION} onClick={sendAgain} disabled={busy || !tag.trim()}>{busy ? "Sending…" : "Send"}</Button>
        <Button className={ACTION} onClick={() => setAsking(true)} disabled={busy}>Delete</Button>
      </div>
      {asking && (
        <Modal title={photoOnly ? "Delete This Photo?" : flag ? "Delete This Flag?" : "Delete This Recording?"} onClose={() => setAsking(false)}>
          <p className="text-body text-muted">
            {photoOnly ? "The flag itself stays with Kairos." : `Kairos has not confirmed this ${name}.`} Once deleted here, it cannot be brought back.
          </p>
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
  const items = useVoiceNotes().filter((n) => n.problem);
  const pathname = usePathname();
  const refused = items.length;
  // Both pages list everything that is still here.
  if (!refused || /^\/field\/(voice|deviation)/.test(pathname)) return null;
  const flags = items.filter((n) => n.kind === "flag").length;
  const [one, many] = flags === 0 ? ["A voice note", "voice notes"] : flags === refused ? ["A deviation flag", "deviation flags"] : ["", "notes and flags"];
  return (
    <div role="alert" className="bg-[color-mix(in_srgb,var(--danger)_10%,var(--surface))] px-5 py-2.5 text-body text-danger">
      {refused === 1 ? `${one} was` : `${refused} ${many} were`} not accepted and {refused === 1 ? "is" : "are"} still on this
      device. <Link href={flags === refused ? "/field/deviation" : "/field/voice"} className="font-semibold underline">Correct {refused === 1 ? "it" : "them"}</Link>
    </div>
  );
}
