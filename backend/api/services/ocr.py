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

from api.services.email_archive import read_email
from api.services.http import shared_client
from api.services.image_utils import _NIM_IMAGE_SIZE_LIMIT, MAX_DECODED_PIXELS, as_seen, plain, shrink_image_for_nim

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
_PICTURE_COVERAGE = 0.12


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
MAX_SPREADSHEET_CHARS = 20_000_000       # one long cell repeated in every row fills gigabytes from a tiny file
MAX_COMMENTS_BYTES = 10 * 1024 * 1024    # parsed whole, so it takes many times its size in memory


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


_UP = str.maketrans("0123456789+-−", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁻")


def _raised(words: str) -> str:
    """Raised print as raised signs. As plain ones, 16 bar with footnote 1 was filed as 161 bar, and 10⁵ as 105."""
    return words.translate(_UP) if re.fullmatch(r"[\d\s+−-]+", words) else words


# A "<" opens a tag only before a name. "run at P < 16 bar and flow > 5 m3/h" lost everything up to the next ">".
_TAG_RE = re.compile(r"<(?:[!?][^<>]*|/?[A-Za-z][\w:.-]*(?:\s*/?|\s(?=[^<>]*=)[^<>]*|\s+(?:nowrap|noshade|disabled|checked|selected|hidden)\b[^<>]*))>")
# These break no word: "1<b>6</b>.2 bar" is 16.2 bar on the screen.
_INLINE_RE = re.compile(r"</?(?:b|i|u|em|strong|span|font|small|big|mark)(?:\s[^<>]*)?>", re.IGNORECASE)
_CSS_STRUCK_RE = re.compile(r"(?is)<(span|p|td|div|li|font|a)\b(?=[^<>]*line-through)[^<>]*>((?:[^<]*(?:<(?!/\1)[^<]*){0,40}))</\1\s*>")


def _html_text(html: str) -> str:
    """The words of an HTML mail body. Never rendered, only read for entities and search."""
    html = _without_hidden(html)
    html = re.sub(r"(?i)(?<!\s)\s*<sup\b[^<>]*>([^<]{1,20})</sup\s*>", lambda m: _raised(unescape(m[1]).strip()), html)
    html = re.sub(r"(?i)<sub\b[^<>]*>([^<]{1,20})</sub\s*>", r"\1", html)
    html = _CSS_STRUCK_RE.sub(r"\2 (crossed out) ", html)
    # `[^<>]`, not `[^>]`: a match that fails stops at the next tag instead of the end of the text.
    html = re.sub(r"(?i)</(?:s|strike|del)\s*>", " (crossed out) ", html)
    html = re.sub(r"(?i)<br\b[^<>]*>|</(p|div|tr|li|h[1-6])\s*>", "\n", html)
    lines = (" ".join(line.split()) for line in unescape(_TAG_RE.sub(" ", _INLINE_RE.sub("", html))).splitlines())
    return "\n".join(line for line in lines if line)


_LETTER_RUN_RE = re.compile(r"[^\W\d_\x00-\x7f]{3,}")
# What other alphabets look like when they are read as Western: Turkish, Romanian and Lithuanian letters become þ ð ý, Hungarian ő an õ,
# Polish ł a "³" inside a word, Japanese a row of ƒ, and a DOS file shows "85 øC".
# A sign of measure between letters is none of that: "kg/cm²g", "m³STP", "NºP-101", and a ø on its own is a diameter.
_LETTER = "[A-Za-zÀ-ÖØ-öø-ÿŠšŽžŒœ]"
_IN_A_WORD_RE = re.compile(rf"(?<={_LETTER})ø|ø(?={_LETTER})")
_OTHER_LETTERS_RE = re.compile(
    rf"[ðþýÐÞÝƒˆ]|[õÕ](?!-?\s*\n\s*[eE]|[eE])|(?<={_LETTER})(?!(?<=m)[²³](?:[A-Z]|(?:[a-z]|abs|gauge)\b)|(?<=[Nn])º)[³¹²¿¼½¾ºª„”¤¦§¸](?={_LETTER})"
    r"|\d\s?ø\s?[CF]\b")


def _other_letters(text: str) -> bool:
    if _OTHER_LETTERS_RE.search(text):
        return True
    # No language has an ø inside a word and an è in the same sentence.
    return any(re.search("[èìùêë]", re.split(r"[.\n]", text[max(m.start() - 400, 0):m.start()])[-1] + re.split(r"[.\n]", text[m.end():m.end() + 400])[0])
               for m in _IN_A_WORD_RE.finditer(text))


def _decode_text(data: bytes) -> tuple[str, bool]:
    """A text file's characters, and whether they are sure. Windows tools save UTF-16 (Notepad "Unicode") and cp1252
    (Excel CSV): read as UTF-8 the first was noise and the second lost every degree and plus-minus sign.

    A file that is neither names no alphabet. Western letters stand alone or in pairs ("Überprüfung", "Descrição"); more
    side by side are another alphabet, and so are letters that no Western language mixes. Such a file is held: read as
    Western, its words are wrong."""
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode("utf-16", errors="replace"), True
    try:
        return data.decode("utf-8-sig"), True
    except UnicodeDecodeError:
        text = data.decode("cp1252", errors="replace")
        return text, "\ufffd" not in text and not _LETTER_RUN_RE.search(re.sub(r"(?i)æøå|åäö|äöüß?", "", text)) and not _other_letters(text)


# What a person reads when a file stops here, instead of the reader's own word for it.
_SAID = {
    "text_unreadable": "This file holds something other than text. Save it as a text file (UTF-8) or as PDF and upload that.",
    "letters_unsure": "This file does not say which alphabet it is written in, and its letters look wrong. Save it as UTF-8 and upload that.",
    "spreadsheet_unreadable": "This spreadsheet could not be read: it is empty, damaged or too large. Save it again as .xlsx, or split it, and upload that.",
    "email_unreadable": "No message could be read from this email file. Save the email again as .eml or PDF and upload that.",
    "could_not_rasterize": f"This file could not be opened as pages: it is damaged, or it has more than {MAX_PDF_PAGES} pages or very large ones. Split it or save it again, and upload that.",
    "nim_returned_no_text": "No words were found on this scan. Upload a clearer copy, or check that it is not blank.",
}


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


# --- what stands beside the words of a file ------------------------------------------------------


_STYLES = 32768 | 2  # pymupdf TEXT_COLLECT_STYLES and TEXT_PRESERVE_WHITESPACE


def _pdf_words(page: Any, blocks: list[dict]) -> str:
    """The page's text, with raised figures as such."""
    if not any(span["flags"] & 1 and re.search(r"\d", span["text"]) for b in blocks for line in b.get("lines", ()) for span in line["spans"]):
        return page.get_text().strip()
    return "\n".join("".join(_raised(s["text"]) if s["flags"] & 1 else s["text"] for s in line["spans"]) for b in blocks for line in b.get("lines", ())).strip()


def _stands_in(said: str, text: str) -> bool:
    """Whether the page says it already, as words of its own: the note "60 bar" is not in "160 bar"."""
    return re.search(rf"(?<![\w.,]){re.escape(said)}(?!\w|[.,]\d)", text) is not None


def _pdf_notes(page: Any, text: str, blocks: list[dict]) -> tuple[list[str], list[str]]:
    """(comments and filled-in form fields of a page, the words somebody crossed out). None of them is in its text."""
    notes, crossed, layer, ruled = [], [], None, None
    for mark in page.annots() or []:
        said = " ".join((mark.info.get("content") or "").split())
        if mark.type[1] == "StrikeOut" and len(crossed) < 20:  # a few are named, the rest is "and more"
            layer = layer or page.get_textpage()
            if words := page.get_textbox(mark.rect, textpage=layer).strip():
                crossed.append(words)
        if said and not _stands_in(said, text):
            notes.append(f"[Note on the page: {said}]")
    # Struck through by the program that wrote the page (Word, for one), not by a mark on top of it.
    for line in (line for b in blocks for line in b.get("lines", ())):
        for span in line["spans"]:
            if span["char_flags"] & 1 and (words := span["text"].strip()):
                if ruled is None:
                    ruled = [d["rect"] for d in page.get_cdrawings()]
                (x0, y0, x1, y1), (ends_at_0, _, ends_at_1, _) = span["bbox"], line["bbox"]
                # A label can sit on its own pipe in a drawing. A line that crosses words out ends with them.
                over = [r for r in ruled if r[0] <= x0 + 2 and r[2] >= x1 - 2 and y0 < (r[1] + r[3]) / 2 < y1 and r[3] - r[1] < y1 - y0]
                if not over or any(r[2] - r[0] <= (ends_at_1 - ends_at_0) * 1.2 + 4 for r in over):
                    crossed.append(words)
    for box in page.widgets() or []:
        value = str(box.field_value or "").strip()
        if value and value not in ("Off", "0") and not _stands_in(value, text):
            notes.append(f"{box.field_label or box.field_name or 'Field'}: {value}")
    return notes, crossed


# A number format taken apart: quoted words, an escaped sign, a skipped width ("_)"), a colour or currency in brackets, anything else.
_FORMAT_RE = re.compile(r'"[^"]*"|\\.|[_*].|\[[^\]]*\]|.', re.DOTALL)


def _section(form: str, value: float) -> tuple[str, float]:
    """The part of a number format that the sheet uses for this value, and the value to print with it. `[<1]0.00" mbar";0.00" bar"`
    prints 5 as 5 bar: with the first part it was filed as 5 mbar."""
    parts = re.findall(r'(?:"[^"]*"|\\.|\[[^\]]*\]|[^;"\\\[])+|(?<=;)(?=;|$)', form) or [""]
    rules = [re.match(r"(?:\[[^\]<>=]*\])*\[(<=|>=|<>|<|>|=)\s*(-?[\d.]+)\]", p) for p in parts[:2]]
    if any(rules):
        for part, rule in zip(parts, rules, strict=False):
            if rule is None or {"<": value < (n := float(rule[2])), ">": value > n, "=": value == n, "<=": value <= n, ">=": value >= n, "<>": value != n}[rule[1]]:
                return part, value
        return parts[min(2, len(parts) - 1)], value
    if value < 0 and len(parts) > 1:
        return re.sub(r'^((?:\[[^\]]*\]|"[^"]*"|\s)*)\\?-', r"\1", parts[1]), value  # the value carries its own minus
    return parts[2] if value == 0 and len(parts) > 2 else parts[0], value


def _cell_words(cell: Any) -> str:
    """A cell as the sheet shows it: 0.85 under "0%" is "85 %", 16.2 under '0.0" bar"' is "16.2 bar", 7 under '"P-"000' is "P-007"."""
    value = cell.value
    if value is None:
        return ""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return str(value)
    if isinstance(value, float):
        value = float(f"{value:.12g}")  # a calculated 16.2 is stored as 16.200000000000003
    form, value = _section(getattr(cell, "number_format", None) or "", value)
    before, digits, after, percent, mask = "", "", "", False, []
    for token in _FORMAT_RE.findall(form):
        said = token[1:-1] if token[0] == '"' and len(token) > 1 else token[1:] if token[0] == "\\" else token if token in " -/€$£" else ""
        percent = percent or token == "%"
        mask.append((token in "0#?", said))
        if token in "0#?.,":
            digits += token
        elif digits:
            after += said
        else:
            before += said
    if not digits:  # `0.0" bar";;"closed"`: a zero is shown as the word
        return before.strip() if value == 0 and '"' in form and before.strip() else str(value)
    places = [i for i, (is_digit, _) in enumerate(mask) if is_digit]
    if isinstance(value, int) and value >= 0 and "." not in digits and "," not in digits and any(said for _, said in mask[places[0]:places[-1]]):
        left, out = str(value).zfill(digits.count("0")), ""  # `"P-"00-000` prints 12005 as P-12-005
        for i in range(len(mask) - 1, -1, -1):
            is_digit, said = mask[i]
            out = (left if i == places[0] else left[-1:] if is_digit else said) + out
            left = left[:-1] if is_digit else left
        return out.strip()
    if percent:
        return f"{before}{round(value * 100, 8):.10g} %{after}".strip()
    if thousands := len(digits) - len(digits.rstrip(",")):
        value = f"{round(value / 1000 ** thousands, 8):.10g}"
    padded = str(value).zfill(digits.split(".")[0].count("0")) if isinstance(value, int) and value >= 0 else str(value)
    before, after = before.lstrip(), after.rstrip()
    return f"{before}{' ' * before[-1:].isalnum()}{padded}{' ' * after[:1].isalnum()}{after}"


_ODS_MIME = "application/vnd.oasis.opendocument.spreadsheet"
# `[^<>]`, not `[^>]`: a match that fails stops at the next tag instead of the end of the file. `t="str"` with nothing in it is a result: no text.
_NO_RESULT_RE = re.compile(rb'<c\b(?![^<>]*\bt="str")[^<>]*>\s*<f\b(?:[^<>]*/>|[^<>]*>[^<]*</f>)\s*(?:<v\s*/>|<v></v>)?\s*</c>')
_BOX_TEXT_RE = re.compile(r"<a:t>([^<]*)</a:t>|(</a:p>)")
_STRUCK_RE = re.compile(rb'<strike(?:\s*/>|\s+val="(?:1|true)")')
_LOGO_BYTES = 15_000
_RUN_RE = re.compile(rb"<r>(?:(?!</?r>).)*</r>", re.DOTALL)
_STRUCK_SAID = "Some words in this workbook may be crossed out, and were read as if they still stand."


def _with_raised_runs(file_bytes: bytes) -> bytes:
    """The workbook with raised figures as raised signs and crossed-out words marked, where only a part of a cell is
    printed so. The library joins the parts: 16 bar with footnote 1 was read as 161 bar."""
    import zipfile

    def one(m: re.Match[bytes]) -> bytes:
        run = m.group()
        said = re.search(rb"<t\b[^>]*>([^<]*)</t>", run)
        if not said:
            return run
        words = said[1].decode("utf-8", "replace")
        if re.search(rb'<vertAlign\s+val="superscript"', run):
            words = _raised(words)
        if _STRUCK_RE.search(run) and words.strip():
            words = f"{words.rstrip()} (crossed out) "
        return run[: said.start()] + b'<t xml:space="preserve">' + words.encode() + b"</t>" + run[said.end():]

    with zipfile.ZipFile(io.BytesIO(file_bytes)) as archive:
        changed = {}
        for name in archive.namelist():
            if name == "xl/sharedStrings.xml" or name.startswith("xl/worksheets/") and name.endswith(".xml"):
                part = archive.read(name)
                if b"<r>" in part and (b"superscript" in part or _STRUCK_RE.search(part)):
                    changed[name] = _RUN_RE.sub(one, part)
        if not changed:
            return file_bytes
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as copy:
            for name in archive.namelist():
                copy.writestr(name, changed.get(name) or archive.read(name))
    return out.getvalue()


def _paragraphs(node: Any) -> Any:
    """The paragraphs of a cell, lists and text boxes included, comments left out. Never one inside another."""
    for part in node:
        if part.tag.endswith(("}p", "}h")):
            yield part
        elif not part.tag.endswith("}annotation"):
            yield from _paragraphs(part)


def _beside_the_cells(file_bytes: bytes) -> tuple[list[str], list[str]]:
    """(comments of a workbook, what in it was not read). The cells were read already, so its size is checked."""
    import zipfile
    from xml.etree import ElementTree

    notes, unread, no_result = [], [], 0
    with zipfile.ZipFile(io.BytesIO(file_bytes)) as archive:
        names = archive.namelist()
        for name in names:
            if re.fullmatch(r"xl/comments\w*\d*\.xml|xl/comments/.+\.xml", name):
                try:
                    if archive.getinfo(name).file_size > MAX_COMMENTS_BYTES:
                        raise ValueError("too large")
                    comments = list(ElementTree.fromstring(archive.read(name)).iter())
                except Exception as exc:  # noqa: BLE001 - the cells were read, so the workbook is kept
                    log.warning("ocr.comments_unreadable", error=str(exc))
                    if (missed := "The comments in this workbook could not be read.") not in unread:
                        unread.append(missed)
                    continue
                for comment in comments:
                    if comment.tag.endswith("}comment") and (said := " ".join("".join(comment.itertext()).split())):
                        notes.append(f"[Comment on cell {comment.get('ref')}: {said}]")
            elif name.startswith("xl/worksheets/"):
                no_result += len(_NO_RESULT_RE.findall(archive.read(name)))
            elif re.fullmatch(r"xl/drawings/[^/]+\.xml", name):
                box = unescape("".join(words or " " for words, _ in _BOX_TEXT_RE.findall(archive.read(name).decode("utf-8", "replace"))))
                notes += [f"[Text box: {said}]"] if (said := " ".join(box.split())) else []
            elif name == "content.xml" and re.search(rb'text-line-through-style="(?!none)', archive.read(name)):
                unread.append(_STRUCK_SAID)
        # A small one is a logo, as on a page and in a mail.
        pictures = any(n.startswith("xl/charts/") or n.startswith(("xl/media/", "Pictures/")) and archive.getinfo(n).file_size > _LOGO_BYTES for n in names)
    if pictures:
        unread.append("The pictures and charts in this workbook were not read.")
    if no_result:
        unread.append(f"{no_result} {'cell has' if no_result == 1 else 'cells have'} a formula without a saved result, so {'it was' if no_result == 1 else 'they were'} left out. Open the file in Excel, save it and upload it again.")
    return notes, unread


def _extract_ods(file_bytes: bytes) -> str:
    """The sheets of an OpenDocument workbook as tab-separated rows, each cell as the sheet shows it. Same ceilings as .xlsx."""
    import zipfile
    from xml.etree import ElementTree

    lines: list[str] = []
    row: list[str] = []
    notes: list[str] = []
    raised: set[str] = set()
    rows = chars = length = empties = 0
    try:
        with zipfile.ZipFile(io.BytesIO(file_bytes)) as archive:
            if sum(i.file_size for i in archive.infolist()) > MAX_SPREADSHEET_UNZIPPED_BYTES:  # all of it: `_beside_the_cells` reads more parts
                return ""
            for event, node in ElementTree.iterparse(archive.open("content.xml"), events=("start", "end")):
                kind = node.tag.rpartition("}")[2]
                said = {k.rpartition("}")[2]: v for k, v in node.attrib.items()} if kind.startswith("table") or kind == "covered-table-cell" else {}
                if event == "start":
                    if kind == "table":
                        lines.append(f"# Sheet: {said.get('name', '')}")
                elif kind == "style" and any(k.endswith("}text-position") and v.startswith("super") for p in node for k, v in p.attrib.items()):
                    raised.update(v for k, v in node.attrib.items() if k.endswith("}name"))
                elif kind in ("table-cell", "covered-table-cell"):
                    # Lists and text boxes inside the cell too: every paragraph that is no comment.
                    for gap in node.iter():
                        if gap.tag.endswith(("}s", "}tab", "}line-break")):  # a space, a tab and a new line are elements, not text
                            gap.text = " "
                        elif gap.tag.endswith("}span") and gap.text and raised.intersection(gap.attrib.values()):
                            gap.text = _raised(gap.text)
                    words = " ".join(" ".join("".join(p.itertext()).split()) for p in _paragraphs(node)) or said.get("value") or said.get("string-value") or ""
                    notes += [f"[Comment: {' '.join(' '.join(a.itertext()).split())}]" for a in node if a.tag.endswith("}annotation")]
                    copies = min(max(int(said.get("number-columns-repeated", 1)), 1), MAX_SPREADSHEET_COLUMNS + 1)
                    if not words:  # a sheet ends in thousands of empty cells
                        empties = min(empties + copies, MAX_SPREADSHEET_COLUMNS + 1)
                        continue
                    length += len(words) * copies
                    if length > MAX_SPREADSHEET_CHARS or len(row) + empties + copies > MAX_SPREADSHEET_COLUMNS:
                        log.warning("ocr.spreadsheet_too_large", reason="ods")
                        return ""
                    row += [""] * empties + [words] * copies
                    empties = 0
                elif kind == "shapes":  # text boxes that float over the sheet
                    notes += [f"[Text box: {words}]" for box in node if (words := " ".join(" ".join(box.itertext()).split()))]
                elif kind == "table-row":
                    if line := "\t".join(row):
                        copies = max(int(said.get("number-rows-repeated", 1)), 1)  # minus a million rows made room for a million more
                        rows += copies
                        chars += copies * len(line)
                        if rows > MAX_SPREADSHEET_ROWS or len(row) > MAX_SPREADSHEET_COLUMNS or chars > MAX_SPREADSHEET_CHARS:
                            log.warning("ocr.spreadsheet_too_large", reason="ods")
                            return ""
                        lines += [line] * copies
                    row, length, empties = [], 0, 0
                    node.clear()
    except Exception as exc:  # noqa: BLE001 - half a workbook is not the workbook: held, not filed as complete
        log.warning("ocr.spreadsheet_read_failed", error=str(exc))
        return ""
    return "\n".join([*lines, *notes]).strip() if any(not line.startswith("# Sheet: ") for line in lines) else ""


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
            text, sure = _decode_text(file_bytes)
            if "\x00" in text or not text.strip():  # not text in any encoding we know: held, never indexed as noise
                return self._empty("text_unreadable")
            result = self._native(text.strip(), "native_text")
            # Held with its text, so a person who finds it right can release it.
            return result if sure else {**result, "overall_confidence": _UNUSABLE_OVERALL / 2, "error": _SAID["letters_unsure"]}

        # Fast path: spreadsheets — structured cells, never an OCR problem
        if mime_type in _SPREADSHEET_MIMES:
            read = _extract_ods if mime_type == _ODS_MIME else self._extract_spreadsheet
            if text := await asyncio.to_thread(read, file_bytes):
                notes, unread = await asyncio.to_thread(_beside_the_cells, file_bytes)
                if " (crossed out)" in text:
                    unread.append("Some cells are crossed out. They are in the text, marked as crossed out.")
                return self._native("\n".join([text, *notes]), "spreadsheet") | {"not_read": unread}
            return self._empty("spreadsheet_unreadable")

        # Fast path: email archives (.eml / .mbox) — stdlib parsing, no API cost
        if mime_type in _EMAIL_MIMES:
            content = await asyncio.to_thread(read_email, file_bytes, _html_text)
            if content.text:
                # Unopened: the pipeline files each one as its own document (`email_archive.file_attachments`).
                return {**self._native(content.text, "email"), "attachments": content.attachments}
            return self._empty("email_unreadable")

        # Fast path: native text from digital PDFs — no API cost
        if mime_type == "application/pdf":
            native = self._extract_native_pdf(file_bytes)
            scanned, unread_parts = native.pop("scanned_pages", []), native.get("not_read", [])
            beside = native.pop("scanned_notes", {})
            if native["blocks"] and not scanned:
                return native
            blocks = [b for b in native["blocks"] if b["page"] not in scanned]
        else:
            scanned, blocks, unread_parts, beside = [], [], [], {}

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
            page_text = "\n".join([page_text, *beside.get(page, ())]).strip()  # what somebody wrote on top of the scan
            if page_text:
                page_spans += [(note, 0.95) for note in beside.get(page, ())]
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
            "not_read": unread_parts,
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
            pictures, struck, pinned, on_scans = [], [], 0, {}
            for page_num, page in enumerate(doc):
                lines = page.get_text("dict", flags=_STYLES)["blocks"]
                text = _pdf_words(page, lines)
                if self._is_scanned_page(page, text):
                    scanned.append(page_num + 1)
                elif self._has_picture(page):
                    pictures.append(page_num + 1)
                notes, crossed = _pdf_notes(page, text, lines)
                if scanned[-1:] == [page_num + 1] and notes:
                    on_scans[page_num + 1] = notes
                pinned += sum(1 for mark in page.annots() or [] if mark.type[1] == "FileAttachment")
                struck += [f"“{' '.join(words.split())[:60]}” on page {page_num + 1}" for words in crossed]
                text = "\n".join([text, *notes]).strip()
                if text:
                    blocks.append({
                        "text": text,
                        "confidence": 0.95,
                        "page": page_num + 1,
                        "extraction_method": "native_pdf",
                    })
            inside = doc.embfile_count() + pinned
            form = doc.xref_get_key(doc.pdf_catalog(), "AcroForm/XFA")[0] not in ("null", "") if doc.is_pdf else False
            doc.close()
            not_read = [f"The pictures on {'page' if len(pictures) == 1 else 'pages'} {', '.join(map(str, pictures[:10]))}{' and more' if len(pictures) > 10 else ''} were not read."] if pictures else []
            if struck:
                not_read.append(f"Some text is crossed out and was read as if it still stands: {', '.join(struck[:5])}{' and more' if len(struck) > 5 else ''}.")
            if form:
                not_read.append("This is an Adobe form (XFA) whose fields cannot be read here. Print it to PDF and upload that.")
            if inside:
                not_read.append(f"{inside} {'file' if inside == 1 else 'files'} attached inside this PDF {'was' if inside == 1 else 'were'} not read. Upload {'it' if inside == 1 else 'them'} separately.")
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
                "scanned_notes": on_scans,
                "not_read": not_read,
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
        whole = abs(page.rect.width * page.rect.height)
        if len(text) > _SCAN_MAX_TEXT and (len(text) > 2000 or sum(abs((b[2] - b[0]) * (b[3] - b[1])) for b in page.get_text("blocks") if b[6] == 0) > 0.1 * whole):
            return False  # a long stamp stays in its corner, the words of a page are all over it
        covered = sum(abs((i["bbox"][2] - i["bbox"][0]) * (i["bbox"][3] - i["bbox"][1])) for i in page.get_image_info())
        return covered >= _SCAN_COVERAGE * whole

    @staticmethod
    def _has_picture(page: Any) -> bool:
        """Whether a page of text also has a picture big enough to say something. A logo is smaller, and a picture as big
        as the page is a searchable scan, whose words are the page's text."""
        whole = abs(page.rect.width * page.rect.height) or 1
        shares = [abs((i["bbox"][2] - i["bbox"][0]) * (i["bbox"][3] - i["bbox"][1])) / whole for i in page.get_image_info()]
        return sum(share for share in shares if share < 0.9) >= _PICTURE_COVERAGE  # a scanner saves one picture as many strips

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
            wb = openpyxl.load_workbook(io.BytesIO(_with_raised_runs(file_bytes)), read_only=True, data_only=True)
            for sheet in wb.worksheets:
                sheet.reset_dimensions()  # some programs write "A1" over five hundred rows, and only that cell was read
        except Exception as exc:
            log.warning("ocr.spreadsheet_open_failed", error=str(exc))
            return ""

        lines: list[str] = []
        scanned = chars = 0
        struck = any(getattr(f, "strike", None) for f in getattr(wb, "_fonts", ()))
        try:
            for sheet in wb.worksheets:
                rows = []
                for row in sheet.iter_rows():
                    scanned += 1
                    if scanned > MAX_SPREADSHEET_ROWS:
                        log.warning("ocr.spreadsheet_too_large", reason="rows", limit=MAX_SPREADSHEET_ROWS)
                        return ""
                    if any(c.value is not None for c in row[MAX_SPREADSHEET_COLUMNS:]):
                        log.warning("ocr.spreadsheet_too_large", reason="columns", limit=MAX_SPREADSHEET_COLUMNS)
                        return ""
                    words = [_cell_words(c) + (" (crossed out)" if struck and c.value is not None and getattr(c.font, "strike", None) else "") for c in row[:MAX_SPREADSHEET_COLUMNS]]
                    chars += sum(map(len, words))
                    if chars > MAX_SPREADSHEET_CHARS:
                        log.warning("ocr.spreadsheet_too_large", reason="text", limit=MAX_SPREADSHEET_CHARS)
                        return ""
                    rows.append("\t".join(words))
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
        return [as_seen(file_bytes, mime_type)]

    @staticmethod
    def _tiff_images(file_bytes: bytes) -> list[tuple]:
        """Every page of a TIFF as PNG, or none of them when the file is over a ceiling or damaged."""
        from PIL import Image, ImageSequence

        pages: list[tuple] = []
        total = 0
        try:
            with Image.open(io.BytesIO(file_bytes)) as img:
                for frame in ImageSequence.Iterator(img):
                    if len(pages) >= MAX_PDF_PAGES or frame.width * frame.height > MAX_DECODED_PIXELS:
                        log.warning("ocr.tiff_over_limit", page=len(pages) + 1, width=frame.width, height=frame.height)
                        return []
                    out = io.BytesIO()
                    page = plain(frame)
                    page.thumbnail((int(page.width / (too_big := max(page.width * page.height / MAX_RASTER_PIXELS, 1) ** 0.5)), int(page.height / too_big)))
                    page.save(out, format="PNG")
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
            "error": _SAID[reason],
            "extraction_path": "unknown",
            "handwriting_suspect": False,
        }
