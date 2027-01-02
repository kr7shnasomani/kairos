"""
Governance router — Layer 7: Dual-Track Governance and Adjudication Plane.
Manages knowledge conflicts, MoC items, quarantine review, and blast-radius reports.
"""

import asyncio
import hashlib
import hmac
import json
import math
import time
from datetime import UTC, datetime, timedelta

import structlog
from fastapi import APIRouter, Body, Depends, Header, HTTPException, Query, Request, status

from api.dependencies import (
    ConflictIdDep,
    CurrentUserDep,
    DbDep,
    ElasticsearchDep,
    Neo4jDep,
    QdrantDep,
    QuarantineItemIdDep,
    SettingsDep,
    allowed_authority,
    demo_llm_budget,
    demo_promote_cap,
    refuse_unstorable,
    require_role,
    site_scope,
)
from api.models.document import (
    PromoteQuarantineRequest,
    RejectMocRequest,
    RequestQuarantineInfoRequest,
    SettleRecheckRequest,
)
from api.services import field_notes, tenant
from api.services.brief_recheck import is_recheck, settle_recheck
from api.services.conflicts import (
    both_can_stand,
    brought_in,
    brought_in_version,
    closing,
    holding,
    raise_conflicts,
    refused,
    repeats,
    setting,
)
from api.services.corpus import TEST_QUARANTINE_CONTENT, document_rows, real_assets
from api.services.event_bus import governor_exempt
from api.services.graph import GraphService
from api.services.identity import display_names, readable_signer
from api.services.info_requests import ask_submitter
from api.services.llm import LLMService
from api.services.moc_draft import draft_moc_change
from api.services.old_values import change_rejected, sides, still_stated
from api.services.review_items import changed, refuse_unseen, still
from api.services.search_engine import SearchEngineService
from api.services.timeline import as_utc
from api.services.topology import fixture_document_ids, mark_fixture_blast_radius
from api.services.vector_store import VectorStoreService
from api.utils.undo import undo

log = structlog.get_logger(__name__)
router = APIRouter()

# Longer than the API lets a request run, so a promotion this old without its audit row has stopped, not slowed.
_PROMOTION_RUNS_FOR = timedelta(minutes=2)


# =============================================================================
# Conflicts
# =============================================================================

@router.get("/conflicts", summary="List open knowledge conflicts")
async def list_conflicts(
    current_user: CurrentUserDep,
    db: DbDep,
    track: str | None = Query(None, description="'administrative' or 'engineering'"),
    asset_id: str | None = Query(None),
    conflict_status: str | None = Query(None, alias="status", description="open, pending_moc, resolved"),
    include_non_asserting: bool = Query(
        False,
        description="Include rows that only record which document mentions what (DOCUMENTED_BY "
        "and similar). They are not disagreements",
    ),
    overdue: bool = Query(False, description="Only undecided conflicts past their SLA deadline"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0, le=10_000_000),
) -> dict:
    """Documents that disagree. The `administrative` track is for small inconsistencies, due in 5 days; the
    `engineering` track needs a change approval, due in 24 hours on critical equipment.

    Rows whose `parameter` is a provenance or structural relationship type are left out. They are
    filtered in the query, because `count` and `range` are computed there and dropping rows afterwards
    would make `total` wrong.
    """
    now = datetime.now(UTC)
    query = db.table("knowledge_conflicts").select(
        "conflict_id, track, asset_id, parameter, source_a, source_b, authority_a, authority_b, severity, status, sla_deadline, escalated_at, created_at",
        count="exact",
    )
    if not include_non_asserting:
        query = query.not_.in_("parameter", sorted(GraphService.NON_ASSERTING_RELATIONSHIPS))
    # Test assets are hidden in the query, like every other list (`corpus.TEST_ASSET_PREFIXES`). The page
    # used to drop them in the browser from an older, shorter prefix list, after the page was cut.
    query = real_assets(query, "asset_id")
    query = tenant.scope(query, current_user, "asset_id", nullable=True)
    query = tenant.pin_records(query, current_user, site_scope(current_user, None), "knowledge_conflicts")
    if overdue:
        query = query.lt("sla_deadline", now.isoformat()).neq("status", "resolved")
    if track:
        query = query.eq("track", track)
    if asset_id:
        query = query.eq("asset_id", asset_id)
    if conflict_status:
        # "open,pending_moc" asks for both: the overview counts what still needs a decision.
        if "," in conflict_status:
            query = query.in_("status", conflict_status.split(","))
        else:
            query = query.eq("status", conflict_status)

    result = await asyncio.to_thread(
        lambda: query.order("created_at", desc=True).range(offset, offset + limit - 1).execute()
    )
    items = []
    for row in result.data or []:
        sla_due_at = row.get("sla_deadline")
        is_overdue = bool(sla_due_at and datetime.fromisoformat(sla_due_at.replace("Z", "+00:00")) < now)
        items.append({**row, "sla_due_at": sla_due_at, "is_overdue": is_overdue})
    return {"items": items, "total": result.count or 0, "limit": limit, "offset": offset}


@router.get("/conflicts/{conflict_id}", summary="Get conflict detail and blast-radius report")
async def get_conflict(
    conflict_id: ConflictIdDep,
    current_user: CurrentUserDep,
    db: DbDep,
    driver: Neo4jDep,
    es: ElasticsearchDep,
    settings: SettingsDep,
) -> dict:
    """Returns full conflict detail including both conflicting sources and blast-radius impact. `still_stated`
    lists the current documents that still give the value being replaced (`services/old_values.py`). `both_can_stand`
    says that the two sides name different limits, so a rejected change leaves both in force."""
    result = await asyncio.to_thread(
        lambda: db.table("knowledge_conflicts")
        .select("*")
        .eq("conflict_id", conflict_id)
        .execute()
    )
    if not result.data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Conflict '{conflict_id}' not found")

    conflict = result.data[0]
    # Readable names for the decision panel: who resolved it, and the source files rather than bare ids.
    if conflict.get("resolved_by"):
        names = await display_names(db, [conflict["resolved_by"]])
        conflict["resolved_by_name"] = names.get(conflict["resolved_by"])
    sources = [s for s in (conflict.get("source_a"), conflict.get("source_b")) if isinstance(s, dict)]
    stated = await still_stated(db, GraphService(driver), SearchEngineService(es, settings), conflict)
    listed = {d["document_id"] for d in (stated or {}).get("documents") or []}
    # Other documents in force that set the same value: a decision closes theirs too. Not the ones already listed.
    in_force = await GraphService(driver).limits_in_force(conflict["asset_id"]) if conflict.get("asset_id") and any(s.get("edge_id") and s.get("value") for s in sources) else []
    also = {
        id(s): sorted({f["document_id"] for f in repeats(in_force, s, conflict["parameter"])} - listed - {s.get("document_id")}) if s.get("edge_id") and s.get("value") else []
        for s in sources
    }
    files = {r["document_id"]: r.get("file_name") for r in await document_rows(
        db, [s.get("document_id") for s in sources] + [d for ids in also.values() for d in ids])}
    for s in sources:
        if not s.get("file_name") and files.get(s.get("document_id")):
            s["file_name"] = files[s["document_id"]]
        s["also"] = [{"document_id": d, "file_name": files.get(d) or d} for d in also[id(s)]]
    # Compute blast-radius from the older document (source_a)
    source_a_doc_id = (conflict.get("source_a") or {}).get("document_id")
    blast = {}
    if source_a_doc_id:
        blast = await GraphService(driver).get_blast_radius(source_a_doc_id)

    return {"conflict": conflict, "blast_radius": blast, "still_stated": stated, "both_can_stand": both_can_stand(conflict)}


