import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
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
    fireEvent.click(screen.getByRole("button", { name: "Start voice recording" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("This browser cannot record audio");
    expect(screen.getByText("Upload a recording")).toBeInTheDocument();
  });
});
