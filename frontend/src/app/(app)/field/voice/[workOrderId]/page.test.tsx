import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, getVoiceTarget } from "@/lib/api";
import VoicePage from "./page";

const params = vi.hoisted(() => ({ workOrderId: "WO-118" }));
vi.mock("next/navigation", () => ({ useParams: () => params }));
vi.mock("@/components/voice-recorder", () => ({ VoiceRecorder: () => <button>Start recording</button> }));
// getToken: the page resolves the signed-in user (useMe → getMe) to attribute the note.
vi.mock("@/lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api")>()),
  submitVoiceNote: vi.fn(),
  getToken: () => null,
  getVoiceTarget: vi.fn(),
}));

describe("VoicePage", () => {
  beforeEach(() => {
    params.workOrderId = "WO-118";
    vi.mocked(getVoiceTarget).mockResolvedValue({ data: { work_order_id: "WO-118", asset_id: "EQ-101" }, source: "live" });
  });
  afterEach(cleanup);

  it("keeps work-order context visible around the capture task", async () => {
    render(<VoicePage />);

    expect(await screen.findByText("Start recording")).toBeInTheDocument();
    expect(screen.getByTestId("work-order-voice-workspace")).toHaveClass("max-w-[1400px]");
    expect(screen.getByTestId("work-order-voice-layout")).toHaveClass("lg:grid-cols-[minmax(0,1fr)_300px]");
    expect(screen.getByTestId("work-order-voice-context")).toHaveTextContent("WO-118");
    expect(screen.getByTestId("work-order-voice-context")).toHaveTextContent("Asset EQ-101");
  });

  it.each([new TypeError("Failed to fetch"), new ApiError(503, "Down (HTTP 503)")])("still records when the server does not answer, and not when it refuses: %s", async (down) => {
    vi.mocked(getVoiceTarget).mockRejectedValueOnce(down);
    const view = render(<VoicePage />);
    expect(await screen.findByText("Start recording")).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("could not be checked");
    view.unmount();

    vi.mocked(getVoiceTarget).mockRejectedValueOnce(new ApiError(403, "You do not have access to this (HTTP 403)"));
    render(<VoicePage />);
    expect(await screen.findByRole("alert")).toHaveTextContent("You do not have access to this.");
    expect(screen.queryByText("Start recording")).not.toBeInTheDocument();
  });

  it("says an unknown work order is not found instead of offering a recorder", async () => {
    params.workOrderId = "NOPE%20123";
    vi.mocked(getVoiceTarget).mockRejectedValueOnce(new ApiError(404, "No work order or asset (HTTP 404)"));
    render(<VoicePage />);

    expect(await screen.findByRole("heading", { name: "No work order or asset matches “NOPE 123”." })).toBeInTheDocument();
    expect(getVoiceTarget).toHaveBeenCalledWith("NOPE 123");
    expect(screen.queryByText("Start recording")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Retry" })).not.toBeInTheDocument();
  });
});
