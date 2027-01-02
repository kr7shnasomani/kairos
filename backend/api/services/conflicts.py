"""Documents that set different values for one limit. Used by the document pipeline and by promotion, so a conflict
is found and filed the same way."""

import asyncio
import hashlib
import uuid
from datetime import datetime, timedelta
from typing import Any

from postgrest.exceptions import APIError

from api.services import tenant
from api.services.limits import differ, exact_limit, label, same_limit, same_value
from api.services.metrics import conflicts_open


async def _insert_once(db, table: str, row: dict) -> bool:
    try:
        await asyncio.to_thread(lambda: db.table(table).insert(row).execute())
    except APIError as exc:
        if exc.code != "23505":  # there already: an earlier try stored it
            raise
        return False
    return True


def _source(fact: dict[str, Any]) -> dict[str, Any]:
    return {k: fact.get(k) for k in ("edge_id", "document_id", "authority_level", "confidence", "value", "quote")} | {"parameter": fact["relationship_type"]}


def both_can_stand(conflict: dict[str, Any]) -> bool:
    """Whether the two sides name different limits, one narrower than the other: "bearing temperature" and "thrust
    bearing temperature". They were filed because they may be one, and a person may find that they are two."""
    a, b = ((conflict.get(s) or {}).get("parameter") for s in ("source_a", "source_b"))
    return bool(a and b) and not exact_limit(a, b)


async def raise_conflicts(db, graph, asset_id: str, edge_id: str, now: datetime, *, settled: str | None = None) -> list[str]:
    """File a conflict for each value in force that the new limit `edge_id` contradicts, and return their ids.

    Read after the limit is stored, and the id is made from both facts, so of two documents read at the same
    moment one finds the other, and filing it again finds the first.
    `settled` is the conflict this limit has just won: what still contradicts it then is a decision of its own.
    """
    if tenant.asset_group(asset_id) == "public":
        return []  # nobody can change a public record, so there is nothing to decide
    limits = await graph.limits_in_force(asset_id)
    new = next((f for f in limits if f["edge_id"] == edge_id), None)
    if not new:  # closed or marked wrong since: that decision stands
        return []
    others: list[dict[str, Any]] = []  # one for each value of each limit, the first being the most authoritative
    # The same limit before one that only sounds like it: a new bearing limit disputes the bearing's, not the thrust bearing's.
    for fact in sorted(limits, key=lambda f: not exact_limit(f["relationship_type"], new["relationship_type"])):
        same_paper = fact["document_id"] == new["document_id"]
        # One paper may well give a bearing and a thrust bearing their own limits, but not one limit two values.
        if differ(fact, new) and not (same_paper and not exact_limit(fact["relationship_type"], new["relationship_type"])) and not any(
            same_value(fact["value"], o["value"]) and exact_limit(fact["relationship_type"], o["relationship_type"]) for o in others
        ):
            others.append(fact)
    if not others:
        return []
    undecided = (await asyncio.to_thread(
        lambda: db.table("knowledge_conflicts").select("conflict_id, parameter, source_a, source_b")
        .eq("asset_id", asset_id).neq("status", "resolved").execute()
    )).data or []
    papers = (await asyncio.to_thread(
        lambda: db.table("documents").select("document_id, occurred_at, ingested_at").in_("document_id", sorted({f["document_id"] for f in (new, *others)})).execute()
    )).data or []
    dated = {p["document_id"] for p in papers if p.get("occurred_at")}
    stored = {p["document_id"]: p.get("ingested_at") or "" for p in papers}
    filed = []
    for other in others:
        # The later document is the change. A paper without a date of its own only has the day it was uploaded, which
        # says nothing: then the more authoritative one is the change, so a bulletin loaded first is not the old value.
        by_date = {other["document_id"], new["document_id"]} <= dated
        old, change = sorted((other, new), key=lambda f: (
            datetime.fromisoformat(f["valid_from"]) if by_date else 0, -f["authority_level"], datetime.fromisoformat(f["valid_from"]),
            # Never "the one I just stored": of two papers read at once each would see itself as the change.
            stored.get(f["document_id"], ""), f["edge_id"]))
        conflict_id = str(uuid.uuid5(uuid.NAMESPACE_URL, "conflict:" + "|".join(sorted((old["edge_id"], change["edge_id"])))))
        if conflict_id != settled and not any(c["conflict_id"] not in (conflict_id, settled) and _same_dispute(c, old, change) for c in undecided):
            await _file(db, conflict_id, asset_id, old, change, now)
            filed.append(conflict_id)
    return filed


