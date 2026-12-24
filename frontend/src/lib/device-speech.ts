// A draft of a recording's text, written by the browser's own speech recognition on this device.
// Only where the browser can do it here (`processLocally`): without that, it would send the sound to its maker's
// servers. In December 2026 that means Chrome and Edge on a computer and Firefox on a computer, and no phone.

type Status = "available" | "downloading" | "downloadable" | "unavailable";
interface Options { langs: string[]; processLocally: true }
interface ResultEvent { resultIndex: number; results: ArrayLike<{ isFinal: boolean; 0: { transcript: string } }> }
interface Recognition {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  processLocally?: boolean;
  onresult: ((e: ResultEvent) => void) | null;
  onerror: ((e: { error: string }) => void) | null;
  onend: (() => void) | null;
  start(track?: MediaStreamTrack): void;
  stop(): void;
}
interface Engine {
  new (): Recognition;
  prototype: object;
  available?: (options: Options) => Promise<Status>;
  install?: (options: Options) => Promise<boolean>;
}

function engine(): Engine | null {
  if (typeof window === "undefined") return null;
  const w = window as unknown as { SpeechRecognition?: Engine; webkitSpeechRecognition?: Engine };
  const found = w.SpeechRecognition ?? w.webkitSpeechRecognition;
  return found?.available && "processLocally" in found.prototype ? found : null;
}

/** `ready`: it can write now. Otherwise the browser has to fetch a language pack first, which only the person starts. */
export interface DeviceSpeech { lang: string; ready: boolean }

/** What this device can write by itself, or null. */
export async function deviceSpeech(): Promise<DeviceSpeech | null> {
  const found = engine();
  if (!found) return null;
  const own = navigator.language || "en-US";
  // Browsers carry one English pack more often than each country's.
  const langs = /^en\b/i.test(own) && own !== "en-US" ? [own, "en-US"] : [own];
  const statuses = await Promise.all(langs.map((l) => found.available!({ langs: [l], processLocally: true }).catch((): Status => "unavailable")));
  const at = (status: Status) => langs[statuses.indexOf(status)];
  if (at("available")) return { lang: at("available"), ready: true };
  const lang = at("downloadable") ?? at("downloading");
  return lang && found.install ? { lang, ready: false } : null;
}

/** Asks the browser to fetch its own language pack. False when it could not. */
export async function installSpeech(lang: string): Promise<boolean> {
  return (await engine()?.install?.({ langs: [lang], processLocally: true }).catch(() => false)) ?? false;
}

/** Writes down what is said on `track` until the returned function is called. `onText` gets the whole text so far,
 *  once more shortly after the stop. It can fail at any time: the recording never depends on it. */
export function writeDraft(track: MediaStreamTrack, lang: string, onText: (text: string) => void): () => void {
  const found = engine();
  if (!found) return () => {};
  const recognition = new found();
  recognition.lang = lang;
  recognition.continuous = true;
  recognition.interimResults = true;
  recognition.processLocally = true;
  if (recognition.processLocally !== true) return () => {};

  let written = "";
  let stopped = false;
  let began = 0;
  const start = () => {
    began = Date.now();
    try {
      recognition.start(track);
    } catch {
      stopped = true;
    }
  };
  recognition.onresult = (e) => {
    let now = "";
    for (let i = e.resultIndex; i < e.results.length; i++) {
      if (e.results[i].isFinal) written += `${e.results[i][0].transcript.trim()} `;
      else now += e.results[i][0].transcript;
    }
    onText(`${written}${now}`.trim());
  };
  // A silence is not a failure; anything else (no pack, no microphone) will not get better during this recording.
  recognition.onerror = (e) => { if (e.error !== "no-speech") stopped = true; };
  // Browsers end it by themselves after a pause. One that ends at once would be started for ever.
  recognition.onend = () => { if (!stopped && track.readyState === "live" && Date.now() - began > 1000) start(); };
  start();
  return () => {
    stopped = true;
    try { recognition.stop(); } catch { /* never started */ }
  };
}