@router.post("/conflicts/{conflict_id}/resolve", summary="Resolve an administrative conflict")
async def resolve_conflict(
    conflict_id: ConflictIdDep,
    current_user: CurrentUserDep,
    db: DbDep,
    resolution: dict = Body(...),
    driver: Neo4jDep = None,
) -> dict:
    """
    Closes a conflict on the administrative track. One on the engineering track is closed by
    approving its change (MoC), here or from the plant's own system, and can be closed here only once
    that change was rejected: the old value stands and there is no approval left to wait for. The facts the
    rejected source states about that parameter are then marked disputed, so they stop counting as verified, unless
    the two sides name different limits (`both_can_stand`): then neither is touched.
    Whoever brought in a document that sets the value that would stand cannot do it (403), except in the demo login.
    """
    if len(json.dumps(resolution, default=str, ensure_ascii=False)) > 4000:
        # Stored whole in the audit row, which is permanent.
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Resolution is too long.")
    await tenant.guard_row(db, current_user, "knowledge_conflicts", conflict_id)
    result = await asyncio.to_thread(
        lambda: db.table("knowledge_conflicts")
        .select("conflict_id, track, status, asset_id, parameter, source_a, source_b, authority_a, authority_b")
        .eq("conflict_id", conflict_id)
        .execute()
    )
    if not result.data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Conflict '{conflict_id}' not found")

    conflict = result.data[0]
    if conflict["track"] == "engineering" and not await change_rejected(db, conflict_id):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Engineering-track conflicts are closed by deciding their MoC, here or in the plant's MoC system.",
        )

    if conflict["status"] == "resolved":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Conflict already resolved.")

    administrative = conflict["track"] == "administrative"
    lost, stands = sides(conflict) if administrative else (conflict.get("source_b") or {}, conflict.get("source_a") or {})
    graph, asset_id, rejected_document = GraphService(driver), conflict.get("asset_id"), lost.get("document_id")
    side = "source_b" if stands is conflict.get("source_b") else "source_a"
    if not tenant.is_demo_user(current_user) and await brought_in(db, graph, conflict, side, current_user.get("user_id", "unknown")):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your own document is the one that would stand. Someone else has to resolve this conflict.",
        )

    named = bool(asset_id and stands.get("edge_id") and stands.get("value"))
    # The other value stays when the one that would stand is no longer in force, replaced or marked wrong since: the
    # equipment would have none left, or lose one that was approved in its place.
    def decide(limits: list[dict]) -> dict[str, list] | None:
        if named and not setting(limits, stands, conflict["parameter"]):
            return None
        if administrative:
            # A conflict about dates, or an older one, holds no value to close.
            return {"close": closing(limits, lost, stands, conflict["parameter"])} if lost.get("value") else None
        if not rejected_document or not asset_id or both_can_stand(conflict):
            return None
        # Every paper that sets the refused value, because a second one files no conflict of its own. A limit is one
        # fact: the same paper can hold a sound value beside the refused one.
        return {"dispute": [(f["document_id"], f["relationship_type"], f["edge_id"]) for f in refused(limits, lost, stands, conflict["parameter"])]
                + [(rejected_document, conflict["parameter"], lost.get("edge_id") if lost.get("value") else None)]}

    # First, so a failure leaves the conflict open; doing the same again changes nothing.
    disputed = await graph.settle_limits(asset_id, datetime.now(UTC), decide, by=current_user.get("user_id", "unknown"), why=conflict_id)
    if disputed is not None and not administrative:
        await field_notes.withdraw(db, rejected_document, why=conflict_id, take_over=True)

    async def ask_again() -> None:
        if named and not both_can_stand(conflict) and (kept := await holding(graph, asset_id, stands, conflict["parameter"])):
            await raise_conflicts(db, graph, asset_id, kept["edge_id"], datetime.now(UTC), settled=conflict_id)

    await ask_again()
    now = datetime.now(UTC).isoformat()
    # Conditional: a second resolve overwrote who resolved it and when.
    claim = await asyncio.to_thread(
        lambda: db.table("knowledge_conflicts").update({
            "status": "resolved",
            "resolved_by": current_user.get("user_id", "unknown"),
            "resolved_at": now,
        }).eq("conflict_id", conflict_id).neq("status", "resolved").execute()
    )
    if not claim.data:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Conflict already resolved.")
    await asyncio.to_thread(
        lambda: db.table("audit_log").insert({
            "action": "conflict_resolved",
            "entity_type": "knowledge_conflict",  # the name `sla_service` writes; two names split the audit filter
            "entity_id": conflict_id,
            "performed_by": current_user.get("user_id", "unknown"),
            "details": {"resolution": resolution, "track": conflict["track"], **({"facts": disputed[:200]} if disputed else {})},
        }).execute()
    )
    # Once more: a paper with the refused value that was stored in between saw this conflict still open, and filed none.
    await ask_again()
    log.info("conflict.resolved", conflict_id=conflict_id, resolver=current_user.get("user_id"))
    return {"status": "resolved", "conflict_id": conflict_id}


# =============================================================================
# Quarantine Layer
# =============================================================================

# The document pipeline files its own review rows (unresolved tags, low-confidence entities, P&ID
# elements) as `deviation_flag` with tenant.PIPELINE_SUBMITTER. Only a flag a person raised freezes briefs.


def _refuse_settled_elsewhere(item: dict) -> None:
    """A deviation flag a person raised froze the asset's briefs, and only
    `POST /events/deviation-flag/{id}/resolve` releases them. Promoting or disputing it here closed the
    flag and left the briefs frozen for good, because that route then refuses a non-pending flag.
    A brief sent for recheck is not a fact either: promoting the complaint would write it into the graph."""
    if is_recheck(item):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Settle a brief recheck with Settle recheck, which records what was wrong.",
        )
    if item.get("input_type") == "deviation_flag" and item.get("submitted_by") != tenant.PIPELINE_SUBMITTER:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Resolve a deviation flag with Resolve deviation, which also releases the asset's briefs.",
        )


@router.get("/quarantine", summary="List items in the quarantine layer")
async def list_quarantine(
    current_user: CurrentUserDep,
    db: DbDep,
    asset_id: str | None = Query(None),
    reviewer_id: str | None = Query(None),
    review_status: str | None = Query(None, description="pending, promoted, disputed, archived"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0, le=10_000_000),
) -> dict:
    """
    Returns unverified field inputs awaiting review.
    All quarantine results are clearly labeled as non-canonical.
    Items with input_type='elicitation_response' include full session_context (questions + answers).
    """
    now = datetime.now(UTC)
    query = db.table("quarantine_items").select(
        "item_id, asset_id, content, input_type, submitted_by, submitted_at, reviewer_id, review_status, work_order_id, session_context, sla_due_at, escalated_at",
        count="exact",
    )
    # The P&ID manifest row is pipeline bookkeeping (it indexes a drawing's elements for the topology
    # page) — not a field input anyone can promote or dispute, yet it sat in the review queue reading
    # "PID_TOPOLOGY_MANIFEST:DOC-…". Excluded in the query so `total` still matches the list.
    query = query.not_.like("content", "PID_TOPOLOGY_MANIFEST:*")
    # Items the e2e harness wrote are hidden, not deleted, and counted below (`corpus`).
    query = query.not_.like("content", TEST_QUARANTINE_CONTENT)
    query = tenant.scope(query, current_user, "asset_id", nullable=True)
    query = tenant.pin_records(query, current_user, site_scope(current_user, None), "quarantine_items")
    if asset_id:
        query = query.eq("asset_id", asset_id)
    if reviewer_id:
        query = query.eq("reviewer_id", reviewer_id)
    # `all` exists for the review page: it shows Promoted/Disputed counts and a Resolved tab, which
    # were permanently 0/empty while it could only ever fetch pending rows.
    if review_status and review_status != "all":
        query = query.eq("review_status", review_status)
    elif not review_status:
        query = query.eq("review_status", "pending")  # default: pending items only

    result = await asyncio.to_thread(
        lambda: query.order("submitted_at", desc=True).range(offset, offset + limit - 1).execute()
    )
    excluded = await asyncio.to_thread(
        lambda: tenant.scope(
            db.table("quarantine_items").select("item_id", count="exact").like("content", TEST_QUARANTINE_CONTENT),
            current_user, "asset_id", nullable=True,
        ).limit(1).execute()
    )
    items = []
    rows = result.data or []
    # Submitter/reviewer are auth UUIDs for anything a signed-in user did; the review panel showed them raw.
    names = await display_names(db, [r.get("submitted_by") for r in rows] + [r.get("reviewer_id") for r in rows])
    for row in rows:
        sla = row.get("sla_due_at")
        is_overdue = bool(sla and datetime.fromisoformat(sla.replace("Z", "+00:00")) < now)
        items.append({
            **tenant.present_asset(dict(row)),
            "is_overdue": is_overdue,
            "submitted_by_name": names.get(row.get("submitted_by")),
            "reviewer_name": names.get(row.get("reviewer_id")),
        })
    return {
        "items": items,
        "total": result.count or 0,
        "limit": limit,
        "offset": offset,
        "note": "All items are unverified field inputs — not reviewed by engineering authority.",
        "excluded_test_items": excluded.count or 0,
    }


@router.get("/quarantine/{item_id}/photo", summary="Get a short-lived link to the photo on a deviation flag")
async def get_quarantine_photo(item_id: QuarantineItemIdDep, current_user: CurrentUserDep, db: DbDep) -> dict:
    """Open to whoever may read the review queue, like the item the photo belongs to."""
    missing = HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="This item has no photo.")
    rows = await asyncio.to_thread(
        lambda: db.table("quarantine_items").select("session_context").eq("item_id", item_id).limit(1).execute()
    )
    photo = ((rows.data[0].get("session_context") or {}) if rows.data else {}).get("photo")
    if not photo:
        raise missing
    try:
        url = await asyncio.to_thread(db.vault.create_signed_url, photo["storage_path"], 3600, {"content_type": "image/jpeg"})
    except Exception as exc:
        log.error("quarantine.photo_sign_failed", item_id=item_id, error=str(exc))
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Could not open the photo. Try again.") from exc
    return {"signed_url": url, "expires_in": 3600}


