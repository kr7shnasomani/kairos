"""A brief reported as incorrect becomes one item in the review queue, and a person settles it.

The report never changes how far anything is trusted. Settling does, and only by a reviewer's choice: the
facts of the cited documents they name are marked `disputed` on the brief's assets
(`GraphService.dispute_document_facts`), so they stop counting as verified evidence.

The item is a `quarantine_items` row (`field_observation`, `session_context.kind` = `brief_recheck`): the
table has no type of its own for it, and one queue is enough.
"""

import asyncio
import uuid
from datetime import UTC, datetime

import structlog
from fastapi import HTTPException, status
from postgrest.exceptions import APIError

from api.services import field_notes
from api.services.review_items import changed, still
from api.utils.undo import undo

log = structlog.get_logger(__name__)

KIND = "brief_recheck"
_MAX_REPORTS = 50  # one row's JSON must not grow without end; the ratings themselves are all kept


def is_recheck(item: dict) -> bool:
    return (item.get("session_context") or {}).get("kind") == KIND


def _content(headline: str, reports: list[dict]) -> str:
    """What the queue lists: the brief's name, then each reporter's note."""
    notes = [r["note"] for r in reports if r.get("note")]
    return "\n".join([f"Brief reported as incorrect: {headline}", *notes])


async def queue_recheck(db, brief: dict, user_id: str, note: str | None) -> str:
    """The id of the review item for this brief. A report on a brief that already waits for its check joins
    that item, and the same report sent twice is kept once."""
    brief_id = brief["brief_id"]
    report = {"by": user_id, "note": (note or "").strip() or None, "at": datetime.now(UTC).isoformat()}

    for _ in range(3):
        found = await asyncio.to_thread(
            lambda: db.table("quarantine_items").select("item_id, review_status, session_context")
            .eq("session_context->>kind", KIND).eq("session_context->>brief_id", brief_id).execute()
        )
        rows = found.data or []
        waiting = next((r for r in rows if r["review_status"] == "pending"), None)
        if waiting is None:
            # The id comes from the brief, so two first reports at once cannot open two items.
            item_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{KIND}:{brief_id}:{len(rows)}"))
            context = {
                "kind": KIND, "brief_id": brief_id, "headline": brief.get("headline") or brief_id,
                "asset_ids": await _brief_assets(db, brief), "site_id": await _brief_site(db, brief), "sources": _cited(brief), "reports": [report],
            }
            try:
                await asyncio.to_thread(lambda i=item_id, c=context: db.table("quarantine_items").insert({
                    "item_id": i,
                    "asset_id": brief.get("asset_id"),  # a showcase brief carries a showcase asset, so its item does too
                    "content": _content(c["headline"], c["reports"]),
                    "input_type": "field_observation",
                    "submitted_by": user_id,
                    "work_order_id": brief.get("work_order_id"),
                    "session_context": c,
                }).execute())
            except APIError as exc:
                if exc.code != "23505":
                    raise
                continue  # someone else's report opened it a moment ago: join that one
            return item_id
        context = waiting["session_context"]
        reports = context.get("reports") or []
        if len(reports) >= _MAX_REPORTS or any((r["by"], r["note"]) == (report["by"], report["note"]) for r in reports):
            return waiting["item_id"]
        new = changed(context, reports=[*reports, report])
        joined = await asyncio.to_thread(
            lambda w=waiting, c=context, n=new: still(
                db.table("quarantine_items").update({"session_context": n, "content": _content(n["headline"], n["reports"])})
                .eq("item_id", w["item_id"]).eq("review_status", "pending"), c,
            ).execute()
        )
        if joined.data:
            return waiting["item_id"]
        # Settled in between, or somebody else wrote to it: the next round reads it again.
    raise RuntimeError(f"brief {brief_id}: the recheck could not be queued")


def _cited(brief: dict) -> list[dict]:
    seen: dict[str, dict] = {}
    for s in brief.get("sources") or []:
        if isinstance(s, dict) and s.get("document_id"):
            seen.setdefault(s["document_id"], {"document_id": s["document_id"], "title": s.get("title") or s["document_id"]})
    return list(seen.values())


async def _brief_assets(db, brief: dict) -> list[str]:
    """The assets the brief spoke about. A permit brief stores only the first asset of its boundary, so the
    rest are read from the permit itself."""
    assets = [brief["asset_id"]] if brief.get("asset_id") else []
    if brief.get("ptw_id") and brief.get("trigger_event_id"):
        event = await asyncio.to_thread(
            lambda: db.table("operational_events").select("payload").eq("event_id", brief["trigger_event_id"]).limit(1).execute()
        )
        boundary = ((event.data[0].get("payload") or {}) if event.data else {}).get("asset_ids") or []
        assets += [a for a in boundary if a not in assets]
    return assets


