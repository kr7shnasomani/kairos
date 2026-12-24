import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { deviceSpeech, installSpeech, writeDraft } from "./device-speech";

interface Fake { processLocally: boolean; lang: string; start: ReturnType<typeof vi.fn>; stop: ReturnType<typeof vi.fn>; onresult: (e: unknown) => void; onend: () => void; onerror: (e: { error: string }) => void }

describe("writing a draft on the device", () => {
  let made: Fake[];
  let status: Record<string, string>;
  const install = vi.fn();
  const track = { readyState: "live" } as MediaStreamTrack;

  function stub(local = true) {
    class Recognition {
      static available = vi.fn(async ({ langs }: { langs: string[] }) => status[langs[0]] ?? "unavailable");
      static install = install;
      start = vi.fn();
      stop = vi.fn();
      constructor() { made.push(this as unknown as Fake); }
    }
    if (local) (Recognition.prototype as unknown as { processLocally: boolean }).processLocally = false;
    vi.stubGlobal("SpeechRecognition", Recognition);
    return Recognition;
  }

  beforeEach(() => {
    made = [];
    status = {};
    install.mockReset();
    vi.spyOn(navigator, "language", "get").mockReturnValue("en-IN");
  });
  afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

  // Without `processLocally` the browser would send the sound to its maker: every phone today.
  it("does nothing in a browser that cannot keep the sound on the device", async () => {
    status = { "en-IN": "available" };
    stub(false);
    expect(await deviceSpeech()).toBeNull();
    writeDraft(track, "en-IN", vi.fn())();
    vi.stubGlobal("SpeechRecognition", undefined);
    expect(await deviceSpeech()).toBeNull();
    expect(made).toEqual([]);
  });

  it("asks only about the device, and uses the English pack that is there", async () => {
    status = { "en-IN": "downloadable", "en-US": "available" };
    const Recognition = stub();
    expect(await deviceSpeech()).toEqual({ lang: "en-US", ready: true });
    for (const [asked] of Recognition.available.mock.calls) expect(asked).toMatchObject({ processLocally: true });
  });

  it("offers a missing language pack and never fetches it by itself", async () => {
    status = { "en-IN": "downloadable" };
    stub();
    expect(await deviceSpeech()).toEqual({ lang: "en-IN", ready: false });
    expect(install).not.toHaveBeenCalled();
    install.mockResolvedValue(true);
    expect(await installSpeech("en-IN")).toBe(true);
    expect(install).toHaveBeenCalledWith({ langs: ["en-IN"], processLocally: true });
    status = {};
    expect(await deviceSpeech()).toBeNull();
  });

  it("writes on the device from the recorder's own microphone, over the browser's pauses, until it is stopped", () => {
    vi.useFakeTimers();
    stub();
    const onText = vi.fn();
    const stop = writeDraft(track, "en-US", onText);
    const [r] = made;
    expect(r.processLocally).toBe(true);
    expect(r.start).toHaveBeenCalledWith(track);
    r.onresult({ resultIndex: 0, results: [{ isFinal: true, 0: { transcript: "Seal replaced" } }, { isFinal: false, 0: { transcript: "vibr" } }] });
    expect(onText).toHaveBeenLastCalledWith("Seal replaced vibr");

    vi.advanceTimersByTime(5000);
    r.onerror({ error: "no-speech" });
    r.onend();
    expect(r.start).toHaveBeenCalledTimes(2);
    r.onresult({ resultIndex: 0, results: [{ isFinal: true, 0: { transcript: "vibration normal" } }] });
    expect(onText).toHaveBeenLastCalledWith("Seal replaced vibration normal");

    stop();
    vi.advanceTimersByTime(5000);
    r.onend();
    expect(r.start).toHaveBeenCalledTimes(2);
  });

  it("gives up for this recording when the browser refuses, or ends at once", () => {
    vi.useFakeTimers();
    stub();
    writeDraft(track, "en-US", vi.fn());
    made[0].onend(); // at once
    expect(made[0].start).toHaveBeenCalledTimes(1);
    writeDraft(track, "en-US", vi.fn());
    vi.advanceTimersByTime(5000);
    made[1].onerror({ error: "service-not-allowed" });
    made[1].onend();
    expect(made[1].start).toHaveBeenCalledTimes(1);
  });
});
