"""
Email archives (.eml, .mbox): the text of every message, and the files attached to them.

Each attachment becomes its own vault document and goes through the normal pipeline, so a fact read from it
cites the attachment and opens it, a scan gets the same reading checks as an uploaded one, and the same file
sent in ten emails is kept once. An email attached to an email is read as part of the message that carries it,
and its files are filed with the rest.
"""

import asyncio
import codecs
import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email import message_from_bytes
from email.header import decode_header, make_header
from email.message import Message
from email.policy import Compat32
from pathlib import PurePosixPath
from typing import Any

import structlog

from api.config import settings
from api.s3_storage import StorageApiError
from api.services import tenant
from api.utils.files import real_type, safe_filename

log = structlog.get_logger(__name__)

# The total size needs no limit of its own: attachments are never unpacked, so they are smaller than the
# email that carries them, and that has already passed the upload limit.
MAX_ATTACHMENTS = 20
MAX_ATTACHMENTS_SHOWCASE = 10  # the demo account's upload cap counts the email once
MAX_NESTED = 3
MAX_SKIPPED_LISTED = 50
_LOGO_BYTES = 100_000  # a picture inside a message below this is a signature or a logo, not a photo of the plant
# Decoding a header takes time that grows with the square of its length, so a longer one is kept as written.
_MAX_ENCODED_HEADER = 20_000

# The same for the headers that describe a part: the parser itself reads them, a name in them is at most 255 characters.
_MAX_PART_HEADER = 4_000

# Headers worth keeping: they carry the people and dates entity extraction looks for.
_HEADERS = ("Date", "From", "To", "Cc", "Subject")


@dataclass
class Attachment:
    name: str
    declared: str
    data: bytes = b""
    skipped: str | None = None   # why it is not read


@dataclass
class EmailContent:
    text: str
    attachments: list[Attachment] = field(default_factory=list)


class _SafeHeaders(Compat32):
    """Headers made safe as they are read, before the parser looks inside them."""

    def header_source_parse(self, sourcelines):
        name, value = super().header_source_parse(sourcelines)
        if not value.isascii():
            # Some programs write names straight in UTF-8. The parser marks those bytes unknown and shows them as question marks.
            value = value.encode("utf-8", "surrogateescape").decode("utf-8", "replace")
        return name, value[:_MAX_PART_HEADER] if name.lower().startswith("content-") else value


def _parse(raw: bytes) -> Message:
    return message_from_bytes(raw, policy=_SafeHeaders())


# What opens a message in an mbox has a mail header right under it. "From today the limit is 12 bar" is a sentence.
_OPENS_RE = re.compile(rb"^From [^\n]*\r?\n(?=(?:X-[\w-]+|Received|Return-Path|Delivered-To|Envelope-To|Date|From|Sender|Reply-To|To|Cc|Subject|Message-ID|In-Reply-To|References|"
                       rb"MIME-Version|Content-[\w-]+|Status|Authentication-Results|ARC-[\w-]+|DKIM-Signature|Importance|Thread-[\w-]+|Organization):)", re.MULTILINE | re.IGNORECASE)


def _messages(raw: bytes) -> list[bytes]:
    """The messages in an archive."""
    raw = raw.lstrip()
    if not raw.startswith(b"From "):
        return [raw]
    at = [0, *(m.start() for m in _OPENS_RE.finditer(raw) if m.start()), len(raw)]
    return [raw[a:b] for a, b in zip(at, at[1:], strict=False) if raw[a:b].strip()]


def _decoded(raw: str) -> str:
    """A header as a person reads it: `=?utf-8?B?...?=` becomes its words."""
    if "=?" not in raw or len(raw) > _MAX_ENCODED_HEADER:
        return raw
    try:
        return str(make_header(decode_header(raw)))
    except Exception:  # noqa: BLE001 (a name in a charset nobody knows is still a name)
        log.debug("email.header_undecodable")
        return raw


def _filename(part: Message) -> str:
    """The attachment's name, on one line and without folders. Written by the sender."""
    raw = _decoded(part.get_filename() or "")
    name = PurePosixPath(raw.replace("\\", "/")).name
    return re.sub(r"[\s\x00-\x1f\x7f\[\]]+", " ", name).strip()[:255]