def _same_dispute(conflict: dict[str, Any], old: dict[str, Any], change: dict[str, Any]) -> bool:
    """Whether an undecided conflict is already about these two values of these limits, so another paper that repeats
    one adds nothing."""
    def is_side(name: str, fact: dict[str, Any]) -> bool:
        side = conflict.get(name) or {}
        return bool(same_value(str(side.get("value") or ""), fact["value"])) and exact_limit(side.get("parameter") or conflict["parameter"], fact["relationship_type"])

    return any(is_side("source_a", x) and is_side("source_b", y) for x, y in ((old, change), (change, old)))


async def _file(db, conflict_id: str, asset_id: str, old: dict[str, Any], change: dict[str, Any], now: datetime) -> None:
    """Store the conflict and, on the engineering track, the draft of the change that decides it."""
    parameter, level = change["relationship_type"], change["authority_level"]
    # A new operating limit needs a change approval. How often a job is done is the planner's to settle.
    engineering = not parameter.endswith("_INTERVAL")
    track = "engineering" if engineering else "administrative"
    conflict = {
        "conflict_id": conflict_id, "asset_id": asset_id, "parameter": parameter,
        "track": track,
        "severity": "critical" if level == 1 else "major" if engineering else "minor",
        "source_a": _source(old), "source_b": _source(change),
        "authority_a": old["authority_level"], "authority_b": level,
        "status": "pending_moc" if engineering else "open",
        "sla_deadline": (now + timedelta(hours=24 if engineering else 5 * 24)).isoformat(),
    }
    if await _insert_once(db, "knowledge_conflicts", conflict):
        conflicts_open.add(1, {"track": track})
    if engineering:
        await _insert_once(db, "moc_items", {
            "moc_id": f"MOC-{uuid.UUID(conflict_id).hex[:12].upper()}",
            "conflict_id": conflict_id,
            "asset_id": asset_id,
            # Without the values: nobody has checked them yet, and a brief quotes this line. The page shows both sides.
            "description": (
                (f"{label(parameter)} of {asset_id}: {change['document_id']} gives two different values. Approving accepts the second and closes the first."
                 if change["document_id"] == old["document_id"] else
                 f"{label(parameter)} of {asset_id}: two documents in force give different values. "
                 f"Approving accepts the one of {change['document_id']} and closes the one of {old['document_id']}.")
                + ("" if exact_limit(parameter, old["relationship_type"]) else
                   f" The other document calls it {label(old['relationship_type']).lower()}: if those are two limits, reject this and both stay.")
            ),
            "conflicting_sources": [{"document_id": f["document_id"], "value": f["value"]} for f in (old, change)],
            "status": "draft",
        })


async def brought_in(db, graph, conflict: dict[str, Any], side: str, user_id: str, *, itself: bool = False) -> bool:
    """Whether this person brought in the value of one side ("source_a" is the older one, "source_b" the change), by
    uploading or promoting any paper that sets it or ever did. Worked out when somebody decides, because a paper can
    repeat the value at any time. `itself` counts only the paper the conflict names."""
    source, asset_id = conflict.get(side) or {}, conflict.get("asset_id")
    if not (asset_id and source.get("edge_id") and source.get("value")):
        return False
    facts = [source, *([] if itself else repeats(await graph.limits_in_force(asset_id, ever=True), source, conflict["parameter"]))]
    uploaded, promoted = await asyncio.gather(
        asyncio.to_thread(lambda: db.table("documents").select("document_id").in_("document_id", sorted({f["document_id"] for f in facts}))
                          .eq("ingested_by", user_id).limit(1).execute()),
        asyncio.to_thread(lambda: db.table("audit_log").select("entity_id").eq("action", "quarantine_promoted").eq("performed_by", user_id)
                          .in_("details->>edge_id", sorted({f["edge_id"] for f in facts})).limit(1).execute()),
    )
    return bool(uploaded.data or promoted.data)


def repeats(limits: list[dict[str, Any]], source: dict[str, Any], parameter: str, *, rounding: bool = True) -> list[dict[str, Any]]:
    """The other facts in force that set the same value for the same limit as a conflict's `source`. `parameter` is
    the conflict's, for an older row whose sides do not name their own."""
    own = source.get("parameter") or parameter
    return [f for f in limits if f["edge_id"] != source.get("edge_id") and exact_limit(f["relationship_type"], own) and same_value(f["value"], str(source.get("value") or ""), rounding=rounding)]


