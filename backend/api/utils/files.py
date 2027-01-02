"""File names and types: what the vault accepts, and what a file really is."""

import io
import re
import zipfile
from pathlib import PurePosixPath

# The type stored here is served back through signed links, so a page or a script never gets one of its own.
_MAGIC = (
    (b"\x89PNG\r\n\x1a\n", "image/png"), (b"\xff\xd8\xff", "image/jpeg"),
    (b"II*\x00", "image/tiff"), (b"MM\x00*", "image/tiff"),
)
# Text only on the outside: the figures in it are cut up by codes ("1{\\b 6.2} bar") or packed.
_CODED = (b"{\\rtf", b"%!PS")
_OFFICE = b"\xd0\xcf\x11\xe0"  # Word, Excel and Outlook before 2007, and any Office file with a password
_EMAIL_SUFFIX = {".eml": "message/rfc822", ".mbox": "application/mbox"}
_EMAIL_TYPES = frozenset({"message/rfc822", "application/mbox", "text/rfc822-headers"})
_PROGRAMS = frozenset({".html", ".htm", ".svg", ".js", ".ts", ".py", ".sh", ".bat", ".cmd", ".ps1", ".vbs", ".exe", ".dll", ".jar", ".php"})
_TEXT_SUFFIX = {".txt": "text/plain", ".log": "text/plain", ".md": "text/markdown", ".csv": "text/csv"}


def safe_filename(name: str | None) -> str:
    """A storage-safe filename: directory parts dropped, only [A-Za-z0-9._-] kept, never dot-led."""
    base = PurePosixPath((name or "").replace("\\", "/")).name
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "_", base).lstrip(".")
    return cleaned[:120] or "upload"


def _zip_type(data: bytes) -> str | None:
    """A spreadsheet's type, or None for any other archive. Reads the list of files, never unpacks them."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = set(archive.namelist())
    except (zipfile.BadZipFile, ValueError, NotImplementedError):
        return None
    if any(n.endswith("vbaProject.bin") for n in names):  # a workbook that carries a program
        return None
    if "xl/workbook.xml" in names:
        return "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    # An OpenDocument file opens with its own type, stored uncompressed.
    if b"mimetypeapplication/vnd.oasis.opendocument.spreadsheet" in data[:200]:
        return "application/vnd.oasis.opendocument.spreadsheet"
    return None


def real_type(data: bytes, name: str, declared: str) -> str | None:
    """What a file is, from its bytes, or None when it is not a type the vault reads.

    The name and declared type never make a file acceptable. They only tell kinds of text apart, and keep out text that
    is a page or a script. Text under a name nobody thought of (".dat", ".json", none at all) is still text.
    """
    if b"%PDF-" in data[:1024]:  # printers and old programs write a few lines before it
        return "application/pdf"
    for magic, mime in _MAGIC:
        if data.startswith(magic):
            return mime
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:4] == b"PK\x03\x04":
        return _zip_type(data)
    suffix = PurePosixPath(name).suffix.lower()
    if not data.strip() or data.startswith(_OFFICE) or data.lstrip().startswith(_CODED) or suffix in (".mht", ".mhtml"):
        return None
    if suffix in _EMAIL_SUFFIX or declared in _EMAIL_TYPES:
        return _EMAIL_SUFFIX.get(suffix, declared)
    if b"\x00" in data and data[:2] not in (b"\xff\xfe", b"\xfe\xff"):
        return None
    if suffix in _TEXT_SUFFIX or declared in _TEXT_SUFFIX.values():
        return _TEXT_SUFFIX.get(suffix, declared)
    if suffix in _PROGRAMS or data.lstrip()[:1] == b"<" or sum(b < 32 and b not in b"\t\n\r\f\x1b" for b in data[:4096]) > 0:
        return None
    return "text/plain"


def why_not_read(data: bytes, name: str) -> str:
    """One sentence for a person whose file is not read: what it is, and what to do instead."""
    suffix = PurePosixPath(name).suffix.lower()
    if not data.strip():
        return "This file is empty. Check it on your computer and upload it again."
    if data.startswith(_OFFICE):
        if "EncryptedPackage".encode("utf-16-le") in data:
            return "This file is locked with a password. Save a copy without the password and upload that."
        if suffix in (".xls", ".xlt"):
            return "This is an old Excel file (.xls), which cannot be read. Open it in Excel, save it as .xlsx and upload that."
        if suffix == ".msg":
            return "Outlook .msg files cannot be read. Save the email as .eml or PDF and upload that."
        return "This is an old Office file, which cannot be read. Open it, save it as PDF and upload that."
    if data[:4] == b"PK\x03\x04":
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                names = archive.namelist()
        except (zipfile.BadZipFile, ValueError, NotImplementedError):
            return "This file is damaged and cannot be opened. Upload a fresh copy."
        if any(n.endswith("vbaProject.bin") for n in names):
            return "This workbook carries a macro, so it is not accepted. Save it as a plain .xlsx and upload that."
        if any(n.startswith("word/") for n in names) or suffix in (".odt", ".pptx", ".ppt"):
            return "Word and slide files cannot be read. Save it as PDF and upload that."
        return "Files inside an archive are not read. Unpack it and upload them one by one."
    if data[4:8] == b"ftyp" and data[8:12] in (b"heic", b"heix", b"mif1", b"hevc", b"avif"):
        return "This photo format cannot be read. Save the photo as JPEG or PNG and upload that."
    if data.lstrip().startswith(_CODED):
        return "This is a formatted document (RTF or PostScript), which cannot be read. Open it, save it as PDF and upload that."
    if suffix in (".html", ".htm", ".svg", ".mht", ".mhtml") or data.lstrip()[:1] == b"<":
        return "Web pages cannot be read. Print the page to PDF and upload that."
    return "This kind of file cannot be read. Use PDF, a photo or scan (PNG, JPEG, TIFF, WebP), a spreadsheet (.xlsx, .ods), CSV, text or email (.eml, .mbox)."


def is_locked(data: bytes) -> bool:
    """Whether a PDF asks for a password before it can be read."""
    if b"/Encrypt" not in data:
        return False
    import fitz

    try:
        with fitz.open(stream=data, filetype="pdf") as doc:
            return bool(doc.needs_pass)
    except Exception:  # noqa: BLE001 - damaged, which the reading step reports
        return False
