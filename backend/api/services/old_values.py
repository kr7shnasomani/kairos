"""
What still uses a value that a change replaces: the documents a decision about a limit reaches.

Worked out when it is asked for and never stored, so a document that is replaced leaves the list by itself. The
documents are the ones linked to the equipment, and code reads the full text of each (`limits.states`): a stored
limit would miss the test procedure that only calculates with the old pressure.
"""

import asyncio
from collections.abc import Mapping
from typing import Any

import structlog

from api.dsql import every_row
from api.services import tenant
from api.services.corpus import is_test_artifact
from api.services.limits import exact_limit, quantity, same_limit, same_value, states

log = structlog.get_logger(__name__)

_ANSWER_SECONDS = 5  # an answer is already written and waits for this check


async def change_rejected(db, conflict_id: str) -> bool:
    """Whether every change (MoC) raised for this conflict was rejected, and there was at least one."""
    found = await asyncio.to_thread(
        lambda: db.table("moc_items").select("status").eq("conflict_id", conflict_id).execute()
    )
    return bool(found.data) and all(m["status"] == "rejected" for m in found.data)


def sides(conflict: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """(the side that goes, the side that stands). An engineering conflict is about accepting the change, its second
    side. On the administrative track the higher authority stands, and on a tie the first, as the page says."""
    a, b = conflict.get("source_a") or {}, conflict.get("source_b") or {}
    if conflict.get("track") == "administrative" and (conflict.get("authority_b") or 5) >= (conflict.get("authority_a") or 5):
        return b, a
    return a, b


async def _replaced(db, graph, conflict: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any], set[str | None]] | None:
    """(the side that goes, the side that stands, the documents that set the value that stands), or None when no
    value goes: a conflict about something else, a change that was turned down, or a value brought back since."""
    old, new = sides(conflict)
    if not (conflict.get("asset_id") and quantity(str(old.get("value") or "")) and quantity(str(new.get("value") or ""))):
        return None
    if conflict.get("track") == "engineering" and await change_rejected(db, conflict["conflict_id"]):
        return None
    limits = [f for f in await graph.limits_in_force(conflict["asset_id"]) if same_limit(f["relationship_type"], conflict["parameter"])]
    standing = {f["document_id"] for f in limits if same_value(f["value"], str(new["value"]))}
    if conflict.get("status") == "resolved" and not standing and limits:
        if any(same_value(f["value"], str(old["value"])) for f in limits):
            return None
        # Replaced again since: name the value in force now, not one that is itself out of date.
        now = min(limits, key=lambda f: f.get("authority_level") or 5)
        new = {"value": now["value"], "document_id": now["document_id"]}
        standing = {f["document_id"] for f in limits if same_value(f["value"], now["value"])}
    # These may print the old value too ("revised from 18.5 bar to 16.2 bar").
    return old, new, standing | {new.get("document_id")}


def _said(text: str, conflict: dict[str, Any], old: dict[str, Any], document_id: str) -> str | None:
    """Where a document gives the old value. The one the value was read from does, however it words it."""
    return states(text, conflict["parameter"], str(old["value"])) or (old.get("quote") if document_id == old.get("document_id") else None)


async def still_stated(db, graph, engine, conflict: dict[str, Any]) -> dict[str, Any] | None:
    """The current documents that still give the value a conflict replaces, each with the words that say it.

    None when no value is replaced. `documents` is None when they could not be looked up, which is not the same as
    none, and `unread` names the documents whose text the index does not hold.
    """
    old = sides(conflict)[0]
    try:
        replaced = await _replaced(db, graph, conflict)
        if not replaced:
            return None
        old, _, standing = replaced
        linked = {d for d in [old.get("document_id"), *await graph.documents_about(conflict["asset_id"])] if d} - standing
        rows = await asyncio.to_thread(every_row, db.table("documents").select("document_id, file_name, document_type")
                                       .in_("document_id", sorted(linked)).eq("status", "active").order("document_id")) if linked else []
        rows = [r for r in rows if not is_test_artifact(r.get("file_name"))]
        texts = await engine.texts([r["document_id"] for r in rows], tenant.asset_group(conflict["asset_id"]))
        stating = [r | {"quote": quote} for r in rows
                   if (quote := await asyncio.to_thread(_said, texts.get(r["document_id"], ""), conflict, old, r["document_id"]))]
        return {"value": old["value"], "documents": stating, "unread": [r["file_name"] for r in rows if not texts.get(r["document_id"])]}
    except Exception as exc:  # noqa: BLE001 (the conflict itself still opens, and the page says the list is missing)
        log.warning("old_values.lookup_failed", conflict_id=conflict.get("conflict_id"), error=str(exc))
        return {"value": old.get("value"), "documents": None, "unread": []}