def replaced(document_id: str, own: list[dict[str, Any]], in_force: dict[str, list[dict[str, Any]]]) -> tuple[list[dict[str, Any]], list[str], str]:
    """What replacing this document would do to `own`, the limits it sets: those no other paper gives, the facts that
    take over a person's confirmation from it, and a mark of every limit that answer rests on ("" when none is lost).

    The other paper has to give the same number. The room for rounding that keeps 16.2 bar and 235 psi from being a
    conflict let one person move a limit a little with every new version.
    """
    lost, confirmed, rests_on = [], [], set()
    for fact in own:
        limits = in_force[fact["asset_id"]]
        same = [o for o in limits if o["document_id"] != document_id and exact_limit(o["relationship_type"], fact["relationship_type"])
                and same_value(o["value"], fact["value"], rounding=False)]
        if not same:
            lost.append(fact)
            rests_on |= {f"{o['edge_id']} {o['verification_status']}" for o in limits if same_limit(o["relationship_type"], fact["relationship_type"])}
        elif fact["verification_status"] == "verified" and not any(o["verification_status"] == "verified" for o in same):
            confirmed.append(same[0]["edge_id"])
    return lost, confirmed, hashlib.sha256("|".join(sorted(rests_on)).encode()).hexdigest() if lost else ""


async def replacing(db, graph, document_id: str) -> tuple[list[dict[str, Any]], str]:
    """`replaced` as things stand now: the limits that would be lost, and the mark. A limit that still waits for its check
    is lost too: nobody can confirm it once its paper is replaced. How far each conflict about them has got is added to
    the mark: a change that was refused leaves both values in force until somebody closes the conflict."""
    own, waiting = await asyncio.gather(graph.limits_of_document(document_id), asyncio.to_thread(
        lambda: db.table("quarantine_items").select("item_id, asset_id, session_context").eq("review_status", "pending")
        .eq("session_context->>document_id", document_id).execute()
    ))
    unchecked = [
        {"asset_id": i["asset_id"], "edge_id": i["item_id"], "relationship_type": limit["parameter"], "value": limit["value"], "verification_status": "unverified"}
        for i in waiting.data or [] if i["asset_id"] and (limit := i["session_context"].get("limit")) and not limit.get("restated")
    ]
    in_force = await graph.limits_on({f["asset_id"] for f in [*own, *unchecked]})
    lost, _, mark = replaced(document_id, own, in_force)
    lost += replaced(document_id, unchecked, in_force)[0]
    if not lost:
        return [], ""
    about = (await asyncio.to_thread(
        lambda: db.table("knowledge_conflicts").select("conflict_id, asset_id, parameter, status").in_("asset_id", sorted({f["asset_id"] for f in lost})).execute()
    )).data or []
    decided = sorted([f"{f['edge_id']} waits" for f in unchecked if f in lost] + [
        f"{c['conflict_id']} {c['status']}" for c in about if any(c["asset_id"] == f["asset_id"] and same_limit(c["parameter"], f["relationship_type"]) for f in lost)])
    return lost, f"{mark}.{hashlib.sha256('|'.join(decided).encode()).hexdigest()}"


async def brought_in_version(db, graph, paper: str, other: str, user_id: str) -> bool:
    """Whether this person brought in a limit that `paper` sets and `other` does not."""
    known = await graph.limits_of_document(other)
    for fact in await graph.limits_of_document(paper):
        if not repeats([k for k in known if k["asset_id"] == fact["asset_id"]], fact, fact["relationship_type"], rounding=False) and await brought_in(
            db, graph, {"asset_id": fact["asset_id"], "parameter": fact["relationship_type"], "source_b": fact}, "source_b", user_id,
        ):
            return True
    return False


def setting(limits: list[dict[str, Any]], source: dict[str, Any], parameter: str) -> dict[str, Any] | None:
    """The fact that sets this side's value now: its own or, when that paper was replaced, one that says the same."""
    return next((f for f in limits if f["edge_id"] == source["edge_id"]), None) or next(iter(repeats(limits, source, parameter)), None)


async def holding(graph, asset_id: str, source: dict[str, Any], parameter: str) -> dict[str, Any] | None:
    """`setting`, as things stand now."""
    return setting(await graph.limits_in_force(asset_id), source, parameter)


def refused(limits: list[dict[str, Any]], lost: dict[str, Any], stands: dict[str, Any], parameter: str) -> list[dict[str, Any]]:
    """The other facts that fall with a value that lost: those that repeat it. One that also repeats the value that
    stands stays: 16.25 bar rounds to 16.2 and to 16.3, and deciding between those two left no limit at all."""
    if not lost.get("edge_id") or not lost.get("value"):
        return []
    kept = {stands.get("edge_id"), *(f["edge_id"] for f in repeats(limits, stands, parameter))}
    return [f for f in repeats(limits, lost, parameter) if f["edge_id"] not in kept]


def closing(limits: list[dict[str, Any]], lost: dict[str, Any] | None, stands: dict[str, Any], parameter: str) -> list[str]:
    """What to close for a value that lost: `refused`, and the fact it came from."""
    return [*(f["edge_id"] for f in refused(limits, lost, stands, parameter)), lost["edge_id"]] if lost and lost.get("edge_id") else []
