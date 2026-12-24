import { afterEach, describe, expect, it, vi } from "vitest";
import { shrinkPhoto } from "./photo";

describe("shrinkPhoto", () => {
  afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); });

  // Drawing it again is what drops the location and the phone's details, so the file itself must never pass through.
  it("draws the photo again, upright and no longer than 1600 on a side", async () => {
    const close = vi.fn();
    const read = vi.fn().mockResolvedValue({ width: 4000, height: 3000, close });
    vi.stubGlobal("createImageBitmap", read);
    const drawImage = vi.fn();
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue({ drawImage } as never);
    const drawn = new Blob(["small"], { type: "image/jpeg" });
    const toBlob = vi.spyOn(HTMLCanvasElement.prototype, "toBlob").mockImplementation((done) => done(drawn));
    expect(await shrinkPhoto(new Blob(["original with a location"]))).toBe(drawn);
    expect(read.mock.calls[0][1]).toEqual({ imageOrientation: "from-image" });
    expect(drawImage.mock.calls[0].slice(1)).toEqual([0, 0, 1600, 1200]);
    expect(toBlob.mock.calls[0][1]).toBe("image/jpeg");
    expect(close).toHaveBeenCalled();
  });

  it("says when a file is not a photo it can read", async () => {
    vi.stubGlobal("createImageBitmap", vi.fn().mockRejectedValue(new DOMException("no")));
    await expect(shrinkPhoto(new Blob(["pdf"]))).rejects.toThrow("could not be read as a photo");
  });
});