async def _elsewhere(db, assets: set[str], user: Mapping, pinned: str | None) -> set[str]:
    """Those of these assets that belong to another plant than the reader's: one paper can be about two plants."""
    if pinned is None or not assets:
        return set()
    rows = await asyncio.to_thread(every_row, db.table("assets").select("asset_id, site_id").in_("asset_id", sorted(assets)).order("asset_id"))
    return {r["asset_id"] for r in rows if r.get("site_id") and not tenant.on_visible_site(user, r["site_id"], pinned)}


async def _refused_in(db, graph, document_id: str, user: Mapping, pinned: str | None) -> list[dict[str, Any]]:
    """The limits of one document that a reviewer refused: a stored one marked wrong, or one that waited for a check.
    `new_value` is the one in force instead, if there is one."""
    marked, checked = await asyncio.gather(graph.refused_limits(document_id), asyncio.to_thread(
        lambda: db.table("quarantine_items").select("asset_id, session_context").eq("session_context->>document_id", document_id)
        .eq("review_status", "disputed").execute()
    ))
    refused = [(f["asset_id"], f["relationship_type"], f["value"], f.get("quote")) for f in marked] + [
        (i["asset_id"], limit["parameter"], limit["value"], limit.get("quote")) for i in checked.data or [] if i.get("asset_id") and (limit := (i.get("session_context") or {}).get("limit"))
    ]
    hidden = await _elsewhere(db, {a for a, *_ in refused}, user, pinned)
    refused = [r for r in refused if r[0] not in hidden]
    in_force = {a: await graph.limits_in_force(a) for a in {a for a, *_ in refused}}
    found: list[dict[str, Any]] = []
    for asset_id, parameter, value, quote in refused:
        now = [f for f in in_force[asset_id] if exact_limit(f["relationship_type"], parameter)]  # not the thrust bearing's for the bearing
        if any(same_value(f["value"], value) for f in now) or any((v["asset_id"], v["parameter"], v["old_value"]) == (asset_id, parameter, value) for v in found):
            continue  # accepted since, or from another paper
        found.append({
            "conflict_id": None, "asset_id": asset_id, "parameter": parameter, "old_value": value, "new_value": now[0]["value"] if now else None,
            "decided": True, "refused": True, "quote": quote,
        })
    return found


async def old_values_in(db, graph, engine, document_id: str, *, user: Mapping, pinned: str | None) -> list[dict[str, Any]] | None:
    """The values one current document still gives that were replaced, each with the conflict that replaces it, or that
    a reviewer refused. None when the index holds no text to check. `pinned` is the `site_scope` of the reader, `user`."""
    row = await asyncio.to_thread(lambda: db.table("documents").select("status").eq("document_id", document_id).execute())
    if not row.data or row.data[0]["status"] != "active":
        return []  # replaced already
    assets = await graph.assets_of(document_id)
    assets = sorted(set(assets) - await _elsewhere(db, set(assets), user, pinned))
    conflicts = await asyncio.to_thread(every_row, db.table("knowledge_conflicts").select("*").in_("asset_id", assets)
                                        .order("conflict_id")) if assets else []
    text, found = None, await _refused_in(db, graph, document_id, user, pinned)
    for conflict in conflicts:
        replaced = await _replaced(db, graph, conflict)
        if not replaced or document_id in replaced[2]:
            continue
        old, new, _ = replaced
        if text is None:
            text = (await engine.texts([document_id], tenant.asset_group(conflict["asset_id"]))).get(document_id)
            if not text:
                return None
        # Off the event loop: a file of figures takes a moment to search, and every other request would wait.
        if quote := await asyncio.to_thread(_said, text, conflict, old, document_id):
            found.append({
                "conflict_id": conflict["conflict_id"], "asset_id": conflict["asset_id"], "parameter": conflict["parameter"],
                "old_value": old["value"], "new_value": new["value"], "decided": conflict.get("status") == "resolved", "quote": quote,
            })
    return found


async def quoted_old_values(db, graph, engine, sources: list[dict[str, Any]], *, user: Mapping, pinned: str | None) -> list[dict[str, Any]] | None:
    """For an answer: the replaced values its sources still give, each with its document. Only decided changes: an
    open one is already named by the conflict notice. None when a source could not be checked, never an empty list."""
    titles = {s["document_id"]: s.get("title") or s["document_id"] for s in sources if s.get("document_id")}
    try:
        async with asyncio.timeout(_ANSWER_SECONDS):
            found = await asyncio.gather(*(old_values_in(db, graph, engine, d, user=user, pinned=pinned) for d in titles))
    except Exception as exc:  # noqa: BLE001 (the answer still goes out, and says it was not checked)
        log.warning("old_values.answer_check_failed", error=str(exc), exc_type=type(exc).__name__)
        return None
    if None in found:
        return None
    return [v | {"document_id": d, "title": title} for (d, title), values in zip(titles.items(), found, strict=True)
            for v in values if v["decided"]]
