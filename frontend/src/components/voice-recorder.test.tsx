import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { VoiceRecorder } from "./voice-recorder";

function upload(file: File) {
  fireEvent.change(document.querySelector('input[type="file"]')!, { target: { files: [file] } });
}

describe("VoiceRecorder", () => {
  afterEach(cleanup);

  it("tells the parent when the recording is thrown away, so Submit cannot send it", () => {
    URL.createObjectURL = vi.fn(() => "blob:x");
    URL.revokeObjectURL = vi.fn();
    const onBlob = vi.fn();
    render(<VoiceRecorder onBlob={onBlob} />);
    upload(new File(["a"], "note.wav", { type: "audio/wav" }));
    expect(onBlob).toHaveBeenLastCalledWith(expect.any(File));

    fireEvent.click(screen.getByRole("button", { name: "Re-record" }));
    expect(onBlob).toHaveBeenLastCalledWith(null);
  });

  it("refuses a file that is not audio", () => {
    const onBlob = vi.fn();
    render(<VoiceRecorder onBlob={onBlob} />);
    upload(new File(["a"], "notes.txt", { type: "text/plain" }));
    expect(screen.getByRole("alert")).toHaveTextContent("not an audio file");
    expect(onBlob).not.toHaveBeenCalledWith(expect.any(File));
  });

  it("says a browser that cannot record cannot record, rather than that access was denied", async () => {
    render(<VoiceRecorder onBlob={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Start recording" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("This browser cannot record audio");
    expect(screen.getByRole("button", { name: "Upload a recording" })).toBeEnabled();
    expect(screen.queryByRole("button", { name: /microphone|Start/ })).toBeNull(); // nothing to try again
  });

  describe("with a microphone", () => {
    type Fake = { state: string; stop: () => void; ondataavailable: (e: { data: Blob }) => void };
    let recorders: Fake[];
    const stopTrack = vi.fn();
    let allow: () => void;
    beforeEach(() => {
      recorders = [];
      stopTrack.mockClear();
      URL.createObjectURL = vi.fn(() => "blob:x");
      URL.revokeObjectURL = vi.fn();
      vi.stubGlobal("MediaRecorder", class {
        state = "recording"; mimeType = "audio/webm"; onstop = () => {}; ondataavailable = () => {};
        constructor() { recorders.push(this as unknown as Fake); }
        start() {}
        stop() { this.state = "inactive"; this.onstop(); }
      });
      const getUserMedia = vi.fn(() => new Promise((r) => { allow = () => r({ getTracks: () => [{ stop: stopTrack }] }); }));
      Object.defineProperty(navigator, "mediaDevices", { value: { getUserMedia }, configurable: true });
    });
    afterEach(() => {
      vi.unstubAllGlobals();
      Reflect.deleteProperty(navigator, "mediaDevices");
    });
    const tapStart = () => fireEvent.click(screen.getByRole("button", { name: "Start recording" }));
    const start = async () => {
      tapStart();
      await act(async () => allow());
      await screen.findByRole("button", { name: "Stop recording" });
    };
    const arrives = (data: Blob) => act(() => recorders[0].ondataavailable({ data }));

    it("stops at the size limit and keeps all of what was recorded", async () => {
      const onBlob = vi.fn();
      render(<VoiceRecorder onBlob={onBlob} />);
      await start();
      arrives(new Blob([new Uint8Array(10 * 1024 * 1024 + 500_000)]));
      expect((onBlob.mock.lastCall![0] as Blob).size).toBe(10 * 1024 * 1024 + 500_000);
      expect(screen.getByRole("alert")).toHaveTextContent("reached 10 MB and was stopped");
    });

    it("starts one recorder however often Start is tapped, and none once the page was left", async () => {
      const view = render(<VoiceRecorder onBlob={vi.fn()} />);
      tapStart();
      tapStart();
      await act(async () => allow());
      expect(recorders).toHaveLength(1);
      view.unmount();

      const second = render(<VoiceRecorder onBlob={vi.fn()} />);
      tapStart();
      second.unmount();
      stopTrack.mockClear();
      await act(async () => allow());
      expect(recorders).toHaveLength(1);
      expect(stopTrack).toHaveBeenCalled(); // the microphone is let go
    });

    it("turns the microphone off and says so when the browser cannot start recording", async () => {
      const Working = MediaRecorder;
      vi.stubGlobal("MediaRecorder", class extends Working { start() { throw new DOMException("no", "NotSupportedError"); } });
      render(<VoiceRecorder onBlob={vi.fn()} />);
      tapStart();
      await act(async () => allow());
      expect(stopTrack).toHaveBeenCalled();
      expect(screen.getByRole("alert")).toHaveTextContent("cannot record audio");
    });

    it("keeps what it has when the microphone is unplugged, says why, and stops the clock", async () => {
      const onBlob = vi.fn();
      const clears = vi.spyOn(globalThis, "clearInterval");
      render(<VoiceRecorder onBlob={onBlob} />);
      await start();
      arrives(new Blob(["abc"]));
      clears.mockClear();
      act(() => recorders[0].stop()); // the browser stops it, not the person
      expect(onBlob).toHaveBeenLastCalledWith(expect.any(Blob));
      expect(screen.getByRole("alert")).toHaveTextContent("microphone was disconnected");
      expect(clears).toHaveBeenCalledTimes(1);
      clears.mockRestore();
    });

    it("hands over what it has every few seconds, and says when nothing was recorded", async () => {
      const now = vi.spyOn(Date, "now").mockReturnValue(0);
      const onPart = vi.fn();
      const onBlob = vi.fn();
      render(<VoiceRecorder onBlob={onBlob} onPart={onPart} />);
      await start();
      arrives(new Blob([]));
      expect(onPart).not.toHaveBeenCalled();
      now.mockReturnValue(5000);
      arrives(new Blob([]));
      expect(onPart).toHaveBeenCalledTimes(1);
      now.mockRestore();
      fireEvent.click(screen.getByRole("button", { name: "Stop recording" }));
      expect(screen.getByRole("alert")).toHaveTextContent("Nothing was recorded");
      expect(onBlob).not.toHaveBeenCalledWith(expect.any(Blob));
    });
  });
});
