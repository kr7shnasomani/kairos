"""A reviewer's question about a field input, and the submitter's answer. Both are kept on the item
(`session_context.info_requests`), so the reviewer reads the answer where the question was asked.
"""

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime

from fastapi import HTTPException, status

from api.services import tenant
from api.services.review_items import changed, still

_MAX_QUESTIONS = 20


async def _save(db, item: dict, change: Callable[[dict], list[dict]]) -> None:
    """Store what `change` makes of the item's questions. When somebody else wrote to the item since it was
    read, `change` runs again on the new version, so a question and an answer sent together are both kept."""
    for _ in range(3):
        context = item.get("session_context") or {}
        requests = change(item)
        new = changed(context, info_requests=requests, info_waiting=any(not r.get("answer") for r in requests))
        saved = await asyncio.to_thread(
            lambda c=context, n=new: still(
                db.table("quarantine_items").update({"session_context": n})
                .eq("item_id", item["item_id"]).eq("review_status", "pending"), c,
            ).execute()
        )
        if saved.data:
            return
        found = await asyncio.to_thread(
            lambda: db.table("quarantine_items").select("item_id, review_status, session_context").eq("item_id", item["item_id"]).execute()
        )
        if not found.data or found.data[0].get("review_status") != "pending":
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This item has been reviewed in the meantime.")
        item = found.data[0]
    raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Others are changing this item. Try again.")


async def ask_submitter(db, item: dict, asked_by: str, question: str) -> None:
    asked = {"question": question, "asked_by": asked_by, "asked_at": datetime.now(UTC).isoformat()}

    def add(current: dict) -> list[dict]:
        requests = (current.get("session_context") or {}).get("info_requests") or []
        if len(requests) >= _MAX_QUESTIONS:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This item already has too many questions. Decide it instead.")
        return [*requests, asked]

    await _save(db, item, add)


def unanswered(item: dict) -> list[dict]:
    return [r for r in (item.get("session_context") or {}).get("info_requests") or [] if not r.get("answer")]


def may_answer(item: dict, user: dict) -> bool:
    """The person who sent the item. The demo is one shared login over a plant whose people cannot sign in,
    so a visitor may answer on any showcase item (`tenant.guard_row` keeps it to those)."""
    return tenant.is_demo_user(user) or item.get("submitted_by") == user.get("user_id")


async def waiting_for(db, user: dict) -> list[dict]:
    """The caller's own items that a reviewer has asked about, newest first."""
    query = (
        db.table("quarantine_items").select("item_id, asset_id, content, input_type, submitted_at, session_context")
        .eq("review_status", "pending").eq("session_context->>info_waiting", "true")
    )
    if tenant.is_demo_user(user):
        query = query.like("asset_id", f"{tenant.DEMO_PREFIX}*")
    else:
        query = query.eq("submitted_by", user.get("user_id", ""))
    found = await asyncio.to_thread(lambda: query.order("submitted_at", desc=True).limit(20).execute())
    return [
        {
            **tenant.present_asset({k: row.get(k) for k in ("item_id", "asset_id", "input_type", "submitted_at")}),
            "content": (row.get("content") or "")[:300],
            "questions": [r["question"] for r in unanswered(row)],
        }
        for row in found.data or []
    ]


async def save_answer(db, item: dict, answered_by: str, text: str) -> None:
    """One answer settles every question that was waiting when the person read the item. A question asked since
    then still waits."""
    seen = {r["asked_at"] for r in unanswered(item)}
    if not seen:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Nothing is waiting for an answer on this item.")
    given = {"answer": text, "answered_by": answered_by, "answered_at": datetime.now(UTC).isoformat()}

    def fill(current: dict) -> list[dict]:
        requests = (current.get("session_context") or {}).get("info_requests") or []
        return [{**r, **given} if r["asked_at"] in seen and not r.get("answer") else r for r in requests]

    await _save(db, item, fill)
