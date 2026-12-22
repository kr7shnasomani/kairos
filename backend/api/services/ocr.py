"""
OCR service — Layer 3: Multimodal Perception Engine.
Primary: NVIDIA NIM Nemotron-OCR-v2 via the CV API (https://ai.api.nvidia.com/v1/cv/<model>).
Fast path: plain text and native digital PDFs need no API call.

NOTE: The OCR model uses a DIFFERENT base URL and request format than the chat/LLM models.
- LLM/NER: https://integrate.api.nvidia.com/v1/chat/completions  (OpenAI-compatible)
- OCR/CV:  https://ai.api.nvidia.com/v1/cv/<model-name>           (CV API)
"""

import asyncio
import base64
import codecs
import io
import re
from html import unescape
from typing import Any

import httpx
import structlog

from api.services.http import shared_client
from api.services.image_utils import _NIM_IMAGE_SIZE_LIMIT, shrink_image_for_nim

log = structlog.get_logger(__name__)

# CV API — model name is part of the URL path, not the payload
_NIM_CV_BASE = "https://ai.api.nvidia.com/v1/cv"

# A span the model itself does not trust. Matches the `< 0.7` quarantine threshold in CLAUDE.md so
# "the model is unsure about this text" and "this knowledge needs a human" mean the same number.
_LOW_CONFIDENCE_SPAN = 0.7
# Below this weighted mean the text is unusable as a whole, not merely suspect in places.
_UNUSABLE_OVERALL = 0.5


# Waits before the second and third attempt on a page the OCR service refused or dropped.
_PAGE_RETRY_DELAYS_S = (2.0, 8.0)
# A page whose images cover this share of it is a scan, even when a stamp or page number left a little text.
_SCAN_COVERAGE = 0.5
_SCAN_MAX_TEXT = 200


class PageUnread(Exception):
    """A page could not be read. Distinct from a blank page, which reads as no text."""


def ocr_review_reason(result: dict[str, Any]) -> str | None:
    """Why an OCR result must stop for human review, or None when it may continue.

    `page_unread` comes first and is the one reason a reviewer's release cannot override: a release
    accepts text a person has checked against the scan, and for a missing page there is none to accept.

    Gates on *shape*, not only on the mean: a scan whose average passes can still carry one misread
    value ("18.5 bar" for "16.2 bar"), and that single span is the dangerous failure. So any span the
    model itself scores under `_LOW_CONFIDENCE_SPAN` holds the document, whatever the overall score.
    Native text and digital PDFs carry no spans and default to passing.
    """
    if result.get("page_unread"):
        return "page_unread"
    if result.get("overall_confidence", 0.0) < _UNUSABLE_OVERALL:
        return "low_ocr_confidence"
    if result.get("low_confidence_spans", 0) > 0:
        return "low_confidence_spans"
    return None

# Resource ceilings. These files are uploader-controlled, and rasterising or flattening them runs in
# the one ingestion worker, so an unbounded page, DPI, row or archive size is a way to take it down.
# A file over a ceiling is treated as unreadable (routes to human review), never silently truncated.
MAX_PDF_PAGES = 100
MAX_RASTER_DPI = 150
MAX_RASTER_PIXELS = 16_000_000          # per page; A0 at 96 DPI is about 14 million
MIN_RASTER_DPI = 30                     # below this a page is too large to read legibly
MAX_RASTER_TOTAL_BYTES = 150 * 1024 * 1024  # PNG bytes held in memory across all pages
MAX_SPREADSHEET_ROWS = 50_000           # rows scanned across all sheets, empty ones included
MAX_SPREADSHEET_COLUMNS = 256
MAX_SPREADSHEET_UNZIPPED_BYTES = 200 * 1024 * 1024  # declared uncompressed size of the .xlsx archive


def capped_dpi(width_pt: float, height_pt: float, dpi: int) -> int | None:
    """The DPI to rasterise a page at: `dpi` clamped to the DPI ceiling and to the pixel ceiling.

    Returns None when the page is degenerate or so large that the pixel ceiling would leave it
    unreadable, so the caller rejects the file instead of rendering a huge bitmap.
    """
    if width_pt <= 0 or height_pt <= 0:
        return None
    dpi = min(dpi, MAX_RASTER_DPI)
    area_in2 = (width_pt / 72) * (height_pt / 72)
    if area_in2 * dpi * dpi > MAX_RASTER_PIXELS:
        dpi = int((MAX_RASTER_PIXELS / area_in2) ** 0.5)
    return dpi if dpi >= MIN_RASTER_DPI else None


