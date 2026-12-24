"""File names and types: what the vault accepts, and what a file really is."""

import io
import re
import zipfile
from pathlib import PurePosixPath

# Only formats the extraction pipeline can read. Anything else (notably text/html and image/svg+xml)
# is stored as an opaque download, because the stored type is served back through signed URLs.
ALLOWED_MIME_TYPES = frozenset({
    "text/plain", "text/markdown", "text/csv", "application/pdf",
    "image/png", "image/jpeg", "image/tiff", "image/webp",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.ms-excel",
    "application/vnd.oasis.opendocument.spreadsheet",
    "message/rfc822", "application/mbox", "text/rfc822-headers",
})

_MAGIC = (
    (b"\x89PNG\r\n\x1a\n", "image/png"), (b"\xff\xd8\xff", "image/jpeg"),
    (b"II*\x00", "image/tiff"), (b"MM\x00*", "image/tiff"),
)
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

    The name and declared type never make a file acceptable. They only tell plain text, Markdown and CSV
    apart, and keep out text that is a page or a script.
    """
    if data.lstrip()[:5] == b"%PDF-":
        return "application/pdf"
    for magic, mime in _MAGIC:
        if data.startswith(magic):
            return mime
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:4] == b"PK\x03\x04":
        return _zip_type(data)
    text_type = _TEXT_SUFFIX.get(PurePosixPath(name).suffix.lower()) or (declared if declared in _TEXT_SUFFIX.values() else None)
    if text_type is None or not data.strip() or (b"\x00" in data and data[:2] not in (b"\xff\xfe", b"\xfe\xff")):
        return None
    return text_type