@router.post("/quarantine/{item_id}/promote", dependencies=[Depends(demo_promote_cap)], summary="Promote quarantine item to canonical graph")
async def promote_quarantine_item(
    item_id: QuarantineItemIdDep,
    payload: PromoteQuarantineRequest,
    db: DbDep,
    driver: Neo4jDep,
    current_user: dict = Depends(require_role("reliability", "admin")),
    qdrant: QdrantDep = None,
    es: ElasticsearchDep = None,
    settings: SettingsDep = None,
) -> dict:
    """
    Human authority promotes an unverified field input to the canonical temporal graph.
    Requires reliability or admin role — matches OPA `promote_quarantine` and the
    frontend PROMOTE_ROLES. Engineers resolve conflicts/MoC but do not promote quarantine. Whoever uploaded the
    document of a limit to check cannot promote it (403). Nobody promotes what they sent, or what a document they uploaded
    says, at levels 1 to 3, nor what they sent as more than a field observation. The demo login is exempt.

    The words of a voice note, an interview or a field observation are then indexed, so search and the Copilot
    find them. `searchable` is false when that step failed: the promotion holds, and sending the request again
    runs only what is missing, as it was first approved. It is null when the item has no words of its own to index.
    """
    await tenant.guard_row(db, current_user, "quarantine_items", item_id)
    result = await asyncio.to_thread(
        lambda: db.table("quarantine_items")
        .select("*")
        .eq("item_id", item_id)
        .execute()
    )
    if not result.data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Quarantine item '{item_id}' not found")

    async def make_searchable(promoted: dict) -> bool:
        return await field_notes.make_searchable(
            db, promoted, vector_store=VectorStoreService(qdrant, settings), engine=SearchEngineService(es, settings),
            embed=LLMService(settings).embed, settings=settings,
        )

    item = result.data[0]
    # A promotion that stopped halfway: done again from the start, as it was first approved.
    unfinished = field_notes.stopped_halfway(item)
    if unfinished and datetime.now(UTC) - as_utc(item["session_context"]["promotion"].get("tried_at") or item["reviewed_at"]) < _PROMOTION_RUNS_FOR:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This item is being promoted right now. Reload it in a minute.")
    if field_notes.awaits_indexing(item) and not unfinished:
        return {
            "status": "promoted", "item_id": item_id, "edge_id": None,
            "authority_level": item["session_context"]["promotion"]["authority_level"],
            "conflict_detected": False, "conflict_id": None, "searchable": await make_searchable(item),
        }
    if item["review_status"] != "pending" and not unfinished:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Item already has review_status='{item['review_status']}'.",
        )
    _refuse_settled_elsewhere(item)
    if not unfinished:
        refuse_unseen(item.get("session_context"), payload.rev)

    asset_id = item.get("asset_id")
    if not asset_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Quarantine item has no asset_id — cannot link to graph.")

    ctx = item.get("session_context") or {}
    if item.get("submitted_by") == current_user.get("user_id") and (payload.authority_level <= 3 or payload.document_type != "field_observation") and not tenant.is_demo_user(current_user):
        # One person reported an inspection, confirmed it at level 1 and so closed a compliance gap.
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You sent this yourself. Someone else has to confirm it at levels 1 to 3, or as more than a field observation.")
    if (ctx.get("limit") or payload.authority_level <= 3) and ctx.get("document_id") and not tenant.is_demo_user(current_user):
        # As for a change: nobody puts the limit of their own paper in force alone, nor makes an authority of what it says.
        own = await asyncio.to_thread(lambda: db.table("documents").select("document_id").eq("document_id", ctx.get("document_id"))
                                      .eq("ingested_by", current_user.get("user_id", "unknown")).limit(1).execute())
        if own.data:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You uploaded the document this comes from. Someone else has to confirm it.")
    document_id = ctx.get("document_id") or f"PROMOTED-{item_id}"
    # Repeating a promotion keeps its first time: the edge's id is made from it, so the edge is found, not doubled.
    now = as_utc(item["reviewed_at"]) if unfinished else datetime.now(UTC)
    now_iso = now.isoformat()
    graph = GraphService(driver)

    async def release_claim():
        # No fact stands, so the item goes back to the queue rather than reading promoted. Only this promotion's own
        # claim: a second try at this can come after somebody else has promoted the item.
        await undo(lambda: asyncio.to_thread(
            lambda: db.table("quarantine_items").update({
                "review_status": "pending", "reviewer_id": None, "reviewed_at": None,
            }).eq("item_id", item_id).eq("review_status", "promoted").eq("reviewed_at", now_iso).execute()
        ), item_id=item_id)

    async def refuse_replaced_source(*, written: bool) -> None:
        # A superseded source stays superseded: promoting its leftover item wrote an open, verified
        # edge citing it, and it counted as compliance evidence again.
        source = await asyncio.to_thread(
            lambda: db.table("documents").select("status").eq("document_id", document_id).execute()
        ) if ctx.get("document_id") else None
        if source and source.data and source.data[0].get("status") == "superseded":
            if written:
                await graph.close_validity_windows_for_document(document_id, datetime.now(UTC))
                await release_claim()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Its source document '{document_id}' has been superseded. Dispute the item instead.",
            )

    await refuse_replaced_source(written=bool(unfinished))  # the first try may have written the fact
    user_id = current_user.get("user_id", "unknown")
    if unfinished:
        # What was approved, and by whom, not what this request says: the button that finishes it knows neither.
        payload = PromoteQuarantineRequest(**ctx["promotion"]["request"])
        authority_level, approver = ctx["promotion"]["authority_level"], item["reviewer_id"]
    else:
        authority_level, approver = allowed_authority(current_user, payload.authority_level), user_id
    # Claim the item before writing the edge. The pending check above is a read, so two promotes,
    # or a promote racing a dispute, each wrote an edge; only the request whose update still finds
    # the item pending goes on.
    # The approved level is kept on the item: the copy in the search stores is not trusted for it.
    has_words = bool(field_notes.note_text(item))
    read = ctx
    if unfinished:  # of two people finishing it at once, one goes on
        ctx = changed(ctx, promotion={**ctx["promotion"], "tried_at": datetime.now(UTC).isoformat()})
        values = {"session_context": ctx}
    else:
        ctx = changed(ctx, promotion={
            "authority_level": authority_level, "searchable": False if has_words else None, "recorded": False,
            "request": payload.model_dump(exclude={"rev"}),
        })
        values = {"review_status": "promoted", "reviewer_id": approver, "reviewed_at": now_iso, "session_context": ctx}
    # `still`: an answer from the sender that lands now is not overwritten, and is not approved unread.
    claim = await asyncio.to_thread(
        lambda: still(db.table("quarantine_items").update(values)
                      .eq("item_id", item_id).eq("review_status", item["review_status"]), read).execute()
    )
    if not claim.data:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="This item changed or was reviewed by someone else first. Reload it.",
        )

    # A limit the pipeline was unsure of is promoted as that limit, with its value, whatever kind of link was asked for.
    limit = ctx.get("limit")
    relationship_type = limit["parameter"] if limit else payload.relationship_type
    try:
        if limit:
            edge_result = await graph.record_limit(
                asset_id, limit["parameter"], limit["value"], limit["quote"], restated=limit["restated"], document_id=document_id,
                valid_from=as_utc(limit["valid_from"]), authority_level=authority_level, confidence=1.0, verification_status="verified",
            )
            await graph.verify_limit(edge_result["edge_id"])  # a second reading may have stored it already, as unverified
        else:
            # Ensure Document node exists
            await graph.merge_document_node(document_id, {"authority_level": authority_level, "document_type": payload.document_type})
            edge_result = await graph.create_knowledge_edge(
                source_id=asset_id,
                source_label="Asset",
                target_id=document_id,
                target_label="Document",
                relationship_type=relationship_type,
                valid_from=now,
                authority_level=authority_level,
                document_id=document_id,
                confidence=1.0,  # human-verified
                verification_status="verified",
            )
    except Exception:
        if not unfinished:  # the first try may have written the edge: the item stays promoted, to be finished later
            await release_claim()
        raise
    if not edge_result.get("written", True):
        # MATCH found no asset node, so nothing was written; promoted would claim an edge that is not there.
        await release_claim()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Asset '{asset_id}' is not in the knowledge graph, so the item cannot be linked to it.",
        )
    await refuse_replaced_source(written=True)  # replaced while this was being written
    if limit and not limit["restated"] and not unfinished and edge_result["edge_id"] not in {f["edge_id"] for f in await graph.limits_in_force(asset_id)}:
        await release_claim()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="This value was replaced or marked wrong since. Dispute the item instead.",
        )

    logged = unfinished and (await asyncio.to_thread(
        lambda: db.table("audit_log").select("entity_id").eq("action", "quarantine_promoted").eq("entity_id", item_id).limit(1).execute()
    )).data
    if not logged:
        await asyncio.to_thread(lambda: db.table("audit_log").insert({
            "action": "quarantine_promoted",
            "entity_type": "quarantine_item",
            "entity_id": item_id,
            "performed_by": approver,
            "details": {
                "edge_id": edge_result["edge_id"],
                "asset_id": asset_id,
                "relationship_type": relationship_type,
                "authority_level": authority_level,
                "requested_authority_level": payload.authority_level,
                "notes": payload.notes,
                **({"finished_by": user_id} if unfinished else {}),
            },
        }).execute())
    conflicts = await raise_conflicts(db, graph, asset_id, edge_result["edge_id"], datetime.now(UTC)) if limit else []

    ctx = {**ctx, "promotion": {**ctx["promotion"], "recorded": True}}
    await asyncio.to_thread(
        lambda: db.table("quarantine_items").update({"session_context": ctx})
        .eq("item_id", item_id).eq("review_status", "promoted").execute()
    )

    # Feed validation corpus — every human promotion is a verified ground truth
    entity = ctx.get("entity") or {}
    entity_text = entity.get("text") or (item.get("content") or "")[:200]
    entity_type = entity.get("entity_type") or ""
    if entity_text and entity_type and tenant.feeds_statistics(current_user, asset_id):
        try:
            await asyncio.to_thread(
                lambda: db.table("validation_corpus").insert({
                    "document_id": document_id,
                    "entity_text": entity_text,
                    "entity_type": entity_type,
                    "span_start": entity.get("start"),
                    "span_end": entity.get("end"),
                    "authority": "human_promotion",
                    "promoted_by": current_user.get("user_id", "unknown"),
                }).execute()
            )
        except Exception as exc:
            log.warning("validation_corpus.insert_failed", item_id=item_id, error=str(exc))

    log.info("quarantine.promoted", item_id=item_id, asset_id=asset_id, edge_id=edge_result["edge_id"])
    # Last, and before the reply: the host freezes the process once the reply is sent.
    searchable = await make_searchable({**item, "review_status": "promoted", "session_context": ctx}) if has_words else None
    return {
        "status": "promoted",
        "item_id": item_id,
        "edge_id": edge_result["edge_id"],
        "authority_level": authority_level,
        "conflict_detected": bool(conflicts),
        "conflict_id": conflicts[0] if conflicts else None,
        "searchable": searchable,
    }