_TEXT_MIMES = ("text/plain", "text/markdown", "text/csv")

# Spreadsheets: work-order exports, asset registries, inspection logs.
_SPREADSHEET_MIMES = (
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",  # .xlsx
    "application/vnd.ms-excel",                                          # .xls (xlsx-era files often mislabelled)
    "application/vnd.oasis.opendocument.spreadsheet",                    # .ods
)

# Email archives: the "scattered across email" corpus in the problem statement.
_EMAIL_MIMES = ("message/rfc822", "application/mbox", "text/rfc822-headers")

# Headers worth keeping — they carry the personnel/date entities NER looks for.
_EMAIL_HEADERS = ("Date", "From", "To", "Cc", "Subject")


_HIDDEN_OPEN = re.compile(r"<(script|style|head)\b", re.I)
_HIDDEN_CLOSE = {tag: re.compile(rf"</{tag}\s*>", re.I) for tag in ("script", "style", "head")}


def _without_hidden(html: str) -> str:
    """HTML without its script, style and head blocks. As one regex each unclosed opening tag scanned to
    the end of the text, so a 1 MB mail body held the only ingestion worker for minutes."""
    out, pos, unclosed = [], 0, set()
    for m in _HIDDEN_OPEN.finditer(html):
        tag = m.group(1).lower()
        if m.start() < pos or tag in unclosed:
            continue
        close = _HIDDEN_CLOSE[tag].search(html, m.end())
        if close is None:
            unclosed.add(tag)
            continue
        out.append(html[pos:m.start()])
        pos = close.end()
    return " ".join([*out, html[pos:]])


def _html_text(html: str) -> str:
    """The words of an HTML mail body. Never rendered, only read for entities and search."""
    html = _without_hidden(html)
    # `[^<>]`, not `[^>]`: a match that fails stops at the next tag instead of the end of the text.
    html = re.sub(r"(?i)<br\b[^<>]*>|</(p|div|tr|li|h[1-6])\s*>", "\n", html)
    lines = (" ".join(line.split()) for line in unescape(re.sub(r"<[^<>]*>", " ", html)).splitlines())
    return "\n".join(line for line in lines if line)


def _decode_text(data: bytes) -> str:
    """A text file's characters. Windows tools save UTF-16 (Notepad "Unicode") and cp1252 (Excel CSV):
    read as UTF-8 the first was noise and the second lost every degree and plus-minus sign."""
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode("utf-16", errors="replace")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def tiff_pages(file_bytes: bytes) -> int | None:
    """Pages in a TIFF (counted to one past the limit), 1 for any other image, None when it cannot be opened."""
    from PIL import Image

    try:
        with Image.open(io.BytesIO(file_bytes)) as img:
            if img.format != "TIFF":
                return 1
            # Not `n_frames`: it walks every page, and an 8 MB file can hold 80,000 empty ones (33 s).
            for page in range(1, MAX_PDF_PAGES + 1):
                try:
                    img.seek(page)
                except EOFError:
                    return page
            return MAX_PDF_PAGES + 1
    except Exception as exc:  # noqa: BLE001 - whatever is wrong with the file, its pages are unknown
        log.warning("ocr.image_unreadable", error=str(exc))
        return None