async def _brief_site(db, brief: dict) -> str | None:
    """For a brief about no equipment, such as a shift handover: whose reviewers the item is for."""
    event = await asyncio.to_thread(
        lambda: db.table("operational_events").select("site_id").eq("event_id", brief["trigger_event_id"]).limit(1).execute()
    ) if brief.get("trigger_event_id") else None
    if event and event.data:
        return event.data[0]["site_id"]
    return (brief.get("recipient_user_id") or "").removeprefix("site-") if (brief.get("recipient_user_id") or "").startswith("site-") else None


async def settle_recheck(db, graph, item: dict, wrong: list[str], user_id: str, note: str | None) -> dict:
    """Record a reviewer's answer. `wrong` names the cited documents whose facts do not hold on the brief's
    assets; empty means the brief was right, and nothing changes."""
    context = item.get("session_context") or {}
    cited = {s["document_id"] for s in context.get("sources") or []}
    if unknown := sorted(set(wrong) - cited):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=f"The brief does not cite {', '.join(unknown)}.",
        )
    now = datetime.now(UTC).isoformat()
    outcome = {"wrong_document_ids": wrong, "note": note, "facts_disputed": 0, "limits_kept": 0}
    # The item first, so of two answers given at once only one changes any fact.
    settled = changed(context, outcome=outcome)
    claim = await asyncio.to_thread(
        lambda: still(db.table("quarantine_items").update({
            # Archived either way: "promoted" and "disputed" speak of the field input itself.
            "review_status": "archived", "reviewer_id": user_id, "reviewed_at": now, "session_context": settled,
        }).eq("item_id", item["item_id"]).eq("review_status", "pending"), context).execute()
    )
    if not claim.data:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This item changed or was reviewed by someone else first. Reload it.")
    assets, disputed = context.get("asset_ids") or [], []
    try:
        if "outcome" in context:  # an earlier answer stopped halfway: what it marked and this one does not is put back
            await graph.restore_document_facts(assets, why=item["item_id"], still_wrong=wrong)
            await field_notes.reinstate(db, sorted(cited - set(wrong)), why=item["item_id"])
        # A limit is never taken out of force from here: that is a change, with its own second person.
        limits = [f for a in assets for f in await graph.limits_in_force(a)] if wrong else []
        outcome["limits_kept"] = sum(f["document_id"] in wrong for f in limits)
        leave = {f["edge_id"] for f in limits}
        for document_id in dict.fromkeys(wrong):
            # An approved note is its own source: the item behind it stops being approved, so search drops it.
            await field_notes.withdraw(db, document_id, why=item["item_id"])
            disputed += await graph.dispute_document_facts(document_id, assets, user_id, why=item["item_id"], leave=leave)
        outcome["facts_disputed"] = len(disputed)
        if disputed or outcome["limits_kept"]:
            await asyncio.to_thread(
                lambda: db.table("quarantine_items").update({"session_context": changed(settled, outcome=outcome)})
                .eq("item_id", item["item_id"]).eq("reviewed_at", now).execute()
            )
        await asyncio.to_thread(
            lambda: db.table("audit_log").insert({
                "action": "brief_recheck_settled",
                "entity_type": "quarantine_item",
                "entity_id": item["item_id"],
                "performed_by": user_id,
                # With each fact's earlier status, so a mistaken answer can be traced and put right.
                "details": {**outcome, "brief_id": context.get("brief_id"), "facts": disputed[:200]},
            }).execute()
        )
    except Exception:
        # Back to the queue, so the reviewer can answer again. A repeat reports the facts this one already marked.
        await undo(lambda: asyncio.to_thread(
            lambda: db.table("quarantine_items").update({
                "review_status": "pending", "reviewer_id": None, "reviewed_at": None, "session_context": changed(settled, outcome=None),
            }).eq("item_id", item["item_id"]).eq("reviewed_at", now).execute()
        ), item_id=item["item_id"])
        raise
    log.info("brief.recheck_settled", item_id=item["item_id"], wrong=len(wrong), facts_disputed=len(disputed))
    return {"status": "settled", "item_id": item["item_id"], "facts_disputed": len(disputed), "limits_kept": outcome["limits_kept"]}