@router.post("/quarantine/{item_id}/dispute", summary="Dispute a quarantine item as incorrect")
async def dispute_quarantine_item(
    item_id: QuarantineItemIdDep,
    current_user: CurrentUserDep,
    db: DbDep,
    reason: dict = Body(...),
) -> dict:
    """Flags a quarantine item as disputed with a reason of at most 4,000 characters. Does not delete it."""
    if len(json.dumps(reason, default=str, ensure_ascii=False)) > 4000:
        # Stored whole in the audit row, which is permanent.
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Reason is too long.")
    await tenant.guard_row(db, current_user, "quarantine_items", item_id)
    result = await asyncio.to_thread(
        lambda: db.table("quarantine_items")
        .select("item_id, review_status, asset_id, session_context, input_type, submitted_by")
        .eq("item_id", item_id)
        .execute()
    )
    if not result.data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Quarantine item '{item_id}' not found")
    item = result.data[0]
    if item["review_status"] != "pending":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Item is already '{item['review_status']}', cannot dispute.",
        )
    _refuse_settled_elsewhere(item)

    now_iso = datetime.now(UTC).isoformat()
    # Conditional, like promote's claim: a dispute racing a promote must not overwrite it.
    claim = await asyncio.to_thread(
        lambda: db.table("quarantine_items").update({
            "review_status": "disputed",
            "reviewer_id": current_user.get("user_id", "unknown"),
            "reviewed_at": now_iso,
        }).eq("item_id", item_id).eq("review_status", "pending").execute()
    )
    if not claim.data:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Item was reviewed by someone else first.")
    # The reason was accepted and echoed back but never stored, so "kept for the record" kept no why.
    await asyncio.to_thread(
        lambda: db.table("audit_log").insert({
            "action": "quarantine_disputed",
            "entity_type": "quarantine_item",
            "entity_id": item_id,
            "performed_by": current_user.get("user_id", "unknown"),
            "details": {"reason": (reason or {}).get("reason"), "asset_id": item.get("asset_id")},
        }).execute()
    )

    # Circuit breaker: record quarantine rejection override
    from api.services.circuit_breaker import CircuitBreakerService
    cb = CircuitBreakerService(db)
    asset_class = "unknown"
    q_asset_id = item.get("asset_id")
    if q_asset_id:
        asset_row = await asyncio.to_thread(
            lambda: db.table("assets").select("equipment_class").eq("asset_id", q_asset_id).execute()
        )
        if asset_row.data:
            asset_class = asset_row.data[0].get("equipment_class") or "unknown"
    doc_id = (item.get("session_context") or {}).get("document_id")
    if tenant.feeds_statistics(current_user, q_asset_id):
        await cb.record_override(asset_class, doc_id, "quarantine_rejection")

    log.info("quarantine.disputed", item_id=item_id, user=current_user.get("user_id"))
    return {"status": "disputed", "item_id": item_id, "reason": reason}


@router.post("/quarantine/{item_id}/settle-recheck", summary="Settle a brief that was reported as incorrect")
async def settle_brief_recheck(
    item_id: QuarantineItemIdDep,
    payload: SettleRecheckRequest,
    db: DbDep,
    driver: Neo4jDep,
    current_user: dict = Depends(require_role("reliability", "admin")),
) -> dict:
    """The reviewer's answer. Naming a cited document as wrong marks the facts it states about the brief's
    assets as disputed, so they no longer count as verified; naming none records that the brief was right.

    Whoever reported the brief cannot be the one who settles it (403), except in the demo login. A limit the document
    sets stays in force, counted in `limits_kept`: it changes by replacing the document, which takes a second person."""
    await tenant.guard_row(db, current_user, "quarantine_items", item_id)
    found = await asyncio.to_thread(
        lambda: db.table("quarantine_items").select("item_id, review_status, session_context").eq("item_id", item_id).execute()
    )
    if not found.data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Quarantine item '{item_id}' not found")
    item = found.data[0]
    if not is_recheck(item):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This item is not a brief recheck.")
    if item["review_status"] != "pending":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"Item is already '{item['review_status']}'.")
    refuse_unseen(item.get("session_context"), payload.rev)
    user_id = current_user.get("user_id", "unknown")
    if not tenant.is_demo_user(current_user) and {r.get("by") for r in item["session_context"].get("reports") or []} == {user_id}:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You reported this brief, so someone else has to settle it.")
    return await settle_recheck(
        db, GraphService(driver), item, payload.wrong_document_ids, user_id, payload.note
    )


@router.post("/quarantine/{item_id}/request-info", summary="Ask the person who sent an item for more information")
async def request_quarantine_info(
    item_id: QuarantineItemIdDep,
    payload: RequestQuarantineInfoRequest,
    current_user: CurrentUserDep,
    db: DbDep,
) -> dict:
    """Asks the person who sent an item for more information. The item stays `pending`. The question waits on
    their Briefs page (`GET /elicitation/waiting`), and their answer comes back onto the item.
    """
    await tenant.guard_row(db, current_user, "quarantine_items", item_id)
    result = await asyncio.to_thread(
        lambda: db.table("quarantine_items")
        .select("item_id, review_status, asset_id, work_order_id, input_type, submitted_by, session_context")
        .eq("item_id", item_id)
        .execute()
    )
    if not result.data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Quarantine item '{item_id}' not found")

    item = result.data[0]
    if item["review_status"] != "pending":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Item is already '{item['review_status']}', cannot request more information.",
        )
    sender = item.get("submitted_by") or ""
    if sender == tenant.PIPELINE_SUBMITTER or sender.startswith("service-"):  # the pipeline, or a plant system's connector
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="No person sent this item, so there is nobody to ask.",
        )
    await ask_submitter(db, item, current_user.get("user_id", "unknown"), payload.note)
    await asyncio.to_thread(
        lambda: db.table("audit_log").insert({
            "action": "quarantine_info_requested",
            "entity_type": "quarantine_item",
            "entity_id": item_id,
            "performed_by": current_user.get("user_id", "unknown"),
            "details": {
                "note": payload.note,
                "asset_id": item.get("asset_id"),
                "work_order_id": item.get("work_order_id"),
                "input_type": item.get("input_type"),
            },
        }).execute()
    )
    log.info("quarantine.info_requested", item_id=item_id, user=current_user.get("user_id"))
    return {"status": "requested", "item_id": item_id}


# =============================================================================
# SLA Report
# =============================================================================

@router.get("/sla-report", summary="SLA escalation report for conflicts and quarantine items")
async def get_sla_report(
    current_user: CurrentUserDep,
    db: DbDep,
) -> dict:
    """
    Counts overdue conflicts and quarantine items. A pure read: escalation itself runs on a
    15-minute schedule (`workers.sla_escalation`), never on a GET.
    """
    now = datetime.now(UTC).isoformat()

    # The same filters as the conflict and quarantine lists, so this report, the hub's Overdue tile and
    # each list's overdue view count the same rows: no provenance edges, no test assets, no e2e items.
    pinned = site_scope(current_user, None)
    late_conflicts = tenant.pin_records(
        tenant.scope(
            real_assets(
                db.table("knowledge_conflicts")
                .select("conflict_id, track, asset_id, parameter, sla_deadline, escalated_at, status", count="exact")
                .order("sla_deadline")  # most overdue first, so a capped list keeps the oldest items
                .lt("sla_deadline", now)
                .neq("status", "resolved")
                .not_.in_("parameter", sorted(GraphService.NON_ASSERTING_RELATIONSHIPS)),
                "asset_id",
            ),
            current_user, "asset_id", nullable=True,
        ),
        current_user, pinned, "knowledge_conflicts",
    )
    late_items = tenant.pin_records(
        tenant.scope(
            db.table("quarantine_items")
            .select("item_id, asset_id, input_type, content, submitted_by, sla_due_at, escalated_at", count="exact")
            .order("sla_due_at")
            .lt("sla_due_at", now)
            .eq("review_status", "pending")
            # The P&ID manifest bookkeeping row, hidden from the quarantine list the same way.
            .not_.like("content", "PID_TOPOLOGY_MANIFEST:*")
            .not_.like("content", TEST_QUARANTINE_CONTENT),
            current_user, "asset_id", nullable=True,
        ),
        current_user, pinned, "quarantine_items",
    )
    overdue_conflicts, overdue_quarantine = await asyncio.gather(
        asyncio.to_thread(late_conflicts.execute), asyncio.to_thread(late_items.execute),
    )

    return {
        "checked_at": now,
        # How many of the overdue items have been escalated so far (by the scheduled task).
        "escalated": {
            "conflicts": sum(1 for c in overdue_conflicts.data or [] if c.get("escalated_at")),
            "quarantine_items": sum(1 for q in overdue_quarantine.data or [] if q.get("escalated_at")),
        },
        "overdue_conflicts": overdue_conflicts.data or [],
        "overdue_conflicts_total": overdue_conflicts.count or 0,
        "overdue_quarantine_items": overdue_quarantine.data or [],
        "overdue_quarantine_total": overdue_quarantine.count or 0,
    }


# =============================================================================
# Circuit Breaker (SPC — Layer 7)
# =============================================================================

@router.get("/circuit-breaker", summary="SPC circuit breaker status per asset class")
async def get_circuit_breaker_status(
    current_user: CurrentUserDep,
    db: DbDep,
) -> dict:
    """
    Returns the current Z-score and halted status for every asset class with reviewer corrections
    in the last 28 days. A halted class keeps new documents out of the graph (they still enter the
    vault) until its correction rate falls back; the halt lifts on its own.
    """
    from api.services.circuit_breaker import CircuitBreakerService
    cb = CircuitBreakerService(db)
    states = await cb.get_all_states()
    return {
        "states": states,
        "halted_count": sum(1 for s in states if s["halted"]),
    }


# =============================================================================
# MoC (Management of Change)
# =============================================================================