class OCRService:
    def __init__(self):
        import os
        self.api_key = os.getenv("NVIDIA_NIM_API_KEY", "")
        self.model = os.getenv("NVIDIA_NIM_OCR_MODEL", "nvidia/nemotron-ocr-v2")

    async def extract_text(
        self,
        file_bytes: bytes,
        mime_type: str = "application/pdf",
    ) -> dict[str, Any]:
        # Fast path: plain text files — decode directly, no API cost
        if mime_type in _TEXT_MIMES:
            text = _decode_text(file_bytes).strip()
            if "\x00" in text:  # not text in any encoding we know: held, never indexed as noise
                return self._empty("text_unreadable")
            if text:
                return self._native(text, "native_text")

        # Fast path: spreadsheets — structured cells, never an OCR problem
        if mime_type in _SPREADSHEET_MIMES:
            text = self._extract_spreadsheet(file_bytes)
            if text:
                return self._native(text, "spreadsheet")
            return self._empty("spreadsheet_unreadable")

        # Fast path: email archives (.eml / .mbox) — stdlib parsing, no API cost
        if mime_type in _EMAIL_MIMES:
            text = self._extract_email(file_bytes)
            if text:
                return self._native(text, "email")
            return self._empty("email_unreadable")

        # Fast path: native text from digital PDFs — no API cost
        if mime_type == "application/pdf":
            native = self._extract_native_pdf(file_bytes)
            scanned = native.pop("scanned_pages", [])
            if native["blocks"] and not scanned:
                return native
            blocks = [b for b in native["blocks"] if b["page"] not in scanned]
        else:
            scanned, blocks = [], []

        # Scanned/image document, or the scanned pages of a mixed PDF — rasterize and send to NIM.
        images = self._to_images(file_bytes, mime_type)
        if not images:
            return self._empty("could_not_rasterize")

        spans: list[tuple[str, float]] = [(b["text"], b["confidence"]) for b in blocks]
        native_pages = len(blocks)
        unread: int | None = None
        for page, (img_bytes, img_mime) in enumerate(images, start=1):
            if native_pages and page not in scanned:
                continue
            try:
                page_text, page_spans = await self._nim_ocr(img_bytes, img_mime)
            except PageUnread as exc:
                log.warning("ocr.page_unread", page=page, pages=len(images), reason=str(exc))
                # The document is held whatever the other pages say, so a provider outage costs one page's wait.
                unread = page
                break
            if page_text:
                spans.extend(page_spans)
                blocks.append({
                    "text": page_text,
                    "confidence": self._weighted_confidence(page_spans),
                    "page": page,
                    "extraction_method": "nim_ocr",
                })
        blocks.sort(key=lambda b: b["page"])

        if not blocks:
            return {**self._empty("nim_returned_no_text"), "page_unread": unread, "page_count": len(images)}

        full_text = "\n".join(b["text"] for b in blocks)
        confidence = self._weighted_confidence(spans)
        weak = [c for _, c in spans if c < _LOW_CONFIDENCE_SPAN]
        if weak:
            # Not an error — a degraded scan legitimately transcribes badly in places. Logged so a
            # document that reached the canonical graph on a passing average can still be traced.
            log.warning("ocr.low_confidence_spans", weak=len(weak), total=len(spans),
                        min_confidence=round(min(c for _, c in spans), 3),
                        overall_confidence=round(confidence, 3))
        return {
            "text": full_text,
            "blocks": blocks,
            # The model's own confidence, weighted by how much text each span carries — NOT the
            # hardcoded 0.95 this used to report. That constant meant a badly garbled scan and a
            # clean one were indistinguishable to every downstream gate, and the `< 0.7` quarantine
            # rule was being applied to a number that could never be below 0.7.
            "overall_confidence": confidence,
            # A single average cannot express "4 of 22 spans are unreliable", and the dangerous
            # failure here is one misread value (`16.2 bar` as `18.5 bar`), not a poor mean. These
            # carry that shape to anything that wants to act on it.
            "min_span_confidence": round(min((c for _, c in spans), default=0.0), 4),
            "low_confidence_spans": len(weak),
            "span_count": len(spans),
            # A page that failed is never dropped in silence: the caller holds the whole document.
            "page_unread": unread,
            "page_count": len(images),
            "requires_review": False,
            "block_count": len(blocks),
            "extraction_method": "native_pdf+nim_ocr" if native_pages else "nim_ocr",
            # Layer 3: text that came off an image, not out of a digital document. Scans and
            # field forms are where handwriting lives, so this flag — not a lowered confidence
            # score — is what marks it. Deliberately NOT scaling `overall_confidence`: that would
            # push these extractions under the 0.7 quarantine threshold and silently move real
            # facts out of the canonical graph, which is a retrieval regression, not a safeguard.
            "extraction_path": "ocr",
            "handwriting_suspect": True,
        }

    @staticmethod
    def _weighted_confidence(spans: list[tuple[str, float]]) -> float:
        """
        Mean of the model's per-span confidence, weighted by span length.

        Length-weighted rather than plain: a long garbled line should move the number more than a
        two-character margin mark. Measured on the corpus this is what separates the documents —
        plain mean rates the worst scan 0.805, weighted rates it 0.719, while the clean handwritten
        notes stay at 0.90.
        """
        chars = sum(len(text) for text, _ in spans)
        if not chars:
            return 0.0
        return round(sum(len(text) * conf for text, conf in spans) / chars, 4)

    async def _nim_ocr(self, img_bytes: bytes, img_mime: str) -> tuple[str, list[tuple[str, float]]]:
        """Returns (joined text, [(span text, span confidence), ...]), empty for a page with no text on it.

        Raises `PageUnread` when the page could not be read. A failure used to come back as the same
        empty result, so one timeout on page 3 of 9 dropped that page and the document still passed.
        """
        if not self.api_key:
            log.error("ocr.no_nim_key", hint="Set NVIDIA_NIM_API_KEY in .env")
            raise PageUnread("no OCR key configured")

        b64 = base64.b64encode(img_bytes).decode()
        if len(b64) > _NIM_IMAGE_SIZE_LIMIT:
            shrunk = self._shrink_for_inline(img_bytes)
            if shrunk is None:
                log.error("ocr.image_too_large", b64_len=len(b64), limit=_NIM_IMAGE_SIZE_LIMIT,
                          hint="Could not re-encode under the inline limit; use the NIM assets API")
                raise PageUnread("image too large")
            img_bytes, img_mime = shrunk
            b64 = base64.b64encode(img_bytes).decode()
            log.info("ocr.image_downscaled", b64_len=len(b64), limit=_NIM_IMAGE_SIZE_LIMIT, mime=img_mime)

        # CV API: model name in URL, "input" array (not chat messages format)
        url = f"{_NIM_CV_BASE}/{self.model}"
        payload = {
            "input": [
                {"type": "image_url", "url": f"data:{img_mime};base64,{b64}"}
            ]
        }

        try:
            for delay in (*_PAGE_RETRY_DELAYS_S, None):
                try:
                    resp = await shared_client(60.0).post(
                        url,
                        headers={
                            "Authorization": f"Bearer {self.api_key}",
                            "Accept": "application/json",
                            "Content-Type": "application/json",
                        },
                        json=payload,
                        timeout=60.0,
                    )
                    resp.raise_for_status()
                    break
                except httpx.HTTPError as exc:
                    code = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
                    if delay is None or (code is not None and code != 429 and code < 500):
                        raise
                    log.info("ocr.page_retry", status=code, error=type(exc).__name__, wait_s=delay)
                    await asyncio.sleep(delay)
            body = resp.json()
            # CV API response: {"data": [{"index": 0, "text_detections": [...]}]}
            detections = body.get("data", [{}])[0].get("text_detections", [])
            if not detections:
                # The model ran and saw no text. Distinct from the case below on purpose.
                log.info("ocr.no_detections", model=self.model)
                return "", []
            spans = [s for s in (self._detection_span(d) for d in detections) if s[0]]
            text = "\n".join(s[0] for s in spans).strip()
            if not text:
                # Detections came back but none yielded text — a schema mismatch, not a blank page.
                # This is the failure that hid the original bug: it used to be indistinguishable
                # from "no detections", so a response-key change read as a model limitation.
                log.error("ocr.detections_unparsed", model=self.model, detection_count=len(detections),
                          observed_keys=sorted({k for d in detections[:3] if isinstance(d, dict) for k in d}),
                          hint="text_detections present but no text field matched — CV schema changed?")
                raise PageUnread("OCR response not understood")
            return text, spans
        except PageUnread:
            raise
        except httpx.HTTPStatusError as exc:
            log.error("ocr.nim_error", status=exc.response.status_code, body=exc.response.text[:200])
            raise PageUnread(f"OCR service answered {exc.response.status_code}") from exc
        except Exception as exc:
            log.error("ocr.nim_failed", error=str(exc))
            raise PageUnread("OCR request failed") from exc

    @staticmethod
    def _detection_text(detection: Any) -> str:
        """
        Pull the text out of one CV-API detection.

        The live response keys each detection `{"bounding_box": ..., "text_prediction": {"text": ...}}`.
        This used to read `label` or `text`, which the response has never carried, so every line
        resolved to "" and the caller reported `nim_returned_no_text` — read ever since as the
        documented "no handwriting model" limitation. It was a key name: the model transcribes the
        corpus's handwritten notes at 0.91 confidence. `label`/`text` stay as fallbacks so a future
        schema does not re-break this silently.
        """
        if not isinstance(detection, dict):
            return ""
        prediction = detection.get("text_prediction")
        if isinstance(prediction, dict) and prediction.get("text"):
            return str(prediction["text"])
        for key in ("label", "text"):
            if detection.get(key):
                return str(detection[key])
        return ""

    @classmethod
    def _detection_span(cls, detection: Any) -> tuple[str, float]:
        """
        One detection as (text, confidence).

        Confidence defaults to 0.0 when the response omits it, never to a flattering constant: an
        unknown confidence must not be able to lift a document over the quarantine threshold.
        """
        text = cls._detection_text(detection)
        confidence = 0.0
        if isinstance(detection, dict):
            prediction = detection.get("text_prediction")
            if isinstance(prediction, dict) and isinstance(prediction.get("confidence"), (int, float)):
                confidence = float(prediction["confidence"])
        return text, confidence

    @staticmethod
    def _shrink_for_inline(img_bytes: bytes) -> tuple[bytes, str] | None:
        """
        Re-encode an oversized image to fit the CV API's inline base64 ceiling.

        Thin wrapper around `image_utils.shrink_image_for_nim` — algorithm and
        constant now live there so OCR and PID share a single implementation.
        Returns raw (bytes, mime) because the CV API call in `_nim_ocr` passes
        bytes directly, unlike the VLM path which needs a b64 string.
        """
        return shrink_image_for_nim(img_bytes)

    def _extract_native_pdf(self, pdf_bytes: bytes) -> dict[str, Any]:
        try:
            import fitz
            doc = fitz.open(stream=pdf_bytes, filetype="pdf")
            if doc.page_count > MAX_PDF_PAGES:
                pages = doc.page_count
                doc.close()
                log.warning("ocr.pdf_too_many_pages", pages=pages, limit=MAX_PDF_PAGES)
                return {"text": "", "blocks": [], "overall_confidence": 0.0,
                        "requires_review": True, "block_count": 0, "extraction_method": "error",
                        "extraction_path": "unknown", "handwriting_suspect": False}
            blocks = []
            scanned = []  # pages whose content is a picture: their text layer, if any, is not the page
            for page_num, page in enumerate(doc):
                text = page.get_text().strip()
                if self._is_scanned_page(page, text):
                    scanned.append(page_num + 1)
                if text:
                    blocks.append({
                        "text": text,
                        "confidence": 0.95,
                        "page": page_num + 1,
                        "extraction_method": "native_pdf",
                    })
            doc.close()
            full_text = "\n".join(b["text"] for b in blocks)
            return {
                "text": full_text,
                "blocks": blocks,
                "overall_confidence": 0.95 if blocks else 0.0,
                "requires_review": False,
                "block_count": len(blocks),
                "extraction_method": "native_pdf",
                # Text layer parsed straight out of the PDF — no image was read.
                "extraction_path": "native",
                "handwriting_suspect": False,
                "scanned_pages": scanned,
            }
        except Exception as exc:
            log.error("ocr.native_pdf_failed", error=str(exc))
            return {"text": "", "blocks": [], "overall_confidence": 0.0,
                    "requires_review": True, "block_count": 0, "extraction_method": "error",
                    "extraction_path": "unknown", "handwriting_suspect": False}

    @staticmethod
    def _is_scanned_page(page: Any, text: str) -> bool:
        """Whether a PDF page's content is an image its text layer does not carry.

        No text and anything drawn on it, or a near-full-page image with only a stamp's worth of text.
        A searchable scan (full-page image plus its own OCR text) has plenty of text and is not one.
        """
        if not text:
            return bool(page.get_images() or page.get_drawings())
        if len(text) > _SCAN_MAX_TEXT:
            return False
        covered = sum(abs((i["bbox"][2] - i["bbox"][0]) * (i["bbox"][3] - i["bbox"][1])) for i in page.get_image_info())
        return covered >= _SCAN_COVERAGE * abs(page.rect.width * page.rect.height)

    def _native(self, text: str, method: str) -> dict[str, Any]:
        """Result envelope for extraction paths that need no OCR model."""
        return {
            "text": text,
            "blocks": [{"text": text, "confidence": 1.0, "page": 1, "extraction_method": method}],
            "overall_confidence": 1.0,
            "requires_review": False,
            "block_count": 1,
            "extraction_method": method,
            # Digital text — parsed, not read off an image. Handwriting cannot be present.
            "extraction_path": "native",
            "handwriting_suspect": False,
        }

    @staticmethod
    def _extract_spreadsheet(file_bytes: bytes) -> str:
        """
        Flattens every sheet to tab-separated rows, prefixed by sheet name.

        openpyxl rather than hand-rolling zip+XML: xlsx cell typing (dates stored as
        serial numbers, shared vs inline strings) is exactly the kind of silent
        corruption that must not reach the knowledge graph. read_only streams rows
        instead of loading the whole workbook.
        """
        try:
            import zipfile

            import openpyxl

            # A small archive can declare gigabytes once inflated (shared strings are read whole).
            with zipfile.ZipFile(io.BytesIO(file_bytes)) as archive:
                if sum(i.file_size for i in archive.infolist()) > MAX_SPREADSHEET_UNZIPPED_BYTES:
                    log.warning("ocr.spreadsheet_too_large", reason="unzipped_size")
                    return ""
            wb = openpyxl.load_workbook(io.BytesIO(file_bytes), read_only=True, data_only=True)
        except Exception as exc:
            log.warning("ocr.spreadsheet_open_failed", error=str(exc))
            return ""

        lines: list[str] = []
        scanned = 0
        try:
            for sheet in wb.worksheets:
                rows = []
                for row in sheet.iter_rows(values_only=True):
                    scanned += 1
                    if scanned > MAX_SPREADSHEET_ROWS:
                        log.warning("ocr.spreadsheet_too_large", reason="rows", limit=MAX_SPREADSHEET_ROWS)
                        return ""
                    if any(c is not None for c in row[MAX_SPREADSHEET_COLUMNS:]):
                        log.warning("ocr.spreadsheet_too_large", reason="columns", limit=MAX_SPREADSHEET_COLUMNS)
                        return ""
                    rows.append("\t".join("" if c is None else str(c) for c in row[:MAX_SPREADSHEET_COLUMNS]))
                rows = [r for r in rows if r.strip()]
                if rows:
                    lines.append(f"# Sheet: {sheet.title}")
                    lines.extend(rows)
        except Exception as exc:
            # Half a workbook is not the workbook: unreadable, so it is held, not filed as complete.
            log.warning("ocr.spreadsheet_read_failed", error=str(exc))
            return ""
        finally:
            wb.close()

        return "\n".join(lines).strip()

    @staticmethod
    def _extract_email(file_bytes: bytes) -> str:
        """
        Extracts headers + plaintext bodies from a .eml or .mbox archive.

        stdlib `email` only — no dependency needed. An mbox is concatenated messages
        separated by a line starting "From "; splitting on that is the format's own
        delimiter. Attachments are listed by filename, not decoded: their bytes belong
        in the vault as their own documents, not inlined into this one's text.
        """
        from email import message_from_bytes
        from email.message import Message

        raw = file_bytes.lstrip()
        # mbox: split on the "From " line that opens each message.
        chunks = [c for c in raw.split(b"\nFrom ") if c.strip()] if raw.startswith(b"From ") else [raw]

        def render(msg: Message) -> str:
            parts: list[str] = []
            for header in _EMAIL_HEADERS:
                value = msg.get(header)
                if value:
                    parts.append(f"{header}: {value}")

            attachments: list[str] = []
            bodies: dict[str, list[str]] = {"text/plain": [], "text/html": []}
            for part in msg.walk() if msg.is_multipart() else [msg]:
                disposition = str(part.get("Content-Disposition") or "")
                if "attachment" in disposition:
                    name = part.get_filename()
                    if name:
                        attachments.append(name)
                    continue
                if part.get_content_type() in bodies:
                    payload = part.get_payload(decode=True) or b""
                    try:
                        body = payload.decode(part.get_content_charset() or "utf-8", errors="replace")
                    except LookupError:  # a charset name Python does not know: the text is still there
                        body = payload.decode("utf-8", errors="replace")
                    if body.strip():
                        bodies[part.get_content_type()].append(body.strip())

            # An HTML-only message (most mail clients) used to be filed as its headers alone.
            if not bodies["text/plain"]:
                bodies["text/plain"] = [t for t in map(_html_text, bodies["text/html"]) if t]
            for body in bodies["text/plain"]:
                parts += ["", body]

            if attachments:
                parts.append(f"\n[Attachments: {', '.join(attachments)}]")
            return "\n".join(parts).strip()

        rendered = []
        for i, chunk in enumerate(chunks):
            try:
                rendered.append(render(message_from_bytes(chunk if i == 0 else b"From " + chunk)))
            except Exception as exc:
                log.warning("ocr.email_parse_failed", index=i, error=str(exc))

        return "\n\n---\n\n".join(r for r in rendered if r).strip()

    def _to_images(self, file_bytes: bytes, mime_type: str) -> list[tuple]:
        """Returns list of (image_bytes, mime) — one per page for PDFs, one for images."""
        if mime_type == "application/pdf":
            try:
                import fitz
                doc = fitz.open(stream=file_bytes, filetype="pdf")
                try:
                    if doc.page_count > MAX_PDF_PAGES:
                        log.warning("ocr.pdf_too_many_pages", pages=doc.page_count, limit=MAX_PDF_PAGES)
                        return []
                    pages = []
                    total = 0
                    for page in doc:
                        # 96 DPI keeps base64 under the 180KB CV API inline limit for typical A4
                        dpi = capped_dpi(page.rect.width, page.rect.height, 96)
                        if dpi is None:
                            log.warning("ocr.pdf_page_size_rejected", width_pt=page.rect.width, height_pt=page.rect.height)
                            return []
                        png = page.get_pixmap(dpi=dpi).tobytes("png")
                        total += len(png)
                        if total > MAX_RASTER_TOTAL_BYTES:
                            log.warning("ocr.pdf_raster_too_large", limit=MAX_RASTER_TOTAL_BYTES)
                            return []
                        pages.append((png, "image/png"))
                finally:
                    doc.close()
                return pages
            except Exception as exc:
                log.error("ocr.rasterize_failed", error=str(exc))
                return []
        # A scanner saves a whole document as one TIFF. Sent as it was, only its first page was read and
        # the document passed with the others missing.
        pages = tiff_pages(file_bytes)
        if pages is None and mime_type == "image/tiff":
            return []
        if pages and pages > 1:
            return self._tiff_images(file_bytes)
        return [(file_bytes, mime_type)]

    @staticmethod
    def _tiff_images(file_bytes: bytes) -> list[tuple]:
        """Every page of a TIFF as PNG, or none of them when the file is over a ceiling or damaged."""
        from PIL import Image, ImageSequence

        pages: list[tuple] = []
        total = 0
        try:
            with Image.open(io.BytesIO(file_bytes)) as img:
                for frame in ImageSequence.Iterator(img):
                    if len(pages) >= MAX_PDF_PAGES or frame.width * frame.height > MAX_RASTER_PIXELS:
                        log.warning("ocr.tiff_over_limit", page=len(pages) + 1, width=frame.width, height=frame.height)
                        return []
                    out = io.BytesIO()
                    frame.convert("RGB").save(out, format="PNG")
                    total += out.tell()
                    if total > MAX_RASTER_TOTAL_BYTES:
                        log.warning("ocr.tiff_raster_too_large", limit=MAX_RASTER_TOTAL_BYTES)
                        return []
                    pages.append((out.getvalue(), "image/png"))
        except Exception as exc:  # noqa: BLE001 - a damaged page: the whole document goes to review
            log.error("ocr.tiff_unreadable", page=len(pages) + 1, error=str(exc))
            return []
        return pages

    @staticmethod
    def _empty(reason: str) -> dict[str, Any]:
        return {
            "text": "",
            "blocks": [],
            "overall_confidence": 0.0,
            "requires_review": True,
            "block_count": 0,
            "extraction_method": "error",
            "error": reason,
            "extraction_path": "unknown",
            "handwriting_suspect": False,
        }
