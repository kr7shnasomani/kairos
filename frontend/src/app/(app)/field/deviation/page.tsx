"use client";

// Field form to flag a physical deviation from the P&ID. While the flag is open the asset's briefs
// are held: the unread ones already out, and any assembled afterwards (`brief_engine.deliver`).
//
// Saved on the device before it is sent, like a voice note, so a dead zone or a refused tag cannot lose it.
import { useEffect, useRef, useState } from "react";
import { getToken, postDeviationFlag, postDeviationPhoto, tokenUserId, type RaisedFlag } from "@/lib/api";
import { LocalPhoto, UnsentVoiceNotes } from "@/components/unsent-voice-notes";
import { Button, PageHeader } from "@/components/ui";
import { useOnline } from "@/components/use-online";
import { shrinkPhoto } from "@/lib/photo";
import { SIGN_IN_AGAIN, followItem, saveFlag, submitNote, type FlagFields } from "@/lib/voice-notes";
import { plainError } from "@/lib/utils";
import { plural } from "@/lib/labels";

import { Icon } from "@/components/icon";

const MAX_DESCRIPTION = 4000; // models/event.py DeviationFlagEvent
const INPUT = "mt-1.5 w-full rounded-xl border border-line bg-surface px-4 text-[16px] outline-none transition-colors focus-visible:border-accent sm:text-body";

/** A flag, or only its photo, that is in the list below: what the last try said about it. */
interface Kept { id: number; problem?: string; reason?: string; photoOnly?: boolean }

const sentence = (text: string) => `${text.replace(/\.$/, "")}.`;

export default function DeviationPage() {
  const [assetId, setAssetId] = useState("");
  const [description, setDescription] = useState("");
  const [topology, setTopology] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");
  const [raised, setRaised] = useState<RaisedFlag | null>(null);
  const [photo, setPhoto] = useState<Blob | null>(null);
  const [photoBusy, setPhotoBusy] = useState(false);
  const [photoError, setPhotoError] = useState("");
  /** This flag's copy on the device while it is still in the form. */
  const [copy, setCopy] = useState<number | null>(null);
  const [kept, setKept] = useState<Kept | null>(null);
  const [allSent, setAllSent] = useState(false);
  const flagId = useRef("");
  // Read when the page opens: a session that ends while the form is filled in must not leave the flag without an owner.
  const [author] = useState(() => tokenUserId(getToken()));
  const stillMe = () => tokenUserId(getToken()) === author;
  const online = useOnline();
  const ready = !!assetId.trim() && !!description.trim() && !photoBusy;

  const keptId = kept?.id;
  useEffect(() => {
    if (keptId === undefined) return;
    return followItem(
      keptId,
      (sent) => {
        setKept(null);
        if (sent.raised) setRaised(sent.raised);
        setAllSent(true);
      },
      (item) => {
        if (!item) return setKept(null); // deleted from the list
        setKept({ id: keptId, problem: item.problem, reason: item.reason, photoOnly: item.kind === "flag" && !!item.itemId });
      },
    );
  }, [keptId]);

  // What only this screen holds: a form not sent yet, or the photo of a flag that could not be stored.
  const unsent = raised
    ? !!photo && !allSent && !kept
    : !kept && !allSent && !!(assetId.trim() || description.trim() || topology.trim() || photo);
  useEffect(() => {
    if (!unsent) return;
    const ask = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener("beforeunload", ask);
    return () => window.removeEventListener("beforeunload", ask);
  }, [unsent]);

  async function addPhoto(file: File | undefined) {
    if (!file) return;
    setPhotoBusy(true);
    setPhotoError("");
    try {
      setPhoto(await shrinkPhoto(file));
    } catch (err) {
      setPhotoError((err as Error).message);
    } finally {
      setPhotoBusy(false);
    }
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!ready) return;
    setSubmitting(true);
    setError("");
    flagId.current ||= crypto.randomUUID();
    const flag: FlagFields = {
      flagId: flagId.current,
      target: assetId.trim(),
      description: description.trim(),
      topology: topology.trim() || undefined,
      photo: photo ?? undefined,
    };
    let id = copy;
    try {
      id = await saveFlag(flag, copy, author).catch(() => null);
      let res = id === null ? null : await submitNote(id, flag.target).catch(() => null); // storage failed
      if (res?.status === "gone" && !stillMe()) res = { status: "waiting", reason: SIGN_IN_AGAIN };
      if (id === null || !res) return await sendFromHere(flag);
      if (res.status === "gone") throw new Error("This flag was already sent or deleted on this device.");
      if (res.status === "refused" && !res.raised) {
        setCopy(id); // corrected and sent again from this form
        setError(res.problem);
        return;
      }
      setCopy(null); // from here it is with the server, or in the list
      if (res.raised) setRaised(res.raised);
      if (res.status === "waiting") setKept({ id, reason: res.reason, photoOnly: !!res.raised });
      else if (res.status === "refused") setKept({ id, problem: res.problem, photoOnly: true });
      else setAllSent(true);
    } catch (err) {
      // The server's reason (an unknown asset, the demo fence) is what the worker needs to fix the form.
      const reason = err instanceof Error ? plainError(err) : "The flag was not raised. Try again.";
      setError(id === null ? `${sentence(reason)} This device could not save the flag either: keep this screen open until it is sent.` : reason);
    } finally {
      setSubmitting(false);
    }
  }

  /** No copy on the device to send from, so this screen holds the only one. */
  async function sendFromHere(flag: FlagFields) {
    if (!stillMe()) throw new Error("Your session has ended. Sign in again in another tab, then raise the flag from here.");
    const sent = await postDeviationFlag({
      asset_id: flag.target, description: flag.description, affected_topology_path: flag.topology, flag_id: flag.flagId,
    });
    setRaised(sent);
    if (flag.photo) await sendPhotoFromHere(sent.item_id, flag.photo);
    else setAllSent(true);
  }

  async function sendPhotoFromHere(itemId: string, file: Blob) {
    setPhotoBusy(true);
    setPhotoError("");
    try {
      await postDeviationPhoto(itemId, file);
      setAllSent(true);
    } catch (err) {
      setPhotoError(sentence(plainError(err as Error)));
    } finally {
      setPhotoBusy(false);
    }
  }

  function flagAnother() {
    setRaised(null);
    setKept(null);
    setCopy(null);
    setAllSent(false);
    setPhoto(null);
    setPhotoError("");
    setError("");
    flagId.current = "";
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
            {photo && (
              <div role="status" className="mx-auto mt-4 flex max-w-md flex-col items-center gap-2 text-caption text-muted">
                <LocalPhoto photo={photo} alt="Photo of the deviation" className="max-h-48 max-w-full border border-line" />
                {allSent
                  ? "The photo is with the flag."
                  : kept?.problem
                    ? `The photo was not accepted: ${sentence(kept.problem)} It is kept below.`
                    : kept
                      ? "The photo is still on this device. Kairos sends it when the signal returns or you open the app again."
                      : photoBusy
                        ? "Sending the photo…"
                        : `The photo was not sent. ${photoError} It is only on this screen: keep it open until the photo is sent.`}
                {!allSent && !kept && !photoBusy && <Button onClick={() => sendPhotoFromHere(raised.item_id, photo)}>Send the photo again</Button>}
              </div>
            )}
            <Button className="mt-5" onClick={flagAnother}>Flag another</Button>
          </section>
        ) : kept || allSent ? (
          <section aria-label="Flag saved" role="status" className="rounded-2xl border border-line bg-surface px-5 py-8 text-center shadow-sm sm:px-8">
            <h2 className="text-title font-semibold">
              {allSent ? "Deviation flag sent" : kept?.photoOnly ? "The flag is with Kairos" : kept?.problem ? "The flag was not accepted" : "Saved on this device"}
            </h2>
            <p className="mx-auto mt-3 max-w-md text-body leading-relaxed text-muted">
              {allSent
                ? "Kairos holds the asset's briefs until an engineer resolves the flag."
                : kept?.photoOnly
                  ? "Its photo is still on this device, in the list below."
                  : kept?.problem
                    ? `${sentence(kept.problem)} Nothing you wrote is lost: correct the tag below and send it again.`
                    : `Kairos has not confirmed it yet, so do not count on the briefs for ${assetId.trim()} being held. ${kept?.reason ? `${sentence(kept.reason)} ` : ""}Kairos sends it when the signal returns or you open the app again, and checks the tag then.`}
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
                aria-describedby={online ? undefined : "asset-id-offline"}
                className={`${INPUT} min-h-[52px] sm:min-h-10`}
              />
              {!online && (
                <p id="asset-id-offline" className="mt-1.5 text-caption text-muted">
                  There is no connection, so this tag cannot be checked now. Kairos checks it when the flag is sent, and you can correct it then.
                </p>
              )}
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

            <PhotoField photo={photo} busy={photoBusy} error={photoError} onFile={addPhoto} onRemove={() => { setPhoto(null); setPhotoError(""); }} />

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
      {/* The list draws nothing when nothing waits, and then neither does its box. */}
      <div className="mt-5 border border-line bg-surface px-5 py-5 shadow-sm empty:hidden sm:px-6 *:mt-0 *:border-t-0 *:pt-0">
        <UnsentVoiceNotes hide={copy} />
      </div>
    </div>
  );
}