@router.get("/moc", summary="List MoC items")
async def list_moc(
    current_user: CurrentUserDep,
    db: DbDep,
    driver: Neo4jDep,
    moc_status: str | None = Query(None, alias="status", description="draft, pending_approval, approved, rejected"),
) -> dict:
    """Returns Management of Change items, optionally filtered by status."""
    query = db.table("moc_items").select(
        "moc_id, conflict_id, asset_id, description, status, approved_by, approved_at, created_at, conflicting_sources",
        count="exact",
    )
    query = tenant.scope(query, current_user, "asset_id", nullable=True)
    query = tenant.pin_records(query, current_user, site_scope(current_user, None), "moc_items")
    if moc_status:
        query = query.eq("status", moc_status)
    result = await asyncio.to_thread(
        lambda: query.order("created_at", desc=True).limit(100).execute()
    )
    rows = result.data or []
    conflict_ids = sorted({str(r["conflict_id"]) for r in rows if r.get("conflict_id")})
    conflicts = {}
    if conflict_ids:
        found = await asyncio.to_thread(
            lambda: db.table("knowledge_conflicts").select("conflict_id, parameter, source_a, source_b")
            .in_("conflict_id", conflict_ids).execute()
        )
        conflicts = {str(c["conflict_id"]): c for c in found.data or []}
    # The count is the same traversal the detail page and its panel show, so the three never disagree.
    # It used to be the stored draft list here, the larger of that and a traversal of the other source
    # on the detail header, and a third figure in the panel.
    graph = GraphService(driver)
    docs = [_moc_blast_document(r, conflicts.get(str(r.get("conflict_id")))) for r in rows]
    counts = await asyncio.gather(*(_blast_count(graph, d) for d in docs))
    items = []
    for row, count in zip(rows, counts, strict=True):
        conflict = conflicts.get(str(row.get("conflict_id"))) or {}
        row.pop("conflicting_sources", None)
        items.append({
            **row,
            "parameter": conflict.get("parameter") or None,
            "source_a": conflict.get("source_a") or None,
            "source_b": conflict.get("source_b") or None,
            "blast_radius_count": count,
        })
    return {"items": items, "total": result.count or 0}


def _moc_blast_document(moc: dict, conflict: dict | None) -> str | None:
    """The document an approval retires: the conflict's source A (`_resolve_moc_conflict` closes its
    edge), or the old document of a supersession MoC. Its blast radius is what the sign-off affects."""
    doc = ((conflict or {}).get("source_a") or {}).get("document_id")
    if doc:
        return doc
    swap = _supersession(moc)
    return swap["old"] if swap else None


def _supersession(moc: dict) -> dict | None:
    """`{"old", "new"}` for a MoC that `POST /documents/{id}/supersede` opened, else None."""
    sources = moc.get("conflicting_sources") or []
    first = sources[0] if isinstance(sources, list) and sources else None
    return first if isinstance(first, dict) and first.get("old") and first.get("new") else None


async def _blast_count(graph: GraphService, document_id: str | None) -> int:
    if not document_id:
        return 0
    try:
        return (await graph.get_blast_radius(document_id)).get("affected_count", 0)
    except Exception:  # noqa: BLE001 — a count is enrichment; the MoC row still lists
        log.warning("moc.blast_radius_failed", document_id=document_id)
        return 0


async def _resolve_moc_conflict(db, driver, moc: dict, approved_by: str, now: datetime, now_iso: str) -> None:
    """Close the superseded edge's validity window and mark the linked conflict resolved.

    Shared by the MoC webhook and the in-app approve endpoint so the graph mutation
    (close old edge → resolve conflict) lives in exactly one place. No-ops when the MoC
    has no linked conflict or the conflict/edge can't be found.

    The approver's name goes on the MoC before anything else, while it is still undecided. From then on it cannot be
    rejected (`_decide_moc`), only finished: a rejection arriving at the same moment was recorded, and the old value closed.
    """
    conflict_id, conflict = moc.get("conflict_id"), await _conflict_of(db, moc)
    if not conflict:
        return
    old_edge_id = (conflict.get("source_a") or {}).get("edge_id")
    new_document = (conflict.get("source_b") or {}).get("document_id")
    graph = GraphService(driver)
    change = conflict.get("source_b") or {}
    sets_value = bool(change.get("edge_id") and change.get("value"))
    # The document may have been issued again since, saying the same.
    accepted = await holding(graph, conflict["asset_id"], change, conflict["parameter"]) if sets_value else None
    if (
        old_edge_id and new_document and conflict.get("status") != "resolved" and not accepted
        and await graph.is_fact_disputed(new_document, conflict.get("asset_id"), conflict.get("parameter"))
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"A reviewer has marked what {new_document} says as wrong since. Reject this change instead.",
        )
    if sets_value and not accepted and conflict.get("status") != "resolved":
        # Closing the old value for one that was withdrawn would leave the equipment with no limit at all.
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"{new_document} no longer sets {change['value']}. Reject this change instead.",
        )
    if moc.get("approved_by") not in (None, approved_by) and moc.get("approved_at") and now - as_utc(moc["approved_at"]) < _PROMOTION_RUNS_FOR:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Someone else is approving this change right now. Reload it in a minute.")
    begun = {"approved_by": approved_by, "approved_at": now_iso}

    def begin():
        query = db.table("moc_items").update(begun).eq("moc_id", moc["moc_id"]).eq("status", moc["status"])
        # Of two people approving at once one goes on, or the conflict and its change would each name another of them.
        return (query.eq("approved_by", moc["approved_by"]) if moc.get("approved_by") else query.is_("approved_by", "null")).execute()

    claim = await asyncio.to_thread(begin)
    if not claim.data:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This MoC was decided by someone else first. Reload it.")

    def decide(limits: list[dict]) -> dict[str, list] | None:
        keep = setting(limits, change, conflict["parameter"]) if sets_value else None
        if sets_value and not keep:
            return None
        return {"close": closing(limits, conflict["source_a"], change, conflict["parameter"]) if old_edge_id else [], "confirm": [keep["edge_id"]] if keep else []}

    # Before the conflict is marked: when the new value was replaced a moment ago, nothing is closed and the change waits again.
    if await graph.settle_limits(conflict.get("asset_id"), now, decide, by=approved_by, why=str(conflict_id)) is None and conflict.get("status") != "resolved":
        await undo(lambda: asyncio.to_thread(
            lambda: db.table("moc_items").update({"approved_by": None, "approved_at": None})
            .eq("moc_id", moc["moc_id"]).eq("status", moc["status"]).eq("approved_by", approved_by).execute()
        ), moc_id=moc["moc_id"])
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=f"{new_document} no longer sets {change['value']}. Reject this change instead.",
        )
    moc.update(begun)  # what `_record_decision` puts back if the last step fails
    await asyncio.to_thread(
        lambda: db.table("knowledge_conflicts").update({
            "status": "resolved",
            "resolved_by": approved_by,
            "resolved_at": now_iso,
        }).eq("conflict_id", str(conflict_id)).execute()
    )
    if sets_value and (accepted := await holding(graph, conflict["asset_id"], change, conflict["parameter"])):
        # A narrower limit ("cylinder discharge temperature") can still give the old value: that needs its own decision.
        await raise_conflicts(db, graph, conflict["asset_id"], accepted["edge_id"], now, settled=str(conflict_id))


async def _reopen_moc_conflict(db, moc: dict) -> None:
    """A rejected change leaves its conflict undecided, so it goes back to open. It used to stay
    "pending MoC" on a MoC nobody could decide again. Shared by the webhook and the in-app reject.
    An undecided MoC with an approver's name on it is an approval that has begun: it can only be finished."""
    conflict_id = moc.get("conflict_id")
    if not conflict_id:
        return
    if moc.get("approved_by"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="This change is already being approved. Approve it again to finish.",
        )
    await asyncio.to_thread(
        lambda: db.table("knowledge_conflicts").update({"status": "open"})
        .eq("conflict_id", str(conflict_id)).eq("status", "pending_moc").execute()
    )


async def _record_decision(db, moc: dict, values: dict, audit: dict) -> None:
    """The decision and its audit row together. The reason is kept only in that row, so when it cannot be written
    the MoC goes back to being undecided and the person can send the same decision again."""
    await _decide_moc(db, moc, values)
    try:
        await asyncio.to_thread(lambda: db.table("audit_log").insert(audit).execute())
    except Exception:
        await undo(lambda: asyncio.to_thread(
            lambda: db.table("moc_items").update({k: moc.get(k) for k in values})
            .eq("moc_id", moc["moc_id"]).eq("status", values["status"]).execute()
        ), moc_id=moc["moc_id"])
        raise


# A decided MoC stays decided: a rejection by the plant's MoC system cannot be approved in-app.
MOC_FINAL_STATES = ("approved", "rejected")


async def _decide_moc(db, moc: dict, values: dict) -> None:
    """Record the decision only if the MoC still has the status it was read with. An in-app approval and
    the plant system's rejection arriving together each passed the final-state check, and the later one
    overwrote a decision already made."""
    def decide():
        query = db.table("moc_items").update(values).eq("moc_id", moc["moc_id"]).eq("status", moc["status"])
        if values["status"] == "rejected":  # not over an approval that has begun (`_resolve_moc_conflict`)
            query = query.is_("approved_by", "null")
        return query.execute()

    done = await asyncio.to_thread(decide)
    if not done.data:
        log.error("moc.decided_concurrently", moc_id=moc["moc_id"], attempted=values["status"])
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This MoC was decided by someone else first. Reload it.")


# A signed request older (or newer) than this is rejected, so a captured body cannot be replayed
# later. Five minutes covers ordinary clock skew between the plant's MoC system and this API.
MOC_WEBHOOK_MAX_SKEW_SECONDS = 300


