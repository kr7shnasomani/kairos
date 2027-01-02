"""
Shared image utilities for the NIM CV / VLM inline base64 ceiling.

Previously, `OCRService._shrink_for_inline` (services/ocr.py) and
`PIDService._fit_b64` (services/pid.py) each defined their own version of
this algorithm and their own copy of `_NIM_IMAGE_SIZE_LIMIT`. Both are now
thin wrappers that call `shrink_image_for_nim()` below.

Design notes carried over from the original implementations:
- JPEG first, dimensions second: these are photographic scans/drawings, so
  re-encoding buys far more than dropping resolution. An 11x-over scan often
  clears the ceiling after the JPEG step alone, losing zero resolution.
- Scale steps start at 1.0 (unscaled) so callers never pay for a resize they
  do not need.
- Returns None when even the smallest step does not fit, so callers can log
  a clear failure rather than silently dropping the image.

Differences between the two callers that are preserved by their wrappers:
- `OCRService._shrink_for_inline` returns raw `(bytes, mime_str)` — the CV
  API receives raw bytes.
- `PIDService._fit_b64` returns `(b64_str, mime_str)` — the VLM receives an
  already-encoded string in a JSON payload.
"""

import base64
import io

import structlog

log = structlog.get_logger(__name__)

# Inline base64 cap for both the NIM CV API and the NIM VLM chat endpoint.
# Defined here once; imported by ocr.py and pid.py.
_NIM_IMAGE_SIZE_LIMIT = 180_000  # base64 chars
# Decoded whole, so bounded: an A4 page scanned at 600 dpi is 35 million. A JPEG is opened smaller, whatever a phone made of it.
MAX_DECODED_PIXELS = 50_000_000


def plain(img):
    """A picture as a person sees it: upright, on white paper, in eight bits. The plain conversion laid a phone's portrait
    photo on its side, made a 16-bit grey scan white all over, and black words on a transparent picture black on black."""
    from PIL import Image, ImageOps

    img = ImageOps.exif_transpose(img)
    if img.mode.startswith(("I", "F")):
        most = img.getextrema()[1] or 1
        most = next((m for m in (255, 4095, 65535) if most <= m), most)
        return img.convert("F").point(lambda v: v * (255 / most) + 0).convert("L").convert("RGB")
    if img.mode in ("RGBA", "LA", "PA", "RGBa", "La") or "transparency" in img.info:
        over = img.convert("RGBA")
        paper = Image.new("RGB", over.size, "white")
        paper.paste(over, mask=over.getchannel("A"))
        return paper
    return img.convert("RGB")


def as_seen(data: bytes, mime: str) -> tuple[bytes, str]:
    """The picture as it is, or redrawn where a model would see something else than a person does."""
    from PIL import Image

    try:
        with Image.open(io.BytesIO(data)) as img:
            if img.getexif().get(0x0112, 1) == 1 and img.mode in ("1", "L", "RGB", "CMYK", "P", "YCbCr") and "transparency" not in img.info or img.width * img.height > MAX_DECODED_PIXELS:
                return data, mime
            out, photo = io.BytesIO(), img.format == "JPEG"
            plain(img).save(out, format="JPEG" if photo else "PNG", **({"quality": 92} if photo else {}))
            return out.getvalue(), "image/jpeg" if photo else "image/png"
    except Exception as exc:  # noqa: BLE001 - whoever reads it says what is wrong with it
        log.info("image_utils.left_as_it_is", error=str(exc))
        return data, mime


def _opened(data: bytes, **how):
    """A picture of at most MAX_RASTER_PIXELS, or None when it is too large to open. Checked from the header, before
    decoding: a uniform 13,000 px square PNG is half a megabyte on disk and about 0.7 GB once decoded."""
    from PIL import Image

    from api.services.ocr import MAX_RASTER_PIXELS  # call time: ocr imports this module

    img = Image.open(io.BytesIO(data), **how)
    if (too_big := img.width * img.height / MAX_RASTER_PIXELS) > 1:
        small = (int(img.width / too_big ** 0.5), int(img.height / too_big ** 0.5))
        if img.format == "JPEG":
            img.draft("RGB", small)  # to the next half, quarter or eighth that is not smaller
        if img.width * img.height > MAX_DECODED_PIXELS:
            log.warning("image_utils.too_many_pixels", width=img.width, height=img.height, limit=MAX_DECODED_PIXELS)
            return None
        img = plain(img)
        scale = min(1.0, max(small) / max(img.size))
        return img.resize((max(1, int(img.width * scale)), max(1, int(img.height * scale))), Image.BILINEAR)
    return plain(img)


def clean_photo(data: bytes) -> bytes | None:
    """A phone photo as a plain JPEG, or None when the bytes are not a JPEG, PNG or WebP picture of a sane size.

    Drawn onto an empty picture, so nothing the camera wrote beside the pixels (place, device, time,
    comments) comes along.
    """
    from PIL import Image

    try:
        img = _opened(data, formats=("JPEG", "PNG", "WEBP"))
        if img is None:
            return None
    except Exception as exc:  # noqa: BLE001 - Pillow raises many kinds for a broken file
        log.info("image_utils.not_a_photo", error=str(exc))
        return None
    clean = Image.new("RGB", img.size)
    clean.paste(img)
    out = io.BytesIO()
    clean.save(out, format="JPEG", quality=85)
    return out.getvalue()


def shrink_image_for_nim(img_bytes: bytes) -> tuple[bytes, str] | None:
    """
    Re-encode an oversized image to fit the NIM inline base64 ceiling.

    Returns (raw_bytes, mime_str) on success, None if no step fits.

    Strategy: JPEG re-encode at full resolution first (huge wins for
    photographic scans/drawings), then progressive downscale.  Callers that
    need a base64 string should encode the returned bytes themselves.
    """
    try:
        from PIL import Image
    except Exception as exc:
        log.error("image_utils.pillow_unavailable", error=str(exc))
        return None

    try:
        img = _opened(img_bytes)
        if img is None:
            return None
        for scale in (1.0, 0.75, 0.5, 0.35, 0.25):
            candidate = img if scale == 1.0 else img.resize(
                (max(1, round(img.width * scale)), max(1, round(img.height * scale))),
                Image.LANCZOS,
            )
            buf = io.BytesIO()
            candidate.save(buf, format="JPEG", quality=85, optimize=True)
            data = buf.getvalue()
            # Compute b64 length arithmetically — avoids building a multi-MB
            # string just to measure it.
            if 4 * ((len(data) + 2) // 3) <= _NIM_IMAGE_SIZE_LIMIT:
                return data, "image/jpeg"

        return None
    except Exception as exc:
        log.error("image_utils.shrink_failed", error=str(exc))
        return None


def shrink_image_for_nim_b64(img_bytes: bytes, img_mime: str) -> tuple[str, str] | None:
    """
    Same as `shrink_image_for_nim` but returns an already-encoded base64
    string instead of raw bytes.  Used by PIDService._fit_b64, which passes
    the string directly into a JSON VLM payload.

    If the image is already under the ceiling it is base64-encoded as-is
    without re-encoding (preserving the original mime type).
    """
    img_bytes, img_mime = as_seen(img_bytes, img_mime)
    b64 = base64.b64encode(img_bytes).decode()
    if len(b64) <= _NIM_IMAGE_SIZE_LIMIT:
        return b64, img_mime

    result = shrink_image_for_nim(img_bytes)
    if result is None:
        return None
    data, mime = result
    return base64.b64encode(data).decode(), mime
