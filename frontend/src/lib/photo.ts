// A photo made small enough to keep on the device and to send over a weak signal.
const MAX_EDGE = 1600; // a gauge face stays readable, and the file is a few hundred kilobytes
const QUALITY = 0.8;

/** Drawn again as a plain JPEG, so what the camera wrote beside the picture (the place, the phone) is gone before
 *  it is saved. Rejects with words for the person when the file is not a picture this browser can read. */
export async function shrinkPhoto(file: Blob): Promise<Blob> {
  let picture: ImageBitmap;
  try {
    picture = await createImageBitmap(file, { imageOrientation: "from-image" });
  } catch {
    throw new Error("This file could not be read as a photo. Choose a JPEG, PNG or WebP picture.");
  }
  const scale = Math.min(1, MAX_EDGE / Math.max(picture.width, picture.height));
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(picture.width * scale);
  canvas.height = Math.round(picture.height * scale);
  canvas.getContext("2d")?.drawImage(picture, 0, 0, canvas.width, canvas.height);
  picture.close();
  const photo = await new Promise<Blob | null>((done) => canvas.toBlob(done, "image/jpeg", QUALITY));
  if (!photo) throw new Error("This device could not prepare the photo. Try a smaller one.");
  return photo;
}