def verify_moc_webhook(
    secret: str | None, raw_body: bytes, signature: str | None, timestamp: str | None,
    *, dev_unsigned_ok: bool, now: float | None = None,
) -> None:
    """Raise 401/503 unless the request is a fresh, correctly signed MoC webhook.

    The signature is HMAC-SHA256 over `"{timestamp}." + raw request bytes`, hex, in
    `X-Webhook-Signature`, with the unix-seconds `timestamp` in `X-Webhook-Timestamp`. It covers the
    bytes exactly as received: re-serialising the parsed JSON (the old check) meant the sender and
    this server had to agree on key order and spacing, and the timestamp was not covered at all.

    Fails closed. With no secret configured the only unsigned path is `dev_unsigned_ok`, which the
    caller derives from `Settings.dev_bypass_allowed` (APP_ENV=development and APP_DEBUG). Anywhere
    auth is enforced a missing secret is a 503, never a skipped check.
    """
    if not secret:
        if dev_unsigned_ok:
            log.warning("moc.webhook_unsigned_dev")
            return
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="MoC webhook is not configured (MOC_WEBHOOK_SECRET).",
        )
    if not signature or not timestamp:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing X-Webhook-Signature or X-Webhook-Timestamp header",
        )
    try:
        sent_at = float(timestamp)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid webhook timestamp") from None
    # `nan` parses as a float and every comparison with it is False, so it slipped past the skew check
    # and a signed body could be replayed forever.
    if not math.isfinite(sent_at):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid webhook timestamp")
    if abs((time.time() if now is None else now) - sent_at) > MOC_WEBHOOK_MAX_SKEW_SECONDS:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Stale webhook timestamp")
    expected = hmac.new(
        secret.encode(), timestamp.encode() + b"." + raw_body, hashlib.sha256
    ).hexdigest()  # hmac.new is the stdlib constructor alias
    # Bytes, not str: compare_digest raises TypeError on a non-ASCII str, which surfaced as a 500.
    if not hmac.compare_digest(expected.encode(), signature.encode("utf-8", "replace")):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid webhook signature")


@router.post("/moc/webhook", summary="Receive MoC resolution webhook from plant MoC system")
async def receive_moc_webhook(
    request: Request,
    db: DbDep,
    driver: Neo4jDep,
    settings: SettingsDep,
    x_webhook_signature: str | None = Header(None),
    x_webhook_timestamp: str | None = Header(None),
) -> dict:
    """
    Receives MoC resolution from the plant's EAM/SAP MoC system.
    On approval: closes old validity window, promotes new fact to canonical, clears conflict.
    On rejection: logs outcome and the optional `reason`, puts the conflict back to open.

    Authenticated by HMAC (`verify_moc_webhook`), not by a user token, and exempt from OPA for that
    reason. `approved_by` is only trustworthy because the body is signed, so the signature cannot
    be optional anywhere auth is enforced.
    """
    raw_body = await request.body()
    verify_moc_webhook(
        settings.MOC_WEBHOOK_SECRET, raw_body, x_webhook_signature, x_webhook_timestamp,
        dev_unsigned_ok=settings.dev_bypass_allowed,
    )
    try:
        payload = json.loads(raw_body)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Body must be a JSON object") from None
    if not isinstance(payload, dict):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Body must be a JSON object")
    refuse_unstorable(payload)  # whatever content type it was sent with

    moc_id = payload.get("moc_id")
    resolution_status = payload.get("status")  # "approved" or "rejected"
    approved_by = payload.get("approved_by", "webhook")
    reason = str(payload.get("reason") or "")[:2000] or None

    if not isinstance(moc_id, str) or not moc_id or resolution_status not in ("approved", "rejected"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Payload must include moc_id and status (approved|rejected)")
    if not isinstance(approved_by, str) or not 0 < len(approved_by.strip()) <= 200:
        # Without a name on it a begun approval could be rejected, with the old value already closed.
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="approved_by must name who decided, in at most 200 characters")

    moc_result = await asyncio.to_thread(
        lambda: db.table("moc_items").select("*").eq("moc_id", moc_id).execute()
    )
    if not moc_result.data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"MoC '{moc_id}' not found")

    moc = moc_result.data[0]
    if moc.get("status") in MOC_FINAL_STATES:
        # Final, like the in-app approve route: also stops an in-window replay of a captured body
        # from flipping a decided MoC the other way.
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"MoC already {moc['status']}.")
    conflict_id = moc.get("conflict_id")
    now = datetime.now(UTC)
    now_iso = now.isoformat()
    if await (_own_change if resolution_status == "approved" else _own_old_value)(db, GraphService(driver), moc, approved_by):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="approved_by asked for this change or brought in one of its values, so someone else has to decide it.",
        )

    if resolution_status == "approved" and conflict_id:
        # Close the superseded edge and resolve the conflict (shared with in-app approve), before
        # the status: a failure here leaves the MoC undecided, so the plant's retry completes it.
        await _resolve_moc_conflict(db, driver, moc, approved_by, now, now_iso)
    elif resolution_status == "rejected":
        await _reopen_moc_conflict(db, moc)

    await _record_decision(db, moc, {
        "status": resolution_status,
        "approved_by": approved_by if resolution_status == "approved" else None,
        "approved_at": now_iso if resolution_status == "approved" else None,
        "webhook_received_at": now_iso,
    }, {
        "action": "moc_webhook_received",
        "entity_type": "moc_item",
        "entity_id": moc_id,
        "performed_by": approved_by,
        "details": {
            "resolution_status": resolution_status, "reason": reason,
            "conflict_id": str(conflict_id) if conflict_id else None,
        },
    })

    log.info("moc.webhook_received", moc_id=moc_id, status=resolution_status)
    return {"status": "received", "moc_id": moc_id, "resolution": resolution_status}


@router.get("/moc/{moc_id}", summary="Get MoC item detail with conflicting sources")
async def get_moc_item(
    moc_id: str,
    current_user: CurrentUserDep,
    db: DbDep,
    driver: Neo4jDep,
    es: ElasticsearchDep,
    settings: SettingsDep,
) -> dict:
    """Return one MoC item enriched with the conflicting sources + blast-radius count from
    its linked knowledge_conflicts row. The moc_items table stores only the linkage; the
    parameter/source_a/source_b live on the conflict, so the detail view joins them here.
    """
    moc_result = await asyncio.to_thread(
        lambda: db.table("moc_items").select("*").eq("moc_id", moc_id).execute()
    )
    if not moc_result.data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"MoC '{moc_id}' not found")
    moc = moc_result.data[0]

    parameter: str = ""
    source_a: dict = {}
    source_b: dict = {}
    authority_a = authority_b = None
    conflict: dict | None = None
    conflict_id = moc.get("conflict_id")
    if conflict_id:
        conflict_result = await asyncio.to_thread(
            lambda: db.table("knowledge_conflicts")
            .select("conflict_id, asset_id, track, parameter, source_a, source_b, authority_a, authority_b, status")
            .eq("conflict_id", str(conflict_id)).execute()
        )
        if conflict_result.data:
            conflict = conflict_result.data[0]
            parameter = conflict.get("parameter") or ""
            source_a = conflict.get("source_a") or {}
            source_b = conflict.get("source_b") or {}
            authority_a, authority_b = conflict.get("authority_a"), conflict.get("authority_b")

    # A supersession MoC (the authority 1 to 3 gate) has no conflict: it swaps two documents, and the
    # engineer signing it off saw two empty source cards.
    swap = _supersession(moc)
    if swap and not (source_a or source_b):
        source_a, source_b = {"document_id": swap["old"]}, {"document_id": swap["new"]}

    blast_document_id = _moc_blast_document(moc, conflict)
    blast_count = await _blast_count(GraphService(driver), blast_document_id)

    # Name the documents: the sign-off panel showed bare ids an engineer cannot read.
    ids = [s.get("document_id") for s in (source_a, source_b) if s.get("document_id")]
    rows = {r["document_id"]: r for r in await document_rows(db, ids, "document_id, file_name, authority_level")} if ids else {}
    for s in (source_a, source_b):
        row = rows.get(s.get("document_id")) or {}
        if row.get("file_name") and not s.get("file_name"):
            s["file_name"] = row["file_name"]
        if swap and s.get("authority_level") is None and row.get("authority_level") is not None:
            s["authority_level"] = row["authority_level"]
    if swap:
        authority_a, authority_b = source_a.get("authority_level"), source_b.get("authority_level")

    return {
        "moc_id": moc["moc_id"],
        "asset_id": moc.get("asset_id"),
        "conflict_id": str(conflict_id) if conflict_id else None,
        "kind": "supersession" if swap else "conflict" if conflict else "change",
        "parameter": parameter,
        "source_a": source_a,
        "source_b": source_b,
        "authority_a": authority_a,
        "authority_b": authority_b,
        "blast_document_id": blast_document_id,
        "blast_radius_count": blast_count,
        "still_stated": await still_stated(db, GraphService(driver), SearchEngineService(es, settings), conflict) if conflict else None,
        "status": moc.get("status"),
        "created_at": moc.get("created_at"),
        "draft_content": moc.get("description"),
        "draft": moc.get("draft"),
        "draft_generated_at": moc.get("draft_generated_at"),
        "requested_by_me": (
            moc.get("status") not in MOC_FINAL_STATES
            and (await _requested_change(db, moc, current_user.get("user_id", "unknown"))
                 or await brought_in(db, GraphService(driver), conflict or {}, "source_b", current_user.get("user_id", "unknown")))
        ),
        "decision": await _moc_decision(db, moc_id) if moc.get("status") in MOC_FINAL_STATES else None,
    }


async def _moc_decision(db, moc_id: str) -> dict | None:
    """Who decided a MoC, when and why, from the audit log: the table has no column for a reason."""
    found = await asyncio.to_thread(
        lambda: db.table("audit_log").select("action, performed_by, details, timestamp")
        .eq("entity_type", "moc_item").eq("entity_id", moc_id)
        .in_("action", ["moc_approved", "moc_rejected", "moc_webhook_received"])
        .order("timestamp", desc=True).limit(1).execute()
    )
    if not found.data:
        return None
    row = found.data[0]
    details = row.get("details") or {}
    names = await display_names(db, [row.get("performed_by")])
    return {
        "by": readable_signer(names, row.get("performed_by")),
        "at": row.get("timestamp"),
        "reason": details.get("reason") or details.get("note"),
        "withdrawn": bool(details.get("withdrawn")),
    }


# Where the audit log says who asked for a change: the action, the detail that names it, and the MoC's column for that.
_MOC_REQUESTS = (
    ("document_supersede_requested", "moc_id", "moc_id"),
    ("document_superseded", "moc_created", "moc_id"),
    ("deviation_flag_resolved", "moc_id", "moc_id"),
    ("quarantine_promoted", "conflict_id", "conflict_id"),
)