_WIDER = {"iso8859-1": "cp1252", "ascii": "utf-8", "gb2312": "gb18030", "gbk": "gb18030", "shift_jis": "cp932", "euc_kr": "cp949"}


def _body(part: Message) -> str:
    payload = part.get_payload(decode=True) or b""
    charset = part.get_content_charset()
    try:
        if not charset:  # not said: UTF-8 when it is, else the Western letters of an old Windows program
            try:
                return payload.decode("utf-8").strip()
            except UnicodeDecodeError:
                charset = "cp1252"
        # By its real name: "PunyCode_" is the same thing. Made for web addresses, on a page of text it takes hours.
        if codecs.lookup(charset).name in ("punycode", "idna"):
            charset = "utf-8"
        # A mail can name the wrong one, or the small one of a family that it uses more of.
        known = codecs.lookup(charset).name
        for name in (*(["utf-8"] if known.startswith(("iso8859", "cp125")) else []), _WIDER.get(known, known), "utf-8", *(["cp1252"] if known in ("ascii", "utf-8", "iso8859-1", "cp1252") else [])):
            try:
                return payload.decode(name).strip()
            except UnicodeDecodeError:
                continue
        return payload.decode(charset, errors="replace").strip()
    except LookupError:  # a charset name Python does not know: the text is still there
        return payload.decode("utf-8", errors="replace").strip()


def read_email(file_bytes: bytes, html_text: Callable[[str], str]) -> EmailContent:
    """The text of every message in an archive, and its attachments, unopened."""
    found: list[Attachment] = []

    def leaves(part: Message):
        """Every part of one message. A nested email is one part here; `walk()` would go into it."""
        if part.is_multipart() and part.get_content_type() != "message/rfc822":
            for child in part.get_payload():
                yield from leaves(child)
        else:
            yield part

    def render(msg: Message, depth: int) -> str:
        lines = [f"{h}: {_decoded(str(msg[h]))}" for h in _HEADERS if msg.get(h)]
        plain: list[str] = []
        html: list[str] = []
        names: list[str] = []
        nested: list[str] = []
        for part in leaves(msg):
            kind, name = part.get_content_type(), _filename(part)
            disposition = str(part.get("Content-Disposition") or "").lower()
            payload = part.get_payload(decode=True) or b""
            if kind in ("message/rfc822", "application/mbox") or name.lower().endswith((".eml", ".mbox")):
                name = name or "attached email"
                names.append(name)
                if depth >= MAX_NESTED:
                    found.append(Attachment(name, kind, skipped=f"it is inside more than {MAX_NESTED} other emails"))
                    continue
                inner = part.get_payload() if part.is_multipart() else [_parse(m) for m in _messages(payload)]
                nested += [f"Attached email: {name}\n{render(m, depth + 1)}" for m in inner]
            elif "attachment" in disposition or kind not in ("text/plain", "text/html"):
                name = name or "unnamed file"
                names.append(name)
                # A logo in a signature, not a document someone sent. Phones place real photos inside the message too.
                logo = kind.startswith("image/") and "attachment" not in disposition and len(payload) < _LOGO_BYTES
                found.append(Attachment(name, kind, payload, "it is a small picture inside the message" if logo else None))
            elif kind == "text/plain":
                plain.append(_body(part))
            elif kind == "text/html":
                html.append(_body(part))

        # An HTML-only message (most mail clients) used to be filed as its headers alone.
        written = [t for t in plain if t]
        have = " ".join(re.findall(r"\S+", " ".join(written).lower()))
        lines_had = {" ".join(line.lower().split()) for t in written for line in t.splitlines()}
        # The formatted copy can say more: a table, or the whole message where the plain one is "please use a newer reader".
        # A short line ("No", "16") is in any longer text by chance, so it counts as said only as a line of its own.
        more, looked = [], 0
        for line in (line for t in map(html_text, html) for line in t.splitlines()):
            words = " ".join(line.lower().split())
            if not re.search(r"\w", words) or words in lines_had:
                continue
            looked += len(have)  # shortcut: past so much searching the rest is added unasked, twice rather than not at all
            if len(words) < 12 or looked > 50_000_000 or words not in have:
                more.append(line)
        for text in [*written, "\n".join(more)]:
            lines += ["", text] if text else []
        if names:
            lines.append(f"\n[Attachments: {', '.join(names)}]")
        return "\n\n".join(["\n".join(lines).strip(), *nested]).strip()

    rendered = []
    for i, chunk in enumerate(_messages(file_bytes)):
        before = len(found)
        try:
            rendered.append(render(_parse(chunk), 0))
        except Exception as exc:  # noqa: BLE001 (one broken message must not lose the archive)
            del found[before:]
            log.warning("email.message_unreadable", index=i, error=str(exc)[:200])
    return EmailContent("\n\n---\n\n".join(r for r in rendered if r).strip(), found)


