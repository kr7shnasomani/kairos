"""Recording that two sources disagree. Used by promotion and by the document pipeline, so a conflict is filed the same way."""

import asyncio
import uuid
from datetime import datetime, timedelta

from postgrest.exceptions import APIError


def conflict_id_of(edge_id: str) -> str:
    """The id of the conflict a new fact causes. Made from the fact, so filing it again finds it, not a second one."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"conflict:{edge_id}"))


async def _insert_once(db, table: str, row: dict) -> None:
    try:
        await asyncio.to_thread(lambda: db.table(table).insert(row).execute())
    except APIError as exc:
        if exc.code != "23505":  # there already: an earlier try stored it
            raise


async def file_conflict(db, conflict: dict, asset_id: str, now: datetime, *, edge_id: str) -> str:
    """Store what `GraphService.detect_conflict` found about the new fact `edge_id`, and return its id.

    One on the engineering track is closed only by a decision on a change (MoC), so its draft is opened
    here too. Without one there was nothing to approve or reject, and the conflict stayed open for good.
    Safe to repeat, so a try that stopped between the two writes is finished by the next.
    """
    engineering = conflict["track"] == "engineering"
    conflict_id = conflict_id_of(edge_id)
    await _insert_once(db, "knowledge_conflicts", {
        "conflict_id": conflict_id,
        "asset_id": asset_id,
        **{k: conflict[k] for k in ("track", "parameter", "source_a", "source_b", "authority_a", "authority_b", "severity")},
        "status": "pending_moc" if engineering else "open",
        "sla_deadline": (now + timedelta(hours=conflict["sla_hours"])).isoformat(),
    })
    if engineering:
        await _insert_once(db, "moc_items", {
            "moc_id": f"MOC-{uuid.UUID(conflict_id).hex[:12].upper()}",
            "conflict_id": conflict_id,
            "asset_id": asset_id,
            "description": (
                f"{conflict['source_b'].get('document_id')} disagrees with {conflict['source_a'].get('document_id')} "
                f"about {str(conflict['parameter']).replace('_', ' ').lower()} on {asset_id}. "
                "Approving accepts the new source and closes the old value."
            ),
            "status": "draft",
        })
    return conflict_id