async def _requested_change(db, moc: dict, user_id: str) -> bool:
    """Whether this person asked for the change the MoC covers, or promoted the source behind it."""
    def lookup() -> bool:
        return any(
            db.table("audit_log").select("performed_by").eq("action", action).eq("performed_by", user_id)
            .eq(f"details->>{key}", str(moc[column])).limit(1).execute().data
            for action, key, column in _MOC_REQUESTS if moc.get(column)
        )

    return await asyncio.to_thread(lookup)


async def _own_change(db, graph: GraphService, moc: dict, user_id: str) -> bool:
    """Whether this person asked for the change, or brought in what it would put in force."""
    if await _requested_change(db, moc, user_id):
        return True
    if swap := _supersession(moc):
        uploaded = await asyncio.to_thread(
            lambda: db.table("documents").select("document_id").eq("document_id", swap["new"]).eq("ingested_by", user_id).limit(1).execute()
        )
        return bool(uploaded.data) or await brought_in_version(db, graph, swap["new"], swap["old"], user_id)
    return await brought_in(db, graph, await _conflict_of(db, moc), "source_b", user_id)


async def _own_old_value(db, graph: GraphService, moc: dict, user_id: str) -> bool:
    """Whether refusing the change would keep a value this person brought in."""
    if swap := _supersession(moc):
        # Whoever asked for the replacement may think better of it.
        return not await _requested_change(db, moc, user_id) and await brought_in_version(db, graph, swap["old"], swap["new"], user_id)
    return await brought_in(db, graph, await _conflict_of(db, moc), "source_a", user_id)


async def _conflict_of(db, moc: dict) -> dict:
    """The conflict a MoC decides, or {} when it has none."""
    if not moc.get("conflict_id"):
        return {}
    found = await asyncio.to_thread(lambda: db.table("knowledge_conflicts").select("*").eq("conflict_id", str(moc["conflict_id"])).execute())
    return found.data[0] if found.data else {}


@router.post("/moc/{moc_id}/approve", summary="Approve a MoC in-app (engineer/admin sign-off)")
async def approve_moc_item(
    moc_id: str,
    db: DbDep,
    driver: Neo4jDep,
    current_user: dict = Depends(require_role("engineer", "admin")),
    payload: dict = Body(default={}),
) -> dict:
    """In-app MoC sign-off — engineer/admin authority. Marks the
    MoC approved, closes the superseded edge's validity window, and resolves the linked
    engineering-track conflict. Same effect as an approved MoC webhook, human-initiated.
    The person who asked for the change, or uploaded or promoted any document that sets its value, cannot approve it
    (403), except in the demo login.
    """
    approver = current_user.get("user_id", "unknown")
    note = (payload or {}).get("note")
    if len(json.dumps(note, default=str, ensure_ascii=False)) > 4000:
        # Stored whole in the audit row, which is permanent.
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Note is too long.")
    await tenant.guard_row(db, current_user, "moc_items", moc_id)

    moc_result = await asyncio.to_thread(
        lambda: db.table("moc_items").select("*").eq("moc_id", moc_id).execute()
    )
    if not moc_result.data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"MoC '{moc_id}' not found")
    moc = moc_result.data[0]
    if moc.get("status") in MOC_FINAL_STATES:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"MoC already {moc['status']}.")
    # The demo is one shared login on showcase records, so a visitor may walk both steps.
    if not tenant.is_demo_user(current_user) and await _own_change(db, GraphService(driver), moc, approver):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You asked for this change or brought in its value, so someone else has to approve it.",
        )

    now = datetime.now(UTC)
    now_iso = now.isoformat()
    # Effects first, status last: approved first left a MoC whose edge never closed and whose
    # retry was refused as "already approved". Both effects are safe to repeat.
    await _resolve_moc_conflict(db, driver, moc, approver, now, now_iso)
    await _record_decision(db, moc, {"status": "approved", "approved_by": approver, "approved_at": now_iso}, {
        "action": "moc_approved",
        "entity_type": "moc_item",
        "entity_id": moc_id,
        "performed_by": approver,
        "details": {"note": note, "conflict_id": str(moc.get("conflict_id")) if moc.get("conflict_id") else None},
    })
    log.info("moc.approved", moc_id=moc_id, approver=approver)
    return {"status": "approved", "moc_id": moc_id}


@router.post("/moc/{moc_id}/reject", summary="Reject a MoC in-app, or withdraw your own")
async def reject_moc_item(
    moc_id: str,
    db: DbDep,
    payload: RejectMocRequest,
    current_user: dict = Depends(require_role("engineer", "reliability", "admin")),
    driver: Neo4jDep = None,
) -> dict:
    """Refuse a change, with a reason: the old value stands. Same effect as a rejection from the plant's
    MoC system: the MoC is final, and its conflict goes back to open so it can be closed.

    The person who asked for the change may withdraw it, unlike approving it: a refusal makes nothing
    canonical, so it needs no second person. Whoever brought in the older value cannot refuse the change that would
    replace it (403), except in the demo login. A reliability engineer may only withdraw their own (approving
    and rejecting other people's changes needs engineer or admin).
    """
    user_id = current_user.get("user_id", "unknown")
    await tenant.guard_row(db, current_user, "moc_items", moc_id)
    moc_result = await asyncio.to_thread(
        lambda: db.table("moc_items").select("moc_id, status, conflict_id, approved_by, conflicting_sources").eq("moc_id", moc_id).execute()
    )
    if not moc_result.data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"MoC '{moc_id}' not found")
    moc = moc_result.data[0]
    if moc.get("status") in MOC_FINAL_STATES:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"MoC already {moc['status']}.")
    graph, conflict = GraphService(driver), await _conflict_of(db, moc)
    # Only whoever brought in the paper the change names may withdraw it; repeating its value later gives no such right.
    withdrawn = await _requested_change(db, moc, user_id) or await brought_in(db, graph, conflict, "source_b", user_id, itself=True)
    if not withdrawn and not tenant.has_role(current_user, "engineer", "admin"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Rejecting someone else's change needs the engineer or admin role.",
        )
    # Also when they could withdraw it: a second paper with the new value must not open a way to keep the old one.
    if not tenant.is_demo_user(current_user) and await _own_old_value(db, graph, moc, user_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This change would replace a value you brought in, so someone else has to reject it.",
        )

    # The conflict first, like an approval: a failure leaves the MoC undecided and the retry completes it.
    await _reopen_moc_conflict(db, moc)
    await _record_decision(db, moc, {"status": "rejected"}, {
        "action": "moc_rejected",
        "entity_type": "moc_item",
        "entity_id": moc_id,
        "performed_by": user_id,
        "details": {
            "reason": payload.reason, "withdrawn": withdrawn,
            "conflict_id": str(moc["conflict_id"]) if moc.get("conflict_id") else None,
        },
    })
    log.info("moc.rejected", moc_id=moc_id, rejected_by=user_id, withdrawn=withdrawn)
    return {"status": "rejected", "moc_id": moc_id}


@router.post("/moc/{moc_id}/draft", dependencies=[Depends(demo_llm_budget)], summary="Draft the document changes for a MoC")
async def draft_moc(
    moc_id: str,
    db: DbDep,
    qdrant: QdrantDep,
    settings: SettingsDep,
    driver: Neo4jDep,
    es: ElasticsearchDep,
    current_user: dict = Depends(require_role("engineer", "reliability", "admin")),
) -> dict:
    """Draft the cited redline an engineer reviews before approving: for each affected document, where it
    states the old value, the current and proposed wording, and the reason, citing the MoC's own sources
    (`services/moc_draft.py`). Stored on the MoC (`draft`), replaced by a later draft, never applied to a
    document. An approved or rejected MoC is closed, so it is not drafted.
    """
    await tenant.guard_row(db, current_user, "moc_items", moc_id)
    moc_result = await asyncio.to_thread(lambda: db.table("moc_items").select("*").eq("moc_id", moc_id).execute())
    if not moc_result.data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"MoC '{moc_id}' not found")
    moc = moc_result.data[0]
    if moc.get("status") in ("approved", "rejected"):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"MoC is {moc['status']}; there is nothing to draft.")

    vector_store = VectorStoreService(qdrant, settings, include_demo=tenant.sees_showcase(current_user))
    conflict = await _conflict_of(db, moc)
    stated = await still_stated(db, GraphService(driver), SearchEngineService(es, settings), conflict) if conflict else None
    stating = {d["document_id"]: d["quote"] for d in (stated or {}).get("documents") or []}
    draft = await draft_moc_change(moc, stating, llm=LLMService(settings), vector_store=vector_store, db=db, settings=settings)
    if draft is None:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="No usable draft came back. Try again.")

    user_id = current_user.get("user_id", "unknown")
    now_iso = datetime.now(UTC).isoformat()
    try:
        await asyncio.to_thread(
            lambda: db.table("moc_items").update(
                {"draft": draft, "draft_generated_at": now_iso, "draft_generated_by": user_id}
            ).eq("moc_id", moc_id).execute()
        )
    except Exception as exc:  # noqa: BLE001
        log.error("moc.draft_store_failed", moc_id=moc_id, error=str(exc)[:200])
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail="The draft could not be saved. Try again.") from exc
    await asyncio.to_thread(
        lambda: db.table("audit_log").insert({
            "action": "moc_draft_generated", "entity_type": "moc_item", "entity_id": moc_id, "performed_by": user_id,
            "details": {"changes": len(draft["changes"]), "open_questions": len(draft["open_questions"]), "model": draft.get("model")},
        }).execute()
    )
    log.info("moc.draft_generated", moc_id=moc_id, changes=len(draft["changes"]))
    return {"moc_id": moc_id, "draft": draft, "draft_generated_at": now_iso}


# =============================================================================
# Blast Radius
# =============================================================================

