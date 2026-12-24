// The browser's own player showed no length for a recording made in the browser.
import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AudioPlayer } from "./audio-player";

describe("AudioPlayer", () => {
  const play = vi.fn(async () => {});
  let element: HTMLAudioElement;
  const has = (props: Record<string, unknown>) => {
    for (const [k, value] of Object.entries(props)) Object.defineProperty(element, k, { value, writable: true, configurable: true });
  };
  beforeEach(() => {
    URL.createObjectURL = vi.fn(() => "blob:x");
    URL.revokeObjectURL = vi.fn();
    vi.spyOn(HTMLMediaElement.prototype, "play").mockImplementation(play);
    vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
    element = render(<AudioPlayer audio={new Blob(["a"])} label="Your recording" />).container.querySelector("audio")!;
  });
  afterEach(() => vi.restoreAllMocks());

  it("finds the length of a recording that does not carry one, then goes back to the start", () => {
    has({ duration: Infinity, currentTime: 0, paused: true });
    fireEvent.durationChange(element);
    expect(element.currentTime).toBeGreaterThan(1e6);
    expect(screen.getByRole("slider")).toBeDisabled();
    has({ duration: 67.4 });
    fireEvent.durationChange(element);
    expect(element.currentTime).toBe(0);
    expect(screen.getByText("0:00 / 1:07")).toBeInTheDocument();
  });

  it("plays from the start when Play was pressed before the length was known", () => {
    has({ duration: Infinity, currentTime: 0, paused: false });
    fireEvent.durationChange(element);
    has({ duration: 5 });
    fireEvent.durationChange(element);
    expect(element.currentTime).toBe(0);
  });

  it("plays, pauses and moves to a chosen position", () => {
    has({ duration: 10, currentTime: 0, paused: true });
    fireEvent.durationChange(element);
    fireEvent.click(screen.getByRole("button", { name: "Play" }));
    expect(play).toHaveBeenCalled();
    fireEvent.play(element);
    fireEvent.click(screen.getByRole("button", { name: "Pause" }));
    expect(HTMLMediaElement.prototype.pause).toHaveBeenCalled();
    fireEvent.change(screen.getByRole("slider"), { target: { value: "4" } });
    expect(element.currentTime).toBe(4);
    expect(screen.getByRole("slider")).toHaveAttribute("aria-valuetext", "0:04 of 0:10");
  });

  it("says so when the browser cannot play the file", () => {
    fireEvent.error(element);
    expect(screen.getByText(/cannot play the recording. It can still be sent/)).toBeInTheDocument();
  });
});
