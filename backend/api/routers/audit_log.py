"""
Audit log router — immutable evidence lineage trail.
Frontend uses this to render the evidence lineage panel per entity and the Audit Trail page.
"""

import asyncio
from collections import Counter

import structlog
from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from api.dependencies import CurrentUserDep, Neo4jDep, SupabaseDep
from api.services import tenant
from api.services.graph import GraphService
from api.services.identity import display_names
from api.services.pii import PIIService, alias_key, name_index
from api.supabase_http import is_range_past_end

log = structlog.get_logger(__name__)
router = APIRouter()

_COLUMNS = "id, action, entity_type, entity_id, performed_by, timestamp, details"
_SCAN_PAGE = 1000
# shortcut: the summary and the export read the matching rows in pages and count in Python, because
# PostgREST has no GROUP BY and a view would be a schema change. Fine at this log's size (thousands);
# move to an RPC when it reaches hundreds of thousands.
_SUMMARY_CAP = 50_000
EXPORT_CAP = 5_000
# Kept as written: the record of what happened. Every other string (entity ids, details) is masked.
_EXPORT_PLAIN = {"id", "timestamp", "action", "entity_type", "performed_by"}


def _kept_plain(key: str, value) -> bool:
    """A performer recorded by name or email (a source system's "approved_by") is a person, not a user
    id, so it is masked like the rest; a user id stays as the record of who acted."""
    if key == "performed_by":
        return not (isinstance(value, str) and (" " in value or "@" in value))
    return key in _EXPORT_PLAIN


def _query(supabase, columns: str, entity_type, entity_id, action, performed_by):
    query = supabase.table("audit_log").select(columns, count="exact")
    if entity_type:
        query = query.eq("entity_type", entity_type)
    if entity_id:
        query = query.eq("entity_id", entity_id)
    if action:
        query = query.eq("action", action)
    if performed_by:
        query = query.eq("performed_by", performed_by)
    return query


async def _scan(supabase, user, columns: str, cap: int, **filters) -> tuple[list[dict], int]:
    """Every matching row, newest first, up to `cap`, and the true number that matched."""
    rows: list[dict] = []
    total = 0
    while len(rows) < cap:
        query = await tenant.scope_audit(_query(supabase, columns, **filters), user, supabase)
        start = len(rows)
        page = await asyncio.to_thread(
            lambda: query.order("timestamp", desc=True).range(start, start + min(_SCAN_PAGE, cap - start) - 1).execute()
        )
        total = page.count or 0
        rows.extend(page.data or [])
        if not page.data or len(rows) >= total:
            break
    return rows, total