async def file_attachments(db, document_id: str, found: list[Attachment], *, give_up: bool) -> tuple[list[dict], list[dict]]:
    """File an email's attachments as vault documents beside it.

    Returns the pipeline runs to start, and per attachment what happened: `{name, document_id, skipped}`.
    Safe to repeat: the ids come from the email and the file, and a run is started only for one still queued.
    A bad attachment is skipped with its reason. When the vault itself does not answer this raises, so the
    step is tried again; with `give_up` (the last try) the attachment is skipped instead.
    """
    parent = (await asyncio.to_thread(
        lambda: db.table("documents").select("*").eq("document_id", document_id).limit(1).execute()
    )).data[0]
    # The uploader's asset. Links the pipeline adds come later than it.
    link = (await asyncio.to_thread(
        lambda: db.table("document_asset_links").select("asset_id").eq("document_id", document_id).order("linked_at").limit(1).execute()
    )).data
    asset_id = link[0]["asset_id"] if link else None
    limit = MAX_ATTACHMENTS_SHOWCASE if tenant.is_demo_document(parent) else MAX_ATTACHMENTS

    runs: list[dict] = []
    outcome: list[dict] = []
    seen: dict[str, dict] = {}
    for item in found:
        said: dict[str, Any] = {"name": item.name, "document_id": None, "skipped": item.skipped}
        mime = None
        if not item.skipped:
            mime = real_type(item.data, item.name, item.declared)
            if mime is None:
                said["skipped"] = "it is empty" if not item.data.strip() else "this type of file is not read"
        if mime:
            sha256 = hashlib.sha256(item.data).hexdigest()
            if sha256 in seen:  # the same file in two messages of one archive
                continue
            if len(seen) >= limit:
                said["skipped"] = f"only the first {limit} attachments of an email are read"
            else:
                seen[sha256] = said
                try:
                    run, said["document_id"], said["skipped"] = await _file_one(db, parent, asset_id, item, mime, sha256)
                    if run:
                        runs.append(run)
                except Exception as exc:
                    log.warning("email.attachment_not_stored", document_id=document_id, error=str(exc)[:200])
                    if not give_up:
                        raise
                    said["skipped"] = "it could not be stored; upload it by itself"
        outcome.append(said)
    skipped = [o for o in outcome if o["skipped"]]
    if (more := len(skipped) - MAX_SKIPPED_LISTED) > 0:
        outcome = [o for o in outcome if not o["skipped"]] + skipped[:MAX_SKIPPED_LISTED]
        outcome.append({"name": f"{more} more", "document_id": None, "skipped": "not listed one by one"})
    return runs, outcome


async def _by_hash(db, sha256: str) -> list[dict]:
    return (await asyncio.to_thread(
        lambda: db.table("documents").select("document_id, access_tags").eq("sha256_hash", sha256).execute()
    )).data or []


