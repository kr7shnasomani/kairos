"""
Approved field knowledge as a source: a voice note, an interview or a field observation that a person promoted.

Its words are indexed under `PROMOTED-<item_id>` next to the document chunks, so search and the Copilot find
them. There is no `documents` row behind that id. `note_rows` stands in for one, and is built only from an item
that reads `promoted`, so an index entry for anything else is never believed.
"""

import asyncio
import json
import uuid
from typing import Any

import structlog

from api.services import tenant
from api.services.review_items import changed

log = structlog.get_logger(__name__)

PREFIX = "PROMOTED-"

# The field inputs whose own words are the knowledge. A `deviation_flag` is left out: the pipeline's rows
# quote a document that is indexed already, and one a person raised is decided on its own route.
KINDS = {
    "voice_note": "Voice note",
    "elicitation_response": "Interview answers",
    "offboarding_response": "Handover answers",
    "field_observation": "Field observation",
}

# How a note without a transcript begins. Read only for one filed before `transcribed` was kept: anybody can say it.
NOT_TRANSCRIBED = "Voice note not transcribed"

# Embedding, Qdrant and Elasticsearch together. The promotion is already saved when this starts.
INDEX_TIMEOUT_S = 12


def source_id(item_id: str) -> str:
    return f"{PREFIX}{item_id}"


def is_note(document_id: str | None) -> bool:
    return bool(document_id) and document_id.startswith(PREFIX)


def _answered(asked: Any, answer: Any) -> str:
    answer = str(answer or "").strip()
    return f"{asked}\n{answer}" if asked and answer else answer


def _own_words(item: dict, ctx: dict) -> str:
    content = (item.get("content") or "").strip()
    if not ctx.get("transcribed", not content.startswith(NOT_TRANSCRIBED)):
        # The draft the phone wrote is the only wording there is; the reviewer read it before approving.
        return (ctx.get("device_transcript") or "").strip()
    if not content.startswith("["):
        return content
    try:
        answers = json.loads(content)
    except json.JSONDecodeError:
        return content
    questions = ctx.get("questions") or []
    lines = []
    for a in answers:
        if isinstance(a, dict):
            i = a.get("question_index")
            asked = a.get("question") or (questions[i] if isinstance(i, int) and 0 <= i < len(questions) else None)
            lines.append(_answered(asked, a.get("answer")))
    return "\n\n".join(line for line in lines if line)


def note_text(item: dict) -> str:
    """The words to index, or "" when the item has none of its own. The submitter's answers to the reviewer's
    questions are part of what was approved."""
    ctx = item.get("session_context") or {}
    if item.get("input_type") not in KINDS or ctx.get("document_id"):
        return ""
    replies = [_answered(r.get("question"), r["answer"]) for r in ctx.get("info_requests") or [] if r.get("answer")]
    return "\n\n".join(part for part in (_own_words(item, ctx), *replies) if part)


def note_date(item: dict) -> str | None:
    """When it was said: a note recorded without a signal reaches the server later."""
    return (item.get("session_context") or {}).get("recorded_at") or item.get("submitted_at")


def note_title(item: dict) -> str:
    asset_id = tenant.present_asset({"asset_id": item.get("asset_id")})["asset_id"]
    name = KINDS.get(item.get("input_type"), "Field input") + (f" on {asset_id}" if asset_id else "")
    return f"{name}, {str(when)[:10]}" if (when := note_date(item)) else name


def awaits_indexing(item: dict) -> bool:
    """Promoted, but its words did not reach the search stores."""
    promotion = (item.get("session_context") or {}).get("promotion") or {}
    return item.get("review_status") == "promoted" and promotion.get("searchable") is False


def stopped_halfway(item: dict) -> bool:
    """Promoted, but the promotion ended before its last step: the fact, the audit row or the conflict may be missing."""
    promotion = (item.get("session_context") or {}).get("promotion") or {}
    return item.get("review_status") == "promoted" and promotion.get("recorded") is False


def as_row(item: dict, site_id: str | None) -> dict[str, Any]:
    """The item in the shape of a `documents` row."""
    promotion = (item.get("session_context") or {}).get("promotion") or {}
    return {
        "document_id": source_id(item["item_id"]),
        "file_name": note_title(item),
        "document_type": "field_observation",
        "authority_level": promotion.get("authority_level"),
        "status": "active",
        "occurred_at": note_date(item),
        "vault_url": None,
        "access_tags": {"site_id": site_id},
    }


def _item_ids(document_ids: list[str]) -> list[str]:
    item_ids = []
    for d in dict.fromkeys(document_ids):
        if not is_note(d):
            continue
        try:
            item_ids.append(str(uuid.UUID(d.removeprefix(PREFIX))))
        except ValueError:  # not an id this system made; the column is a uuid and would refuse it
            continue
    return item_ids