@router.get("/", summary="Query audit log by entity")
async def get_audit_log(
    current_user: CurrentUserDep,
    supabase: SupabaseDep,
    entity_type: str | None = Query(None, max_length=100, description="asset, document, brief, conflict, quarantine_item, query"),
    entity_id: str | None = Query(None, max_length=200, description="ID of the specific entity"),
    action: str | None = Query(None, max_length=100, description="Filter by action type"),
    performed_by: str | None = Query(None, max_length=200, description="Filter by user ID"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> dict:
    """
    Returns immutable audit trail entries for the evidence lineage panel.
    Ordered chronologically descending (most recent first). `total` counts every matching entry,
    and an offset past the end is an empty page with that total, not an error.
    """
    filters = {"entity_type": entity_type, "entity_id": entity_id, "action": action, "performed_by": performed_by}
    query = await tenant.scope_audit(_query(supabase, _COLUMNS, **filters), current_user, supabase)
    try:
        result = await asyncio.to_thread(
            lambda: query.order("timestamp", desc=True).range(offset, offset + limit - 1).execute()
        )
        items, total = result.data or [], result.count or 0
    except Exception as exc:
        if offset == 0 or not is_range_past_end(exc):
            raise
        # A range past the last row is PostgREST's 416: an empty page with the real total.
        head = await tenant.scope_audit(_query(supabase, "id", **filters), current_user, supabase)
        result = await asyncio.to_thread(lambda: head.range(0, 0).execute())
        items, total = [], result.count or 0

    # The trail listed who acted as raw auth UUIDs; an auditor reads a name. The id stays for filtering.
    names = await display_names(supabase, [i.get("performed_by") for i in items])
    for i in items:
        i["performed_by_name"] = names.get(i.get("performed_by"))
    return {
        "items": items,
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@router.get("/summary", summary="Audit entry counts by entity type")
async def audit_summary(
    current_user: CurrentUserDep,
    supabase: SupabaseDep,
    entity_id: str | None = Query(None, max_length=200),
) -> dict:
    """Counts per entity type over every visible entry (under the entity id filter, when given), so
    the page's type tabs count the whole log rather than the page it has loaded."""
    rows, total = await _scan(
        supabase, current_user, "entity_type", _SUMMARY_CAP,
        entity_type=None, entity_id=entity_id, action=None, performed_by=None,
    )
    return {"total": total, "by_entity_type": dict(Counter(r.get("entity_type") or "unknown" for r in rows))}


class AuditExportRequest(BaseModel):
    entity_type: str | None = Field(None, max_length=100)
    entity_id: str | None = Field(None, max_length=200)


@router.post("/export", summary="Export the audit log with personal identifiers masked (DPDP)")
async def export_audit_log(
    body: AuditExportRequest,
    current_user: CurrentUserDep,
    supabase: SupabaseDep,
    driver: Neo4jDep,
) -> dict:
    """The audit log, newest first, with names and ID numbers masked the same way throughout the file. The person
    who acted stays as a user id.

    A POST, not a GET: every export is itself recorded in the audit log (counts only, never the masked
    values), so a prefetch or a read-only sweep must never trigger one. Capped at EXPORT_CAP.
    """
    rows, total = await _scan(
        supabase, current_user, _COLUMNS, EXPORT_CAP,
        entity_type=body.entity_type, entity_id=body.entity_id, action=None, performed_by=None,
    )
    names = await display_names(supabase, [r.get("performed_by") for r in rows])
    # Anyone named in `details`, not just the performers: every Person in the graph, plus performers
    # a source system recorded by name ("Suresh Yadav") rather than by user id.
    try:
        graph_names = await GraphService(driver).person_names()
    except Exception as exc:  # noqa: BLE001 - the pattern and performer masks still apply
        log.warning("audit_export.person_names_unavailable", error=str(exc))
        graph_names = []
    named_performers = [p for p in {r.get("performed_by") for r in rows} if p and p not in names and " " in p]
    person_names = name_index(n for n in [*names.values(), *graph_names, *named_performers] if n)
    pii = PIIService()
    aliases: dict[tuple[str, str], str] = {}
    counts: Counter = Counter()
    distinct: Counter = Counter()

    def mask(text: str) -> str:
        out, cursor = [], 0
        for s in pii.detect(text, person_names):
            key = alias_key(s)
            if key not in aliases:
                distinct[s["pii_type"]] += 1
                aliases[key] = f"[{s['pii_type']}_{distinct[s['pii_type']]}]"
            counts[s["pii_type"]] += 1
            out.append(text[cursor : s["start"]])
            out.append(aliases[key])
            cursor = s["end"]
        out.append(text[cursor:])
        return "".join(out)

    def walk(value):
        if isinstance(value, str):
            return mask(value)
        if isinstance(value, dict):
            return {k: walk(v) for k, v in value.items()}
        if isinstance(value, list):
            return [walk(v) for v in value]
        return value

    # Masking is CPU work; off the event loop, so one export cannot stall every other request.
    items = await asyncio.to_thread(
        lambda: [{k: (v if _kept_plain(k, v) else walk(v)) for k, v in r.items()} for r in rows]
    )
    truncated = total > len(items)

    try:
        await asyncio.to_thread(
            lambda: supabase.table("audit_log").insert({
                "action": "audit_log_exported",
                "entity_type": "audit_log",
                "entity_id": None,
                "performed_by": current_user.get("user_id", "unknown"),
                "details": {
                    "filters": body.model_dump(exclude_none=True),
                    "rows": len(items),
                    "truncated": truncated,
                    "pii_counts": dict(counts),
                    "basis": "DPDP Act 2023 export boundary",
                },
            }).execute()
        )
    except Exception as exc:  # noqa: BLE001 — the export itself is the user's goal; log the gap
        log.warning("audit_log.export_audit_failed", error=str(exc))

    return {
        "items": items,
        "total": total,
        "exported": len(items),
        "truncated": truncated,
        "pii_counts": dict(counts),
        "note": "Personal identifiers are masked. The audit log itself is unmodified.",
    }
