import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import VoiceCapturePage from "./page";

vi.mock("@/components/voice-recorder", () => ({ VoiceRecorder: () => <button>Start recording</button> }));
// getToken: the page resolves the signed-in user (useMe → getMe) to attribute the note.
vi.mock("@/lib/api", async (importActual) => ({ ...(await importActual<typeof import("@/lib/api")>()), submitVoiceNote: vi.fn(), getToken: () => null }));
const query = vi.hoisted(() => ({ current: "" }));
vi.mock("next/navigation", () => ({ useSearchParams: () => new URLSearchParams(query.current) }));

describe("VoiceCapturePage", () => {
  afterEach(cleanup);

  it("presents ad-hoc capture as a responsive field task", () => {
    render(<VoiceCapturePage />);

    expect(screen.getByTestId("field-voice-workspace")).toHaveClass("max-w-[1400px]");
    expect(screen.getByTestId("field-voice-layout")).toHaveClass("lg:grid-cols-[minmax(0,1fr)_300px]");
    expect(screen.getByTestId("field-voice-capture")).toHaveTextContent("Start recording");
    expect(screen.getByTestId("field-voice-context")).toHaveTextContent("From field note to governed fact");
    expect(screen.getByLabelText(/Asset or work order tag/)).toHaveClass("min-h-[52px]", "text-[16px]");
    expect(screen.getByLabelText(/Asset or work order tag/)).toHaveAttribute("aria-required", "true");
  });

  it("starts with the work order the worker came from without a signal", () => {
    query.current = "tag=WO-1";
    render(<VoiceCapturePage />);
    expect(screen.getByLabelText(/Asset or work order tag/)).toHaveValue("WO-1");
    query.current = "";
  });

  it("uses the full workspace title size, not the compact detail-view size", () => {
    // `compact` is for per-record views (/assets/[id], /documents/[id]); this is a
    // top-level page, and was 20px against every other page's 40px.
    render(<VoiceCapturePage />);
    expect(screen.getByRole("heading", { level: 1, name: "Voice Note" })).toHaveClass("text-hero");
  });
});