async def _file_one(db, parent: dict, asset_id: str | None, item: Attachment, mime: str, sha256: str) -> tuple[dict | None, str | None, str | None]:
    """(pipeline run to start, document id, why it was skipped) for one attachment."""
    child_id = "DOC-" + hashlib.sha256(f"{parent['document_id']}:{sha256}".encode()).hexdigest()[:12].upper()
    path = f"{parent['document_type']}/{child_id}/{safe_filename(item.name)}"
    now = datetime.now(UTC).isoformat()
    tags = parent.get("access_tags") or {}

    def same_plant(rows: list[dict]) -> list[dict]:
        return [d for d in rows if tenant.document_group(d) == tenant.document_group(parent)]

    held = same_plant(await _by_hash(db, sha256))
    elsewhere = False
    if not held:
        try:
            await asyncio.to_thread(lambda: db.vault.upload(path, item.data, {"content-type": mime}))
        except StorageApiError as exc:
            if "already exists" not in str(exc):  # stored by an earlier try, which stopped before the row
                raise
        try:
            await asyncio.to_thread(lambda: db.table("documents").insert({
                "document_id": child_id, "sha256_hash": sha256, "file_name": item.name,
                "file_size_bytes": len(item.data), "mime_type": mime, "vault_url": f"s3://{settings.S3_VAULT_HOST.split('.')[0]}/{path}",
                # The email's own standing: what its uploader was allowed to say, its site and its date.
                **{k: parent.get(k) for k in ("document_type", "authority_level", "ingested_by", "occurred_at")},
                "source_system": "email_attachment", "status": "active", "ingested_at": now,
                "access_tags": {**tags, "attached_to": parent["document_id"]},
            }).execute())
        except Exception as exc:
            if "23505" not in str(exc):
                raise
        rows = await _by_hash(db, sha256)
        held, elsewhere = same_plant(rows), bool(rows)

    mine = next((d for d in held if d["document_id"] == child_id), None)
    if mine is None:
        other = next(iter(held), None)
        if other is None and elsewhere:  # one hash, one row across both plants, until migration 020
            return None, None, "a copy of it is already stored outside this plant's documents"
        # Its id only within the same site: another site's id would say that site holds this exact file.
        same_site = other and (other.get("access_tags") or {}).get("site_id") == tags.get("site_id")
        return None, other["document_id"] if same_site else None, "the same file is already in the vault"

    if asset_id:
        linked = await asyncio.to_thread(
            lambda: db.table("document_asset_links").select("asset_id").eq("document_id", child_id).eq("asset_id", asset_id).limit(1).execute()
        )
        if not linked.data:
            await asyncio.to_thread(lambda: db.table("document_asset_links").insert(
                {"document_id": child_id, "asset_id": asset_id, "linked_at": now}).execute())
    job = (await asyncio.to_thread(
        lambda: db.table("extraction_jobs").select("job_id, pipeline_stage").eq("document_id", child_id)
        .order("created_at", desc=True).limit(1).execute()
    )).data
    if not job:
        await asyncio.to_thread(lambda: db.table("audit_log").insert({
            "action": "document_ingested", "entity_type": "document", "entity_id": child_id,
            "performed_by": parent["ingested_by"],
            "details": {"sha256": sha256, "document_type": parent["document_type"], "authority_level": parent["authority_level"],
                        "file_name": item.name, "asset_id": asset_id, "source_system": "email_attachment",
                        "attached_to": parent["document_id"]},
        }).execute())
        job = (await asyncio.to_thread(lambda: db.table("extraction_jobs").insert({
            "document_id": child_id, "pipeline_stage": "queued", "progress_pct": 0, "created_at": now,
        }).execute())).data
    if job[0].get("pipeline_stage", "queued") != "queued":
        return None, child_id, None  # already read, or being read
    return {
        "document_id": child_id, "vault_path": path, "mime_type": mime, "asset_id": asset_id,
        "document_type": parent["document_type"], "authority_level": parent["authority_level"], "job_id": str(job[0]["job_id"]),
    }, child_id, None


def said_in_text(outcome: list[dict]) -> str:
    """What happened to the attachments, for the end of the email's text. No ids: a document id reads as an equipment tag."""
    read = [o["name"] for o in outcome if not o["skipped"]]
    skipped = [f"{o['name']} ({o['skipped']})" for o in outcome if o["skipped"]]
    return (f"\n\n[Attachments read as their own documents: {', '.join(read)}]" if read else "") + (
        f"\n\n[Attachments not read: {'; '.join(skipped)}]" if skipped else "")