function PhotoField({ photo, busy, error, onFile, onRemove }: {
  photo: Blob | null; busy: boolean; error: string; onFile: (file: File | undefined) => void; onRemove: () => void;
}) {
  const camera = useRef<HTMLInputElement>(null);
  const files = useRef<HTMLInputElement>(null);
  const input = (ref: typeof camera, name: string, capture?: "environment") => (
    <input
      ref={ref}
      type="file"
      accept="image/*"
      capture={capture}
      aria-label={name}
      className="hidden"
      onChange={(e) => {
        onFile(e.target.files?.[0]);
        e.target.value = ""; // or the same photo cannot be chosen again
      }}
    />
  );
  return (
    <div role="group" aria-labelledby="photo-label">
      <p id="photo-label" className="text-body font-semibold">
        Photo <span className="font-normal text-muted">(optional)</span>
      </p>
      {photo && <LocalPhoto photo={photo} alt="Photo to send with the flag" className="mt-1.5 max-h-56 max-w-full border border-line" />}
      <div className="mt-1.5 flex flex-wrap gap-2">
        {/* A touch screen has a camera to open; on a computer both buttons would open the same file window. */}
        <Button type="button" className="hidden min-h-11 flex-auto pointer-coarse:inline-flex sm:flex-none" disabled={busy} onClick={() => camera.current?.click()}>
          {photo ? "Take again" : "Take a photo"}
        </Button>
        <Button type="button" className="min-h-11 flex-auto sm:flex-none" disabled={busy} onClick={() => files.current?.click()}>
          <Icon name="upload-simple" /> {photo ? "Choose another" : "Choose a photo"}
        </Button>
        {photo && <Button type="button" className="min-h-11" onClick={onRemove}>Remove photo</Button>}
      </div>
      {input(camera, "Photo from the camera", "environment")}
      {input(files, "Photo file")}
      <p role={error ? "alert" : "status"} className={`mt-1.5 text-caption ${error ? "text-danger" : "text-muted"}`}>
        {error || (busy ? "Preparing the photo…" : "Made smaller on this device before it is saved, and its location is removed.")}
      </p>
    </div>
  );
}
