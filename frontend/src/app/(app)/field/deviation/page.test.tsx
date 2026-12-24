import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { ApiError, postDeviationFlag, postDeviationPhoto } from "@/lib/api";
import { shrinkPhoto } from "@/lib/photo";
import { sendNotes, type HeldFlag } from "@/lib/voice-notes";
import { fakeIndexedDB, fakeLocks } from "@/test/fake-indexeddb";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import DeviationPage from "./page";

vi.mock("@/lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api")>()),
  getToken: () => who.token,
  postDeviationFlag: vi.fn(),
  postDeviationPhoto: vi.fn(),
}));
vi.mock("@/lib/photo", () => ({ shrinkPhoto: vi.fn() }));

const who = vi.hoisted(() => ({ token: null as string | null }));

function fill() {
  fireEvent.change(screen.getByLabelText(/Asset or tag number/), { target: { value: "P-1101A" } });
  fireEvent.change(screen.getByLabelText(/What you observed/), { target: { value: "Bypass valve open" } });
  fireEvent.click(screen.getByRole("button", { name: "Raise deviation flag" }));
}

describe("DeviationPage", () => {
  afterEach(cleanup);

  it("shows the observation form beside its operational consequence", () => {
    render(<DeviationPage />);

    expect(screen.getByTestId("deviation-workspace")).toHaveClass("max-w-[1400px]");
    expect(screen.getByTestId("deviation-layout")).toHaveClass("xl:grid-cols-[minmax(0,1fr)_300px]");
    expect(screen.getByTestId("deviation-form")).toHaveTextContent("What you observed");
    expect(screen.getByTestId("deviation-context")).toHaveTextContent("What happens next");
    expect(screen.getByLabelText(/Asset or tag number/)).toHaveClass("min-h-[52px]");
    expect(screen.getByLabelText(/What you observed/)).toHaveAttribute("maxLength", "4000");
  });

  it("reports what the server did: the canonical asset, the briefs held and the reference", async () => {
    vi.mocked(postDeviationFlag).mockResolvedValueOnce({ status: "accepted", item_id: "Q-9", asset_id: "DEMO-P-1101A", briefs_frozen: 2, stream_entry_id: null });
    render(<DeviationPage />);
    fill();
    expect(await screen.findByRole("heading", { name: "Deviation flag raised on DEMO-P-1101A" })).toBeInTheDocument();
    expect(screen.getByText(/2 unread briefs for DEMO-P-1101A are now held, and any new brief/)).toBeInTheDocument();
    expect(screen.getByText("Q-9")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Flag another" }));
    expect(screen.getByLabelText(/Asset or tag number/)).toHaveValue("");
  });

  it("shows the server's reason when it refuses the flag", async () => {
    vi.mocked(postDeviationFlag).mockRejectedValueOnce(new ApiError(404, "Asset 'P-1101A' is not registered (HTTP 404)"));
    render(<DeviationPage />);
    fill();
    expect(await screen.findByRole("alert")).toHaveTextContent("is not registered");
    expect(screen.getByRole("alert")).not.toHaveTextContent(/connection/);
  });

  describe("on a device that can keep it", () => {
    let rows: HeldFlag[];
    const RAISED = { status: "accepted", item_id: "Q-9", asset_id: "P-1101A", briefs_frozen: 0, stream_entry_id: null };
    const noSignal = new TypeError("Failed to fetch");
    const small = new Blob(["small"], { type: "image/jpeg" });

    beforeEach(() => {
      const fake = fakeIndexedDB<HeldFlag>();
      rows = fake.rows;
      vi.stubGlobal("indexedDB", fake.indexedDB);
      Object.defineProperty(navigator, "locks", { value: fakeLocks(), configurable: true });
      who.token = `h.${btoa(JSON.stringify({ sub: "tech" }))}.s`;
      URL.createObjectURL = vi.fn(() => "blob:x");
      URL.revokeObjectURL = vi.fn();
      vi.mocked(postDeviationFlag).mockReset();
      vi.mocked(postDeviationPhoto).mockReset();
      vi.mocked(shrinkPhoto).mockReset().mockResolvedValue(small);
    });
    afterEach(() => { who.token = null; vi.unstubAllGlobals(); });

    it("files the flag for who opened the page when the session ends meanwhile, and never sends it as anyone else", async () => {
      for (const later of [null, `h.${btoa(JSON.stringify({ sub: "someone-else" }))}.s`]) {
        rows.length = 0;
        who.token = `h.${btoa(JSON.stringify({ sub: "tech" }))}.s`;
        render(<DeviationPage />);
        who.token = later;
        fill();
        expect(await screen.findByRole("heading", { name: "Saved on this device" })).toBeInTheDocument();
        expect(screen.getByText(/Sign in again to send it/)).toBeInTheDocument();
        expect(rows).toEqual([expect.objectContaining({ user: "tech", submitted: true, description: "Bypass valve open" })]);
        cleanup();
      }
      expect(postDeviationFlag).not.toHaveBeenCalled();
    });

    it("asks before the page is left while only the screen holds what was written", async () => {
      const leave = () => window.dispatchEvent(new Event("beforeunload", { cancelable: true })); // false: the browser asks
      vi.mocked(postDeviationFlag).mockRejectedValue(noSignal);
      render(<DeviationPage />);
      expect(leave()).toBe(true);
      fireEvent.change(screen.getByLabelText(/What you observed/), { target: { value: "Bypass" } });
      expect(leave()).toBe(false);
      fill();
      await screen.findByRole("heading", { name: "Saved on this device" });
      expect(leave()).toBe(true);
    });

    const attach = async () => {
      fireEvent.change(screen.getByLabelText("Photo file"), { target: { files: [new File(["big"], "p.jpg", { type: "image/jpeg" })] } });
      expect(await screen.findByRole("img", { name: "Photo to send with the flag" })).toBeInTheDocument();
    };

    it("says a flag without a signal is saved and not yet in force, lists it, and follows it until it is raised", async () => {
      vi.mocked(postDeviationFlag).mockRejectedValue(noSignal);
      render(<DeviationPage />);
      fill();
      expect(await screen.findByRole("heading", { name: "Saved on this device" })).toBeInTheDocument();
      expect(screen.getByText(/has not confirmed it yet, so do not count on the briefs for P-1101A being held/)).toBeInTheDocument();
      const row = (await screen.findByText("Waiting to send")).closest("li") as HTMLElement;
      expect(row).toHaveTextContent("Bypass valve open");
      expect(within(row).getByLabelText(/Asset or tag number, checked when the flag is sent/)).toHaveValue("P-1101A");

      vi.mocked(postDeviationFlag).mockResolvedValue(RAISED);
      await act(async () => sendNotes());
      expect(await screen.findByRole("heading", { name: "Deviation flag raised on P-1101A" })).toBeInTheDocument();
      expect(rows).toEqual([]);
    });

    it("keeps the form and the same copy when the tag is refused, and sends it corrected under the same id", async () => {
      vi.mocked(postDeviationFlag).mockRejectedValueOnce(new ApiError(404, "Asset 'P-1101A' is not registered (HTTP 404)"));
      render(<DeviationPage />);
      fill();
      expect(await screen.findByRole("alert")).toHaveTextContent("is not registered");
      expect(screen.getByLabelText(/What you observed/)).toHaveValue("Bypass valve open");
      expect(rows).toHaveLength(1);
      expect(screen.queryByText("Not accepted")).toBeNull(); // it is on screen, so not in the list too

      vi.mocked(postDeviationFlag).mockResolvedValueOnce(RAISED);
      fill();
      await screen.findByRole("heading", { name: "Deviation flag raised on P-1101A" });
      const ids = vi.mocked(postDeviationFlag).mock.calls.map(([body]) => body.flag_id);
      expect(ids[0]).toBeTruthy();
      expect(ids[1]).toBe(ids[0]);
      expect(rows).toEqual([]);
    });

    it("raises the flag at once and keeps its photo waiting when only the photo did not get through", async () => {
      vi.mocked(postDeviationFlag).mockResolvedValue(RAISED);
      vi.mocked(postDeviationPhoto).mockRejectedValueOnce(noSignal);
      render(<DeviationPage />);
      await attach();
      fill();
      expect(await screen.findByRole("heading", { name: "Deviation flag raised on P-1101A" })).toBeInTheDocument();
      expect(screen.getByText(/The photo is still on this device/)).toBeInTheDocument();
      const row = (await screen.findByText("Photo waiting to send")).closest("li") as HTMLElement;
      expect(within(row).queryByRole("textbox")).toBeNull(); // the server has the flag: no tag to correct

      vi.mocked(postDeviationPhoto).mockResolvedValue({ status: "accepted" } as never);
      await act(async () => sendNotes());
      expect(await screen.findByText("The photo is with the flag.")).toBeInTheDocument();
      expect(vi.mocked(postDeviationPhoto).mock.lastCall).toEqual(["Q-9", small]);
      expect(postDeviationFlag).toHaveBeenCalledTimes(1);
      expect(rows).toEqual([]);
    });

    it("sends straight away when the device cannot keep it, and lets a failed photo be sent again", async () => {
      vi.stubGlobal("indexedDB", { open: () => { throw new Error("full"); } });
      vi.mocked(postDeviationFlag).mockResolvedValue(RAISED);
      vi.mocked(postDeviationPhoto).mockRejectedValueOnce(noSignal).mockResolvedValueOnce({ status: "accepted" } as never);
      render(<DeviationPage />);
      await attach();
      fill();
      fireEvent.click(await screen.findByRole("button", { name: "Send the photo again" }));
      expect(await screen.findByText("The photo is with the flag.")).toBeInTheDocument();
      expect(postDeviationFlag).toHaveBeenCalledTimes(1);
    });

    it("never says a flag is saved when the device is full and there is no signal", async () => {
      vi.stubGlobal("indexedDB", { open: () => { throw new Error("full"); } });
      vi.mocked(postDeviationFlag).mockRejectedValue(noSignal);
      render(<DeviationPage />);
      fill();
      expect(await screen.findByRole("alert")).toHaveTextContent(/could not save the flag either: keep this screen open/);
      expect(screen.getByLabelText(/What you observed/)).toHaveValue("Bypass valve open");
      expect(screen.queryByRole("heading", { name: "Saved on this device" })).toBeNull();
    });

    it("says when a file is no photo, removes a photo, and says offline that the tag is checked later", async () => {
      vi.mocked(shrinkPhoto).mockRejectedValueOnce(new Error("This file could not be read as a photo."));
      render(<DeviationPage />);
      fireEvent.change(screen.getByLabelText("Photo file"), { target: { files: [new File(["x"], "x.pdf")] } });
      expect(await screen.findByRole("alert")).toHaveTextContent("could not be read as a photo");
      await attach();
      fireEvent.click(screen.getByRole("button", { name: "Remove photo" }));
      await waitFor(() => expect(screen.queryByRole("img", { name: "Photo to send with the flag" })).toBeNull());

      expect(screen.queryByText(/cannot be checked now/)).toBeNull();
      Object.defineProperty(navigator, "onLine", { value: false, configurable: true });
      act(() => { window.dispatchEvent(new Event("offline")); });
      expect(screen.getByText(/this tag cannot be checked now/)).toBeInTheDocument();
      Reflect.deleteProperty(navigator, "onLine");
    });
  });
});