@router.get("/blast-radius/{document_id}", summary="Get blast-radius report for a document change")
async def get_blast_radius(
    document_id: str,
    current_user: CurrentUserDep,
    driver: Neo4jDep,
    db: DbDep,
) -> dict:
    """
    Traverses the graph to identify all downstream facts, procedures, and relationships
    that derive from the specified document. Used when a document is superseded or disputed.
    """
    report = await GraphService(driver).get_blast_radius(document_id)
    return mark_fixture_blast_radius(report, await fixture_document_ids(db))


# =============================================================================
# Layer 0 — Validation Corpus + Model Gate
# =============================================================================

@router.get("/validation-corpus/stats", summary="Validation corpus coverage statistics")
async def validation_corpus_stats(
    current_user: CurrentUserDep,
    db: DbDep,
) -> dict:
    """Return corpus size by entity type and date of last update."""
    result = await asyncio.to_thread(
        lambda: db.table("validation_corpus")
        .select("entity_type, created_at")
        .execute()
    )
    rows = result.data or []

    by_entity_type: dict = {}
    last_updated_at = None
    for row in rows:
        et = row.get("entity_type", "unknown")
        by_entity_type[et] = by_entity_type.get(et, 0) + 1
        ts = row.get("created_at")
        if ts and (last_updated_at is None or ts > last_updated_at):
            last_updated_at = ts

    return {
        "total_corpus_size": len(rows),
        "by_entity_type": by_entity_type,
        "last_updated_at": last_updated_at,
    }


@router.post("/model-gate/run", summary="Trigger NER model gate evaluation")
async def run_model_gate_endpoint(
    settings: SettingsDep,
    current_user: dict = Depends(require_role("admin")),
    model_name: str | None = None,
) -> dict:
    """Admin only. Runs NER accuracy evaluation against the validation corpus on the validation
    queue. Defaults to the configured NER model when model_name is omitted, so the UI can trigger
    a run without knowing the model name."""
    from workers.model_validation import run_model_gate
    target_model = model_name or settings.NVIDIA_NIM_NER_MODEL
    task = run_model_gate.apply_async(args=[target_model])
    return {"task_id": task.id, "model_name": target_model, "status": "queued"}


@router.get("/model-gate/history", summary="Model gate run history")
async def model_gate_history(
    current_user: CurrentUserDep,
    db: DbDep,
    settings: SettingsDep,
) -> dict:
    """The last 20 model gate runs from audit_log, the count of every run, and whether a failed run is enforced."""
    result = await asyncio.to_thread(
        lambda: db.table("audit_log")
        .select("id, entity_id, details, timestamp", count="exact")
        .eq("action", "model_gate_result")
        .order("timestamp", desc=True)
        .limit(20)
        .execute()
    )
    return {
        "items": result.data or [],
        "total": result.count if result.count is not None else len(result.data or []),
        # Off by default: a failed run is reported, and only when this is on does it halt the
        # regressed asset classes through the circuit breaker.
        "enforced": bool(settings.MODEL_GATE_ENFORCE),
    }


@router.get("/push-volume-gate", summary="EEMUA 191 pilot monitoring gate (reporting only)")
async def push_volume_gate(
    current_user: CurrentUserDep,
    db: DbDep,
    settings: SettingsDep,
    days: int = Query(30, ge=1, le=90),
) -> dict:
    """Has any person received more than six briefs in an hour lately? A report only: it never stops a brief.

    The design wants 30 days inside EEMUA 191 norms before Phase 3 is the default. A hard block would
    leave a new deployment, which has no history yet, with no briefs at all, so `KAIROS_PHASE` stays a
    deliberate setting informed by this number.
    """
    since = (datetime.now(UTC) - timedelta(days=days)).isoformat()
    # Showcase briefs are hidden two ways: by their asset, and by recipient, because a brief the real
    # assembler writes for a showcase shift handover carries no asset.
    briefs_q = tenant.scope(
        db.table("briefs")
        .select("recipient_user_id, delivered_at, priority, requires_countersignature")
        .gte("delivered_at", since),
        current_user, "asset_id", nullable=True,
    )
    briefs_q = await tenant.scope_actor(briefs_q, current_user, db, "recipient_user_id")
    result = await asyncio.to_thread(briefs_q.execute)
    rows = [r for r in (result.data or []) if r.get("delivered_at")]
    # Critical and permit briefs never count against the governor (`governor_exempt`, shared with the
    # inbox). Counting them reported a breach for an hour the governor itself kept within 6.
    governed = [r for r in rows if not governor_exempt(r)]

    # Peak hourly rate per operator — the ceiling is a per-hour limit, so an average over the
    # window would hide exactly the bursts EEMUA 191 is written about.
    per_user_hour: dict[tuple[str, str], int] = {}
    for row in governed:
        hour_bucket = str(row["delivered_at"])[:13]  # YYYY-MM-DDTHH
        key = (row.get("recipient_user_id") or "unknown", hour_bucket)
        per_user_hour[key] = per_user_hour.get(key, 0) + 1

    ceiling = settings.MAX_PUSH_PER_USER_PER_HOUR
    peak = max(per_user_hour.values(), default=0)
    breaches = [
        {"recipient_user_id": user, "hour": hour, "count": count}
        for (user, hour), count in sorted(per_user_hour.items())
        if count > ceiling
    ]

    shown = breaches[:20]

    # Each operator's own figures for the window, so a gate that holds still shows what it measured.
    per_operator: dict[str, dict] = {}
    for row in rows:
        op = per_operator.setdefault(row.get("recipient_user_id") or "unknown", {"briefs": 0, "exempt": 0})
        op["briefs"] += 1
        op["exempt"] += governor_exempt(row)
    for (user, hour), count in per_user_hour.items():
        op = per_operator[user]
        if count > op.get("peak_per_hour", 0) or (count == op["peak_per_hour"] and hour > op["busiest_hour"]):
            op["peak_per_hour"], op["busiest_hour"] = count, hour
    operators = sorted(
        ({"recipient_user_id": user, "peak_per_hour": 0, "busiest_hour": None, **op} for user, op in per_operator.items()),
        key=lambda o: (-o["peak_per_hour"], -o["briefs"], o["recipient_user_id"]),
    )[:25]

    names = await display_names(db, [r["recipient_user_id"] for r in shown + operators])
    for r in shown + operators:
        r["recipient_name"] = names.get(r["recipient_user_id"])
        if tenant.is_demo_user(current_user):
            r["recipient_user_id"] = _pseudonym(r["recipient_user_id"], current_user)

    return {
        "window_days": days,
        "ceiling_per_operator_per_hour": ceiling,
        "peak_per_operator_per_hour": peak,
        "breach_count": len(breaches),
        "breaches": shown,
        # Busiest first (peak per hour, then briefs), at most 25; peak and busiest hour count only
        # governed briefs, the ones the ceiling applies to.
        "operators": operators,
        "operator_count": len(per_operator),
        # `delivered_at` is stamped when a brief is assembled, before the governor pages it out.
        "briefs_delivered": len(rows),
        "exempt_briefs": len(rows) - len(governed),
        "within_eemua_norms": len(breaches) == 0,
        "current_phase": settings.KAIROS_PHASE,
        # Named so no caller mistakes this for an enforcement point.
        "enforcement": "advisory_only",
    }


def _pseudonym(recipient: str, user: dict) -> str:
    """A real account id as the public demo sees it: stable and distinct, never the id itself. Site
    queues, "unknown", showcase people and the caller's own id read as they are."""
    if recipient == "unknown" or recipient.startswith("site-") or tenant.is_demo_id(recipient) or recipient == user.get("user_id"):
        return recipient
    # Hex, so the page's short-id fallback ("Operator 1a2b3c4d") reads the same as for a real id.
    return hashlib.sha256(recipient.encode()).hexdigest()[:12]


@router.get("/timestamp-drift", summary="Cross-source clock drift report (Layer 4)")
async def timestamp_drift_report(
    current_user: CurrentUserDep,
    db: DbDep,
    settings: SettingsDep,
    limit: int = Query(50, ge=1, le=200),
) -> dict:
    """
    Clock drift between source systems reporting the *same* correlated event.

    Deliberately NOT `occurred_at` vs `ingested_at`: a document that occurred months before it was
    ingested is history, not skew, and comparing those would flag an entire golden corpus and bury
    the real signal. Only compound events — the same physical action seen by two or more systems —
    are comparable.

    Report-only while `TIMESTAMP_DRIFT_ENFORCE` is false: drift is surfaced here but opens no
    conflict row, so the check can be observed against real data before it creates review load.
    """
    from api.services.timestamp_alignment import TimestampAlignmentService

    # Newest first, so the same events are checked on every load (an unordered read picked a
    # different set each time once there were more than `limit * 4` correlated rows).
    result = await asyncio.to_thread(
        lambda: tenant.pin_site(tenant.scope_site(
            db.table("operational_events").select("compound_event_id").not_.is_("compound_event_id", "null"),
            current_user,
        ), current_user, site_scope(current_user, None)).order("occurred_at", desc=True).limit(limit * 4).execute()
    )
    compound_ids = list(dict.fromkeys(r["compound_event_id"] for r in (result.data or []) if r.get("compound_event_id")))[:limit]

    # A GET never writes: `report_compound_event` is the analysis alone. Conflicts are opened only at
    # ingest (`event_bus`), when enforcement is on, so a page view cannot add review load.
    svc = TimestampAlignmentService(db, settings)
    checked = list(await asyncio.gather(*(svc.report_compound_event(cid) for cid in compound_ids)))
    drifting = [c for c in checked if c.get("drift_detected")]
    for c in drifting:
        c["action"] = "flagged_at_ingest" if settings.TIMESTAMP_DRIFT_ENFORCE else "reported_only"

    return {
        "compound_events_checked": len(checked),
        "drift_detected_count": len(drifting),
        "tolerance_minutes": settings.TIMESTAMP_DRIFT_TOLERANCE_MINUTES,
        "enforcement": "enforced" if settings.TIMESTAMP_DRIFT_ENFORCE else "advisory_only",
        "items": drifting[:limit],
    }