async def promoted_items(db, document_ids: list[str]) -> list[tuple[dict, str | None]]:
    """The promoted items behind `PROMOTED-` ids, each with its asset's site."""
    item_ids = _item_ids(document_ids)
    if not item_ids:
        return []

    def read() -> list[tuple[dict, str | None]]:
        items = (
            db.table("quarantine_items").select("*").in_("item_id", item_ids).eq("review_status", "promoted").execute()
        ).data or []
        assets = sorted({i["asset_id"] for i in items if i.get("asset_id")})
        sites = (db.table("assets").select("asset_id, site_id").in_("asset_id", assets).execute().data or []) if assets else []
        by_asset = {a["asset_id"]: a.get("site_id") for a in sites}
        return [(i, by_asset.get(i.get("asset_id"))) for i in items]

    return await asyncio.to_thread(read)


async def note_rows(db, document_ids: list[str]) -> list[dict[str, Any]]:
    """`corpus.document_rows` for approved field notes. A failed lookup returns nothing, and a hit with no
    row here is dropped or stays unverified."""
    try:
        return [as_row(item, site) for item, site in await promoted_items(db, document_ids)]
    except Exception as exc:  # noqa: BLE001 - as `document_rows`: one source missing must not fail the read
        log.warning("field_notes.lookup_failed", error=str(exc))
        return []


def without_item(document_ids: list[str | None], rows: list[dict]) -> set[str]:
    """The notes among these ids that `note_rows` gave no row for: a reviewer took the approval back, so what the
    search stores still hold of them is not evidence."""
    approved = {r["document_id"] for r in rows}
    return {d for d in document_ids if is_note(d) and d not in approved}


async def approved_hits(db, hits: list[dict]) -> list[dict]:
    """Qdrant hits without the notes whose approval was taken back."""
    ids = [(h.get("payload") or {}).get("document_id") for h in hits]
    if not any(is_note(d) for d in ids):
        return hits
    withdrawn = without_item(ids, await note_rows(db, ids))
    return [h for h, d in zip(hits, ids, strict=True) if d not in withdrawn]


async def withdraw(db, document_id: str, *, why: str, take_over: bool = False) -> None:
    """Take back the approval of the note behind this id, if it is one: search, briefs and the Copilot then drop it.
    `why` is the review item or conflict that decided it, so only that one can put it back (`reinstate`).
    `take_over` also claims one taken back for another reason, so that reason can no longer bring it back."""
    def write() -> None:
        for item_id in _item_ids([document_id]):
            found = db.table("quarantine_items").select("review_status, session_context").eq("item_id", item_id).execute().data
            for item in found or []:
                context, was = item.get("session_context") or {}, item["review_status"]
                if was == "promoted" or (take_over and was == "disputed" and context.get("withdrawn_for")):
                    db.table("quarantine_items").update({
                        "review_status": "disputed", "session_context": changed(context, withdrawn_for=why),
                    }).eq("item_id", item_id).eq("review_status", was).execute()

    await asyncio.to_thread(write)


async def reinstate(db, document_ids: list[str], *, why: str) -> None:
    """Approve again the notes that `why` had taken back."""
    if item_ids := _item_ids(document_ids):
        await asyncio.to_thread(
            lambda: db.table("quarantine_items").update({"review_status": "promoted"})
            .in_("item_id", item_ids).eq("review_status", "disputed").eq("session_context->>withdrawn_for", why).execute()
        )


async def make_searchable(db, item: dict, *, vector_store, engine, embed, settings) -> bool:
    """Index one promoted item's words and record that it worked. False when a store did not answer: the
    promotion stands, and promoting again runs only this step. The ids are fixed, so a repeat overwrites."""
    ctx = item["session_context"]
    level = ctx["promotion"]["authority_level"]
    document_id, text, title = source_id(item["item_id"]), note_text(item), note_title(item)
    showcase = tenant.is_demo_id(item["asset_id"])
    try:
        async with asyncio.timeout(INDEX_TIMEOUT_S):
            await vector_store.index_document(
                tenant.store_for(settings.QDRANT_COLLECTION_DOCUMENTS, demo=showcase), document_id, text, embed,
                asset_id=item["asset_id"], authority_level=level, title=title, document_type="field_observation",
            )
            await engine.index_document(
                document_id, text, showcase=showcase, asset_id=item["asset_id"], title=title,
                document_type="field_observation", authority_level=level,
            )
        done = {**ctx, "promotion": {**ctx["promotion"], "searchable": True}}
        await asyncio.to_thread(
            lambda: db.table("quarantine_items").update({"session_context": done})
            .eq("item_id", item["item_id"]).eq("review_status", "promoted").execute()
        )
    except Exception as exc:  # noqa: BLE001 - the promotion holds; the reviewer is told and can try again
        log.error("field_notes.index_failed", item_id=item["item_id"], error=repr(exc))
        return False
    log.info("field_notes.indexed", item_id=item["item_id"], asset_id=item["asset_id"])
    return True
