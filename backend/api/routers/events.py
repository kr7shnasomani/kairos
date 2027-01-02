"""
Events router — Layer 8: Operational Event Subscription and Proactive Delivery.
Receives work orders, PTW events, shift handovers, alarms from operational systems.
Publishes to Redis Streams for async brief generation.
"""

import asyncio
import hashlib
import json
import re
import uuid
from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Annotated

import shortuuid
import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, status
from postgrest.exceptions import APIError

from api.cloud import is_range_past_end
from api.config import settings as app_settings
from api.dependencies import (
    CurrentUserDep,
    DbDep,
    DemoVisitorDep,
    ElasticsearchDep,
    Neo4jDep,
    QdrantDep,
    QuarantineItemIdDep,
    RedisDep,
    SettingsDep,
    demo_llm_budget,
    demo_record_cap,
    demo_upload_cap,
    require_role,
    same_plant,
    same_site_recipient,
    site_scope,
)
from api.models.event import (
    AlarmEvent,
    BaseEvent,
    DeviationFlagEvent,
    DeviationFlagResolveRequest,
    EventAck,
    InspectionCompleteEvent,
    PlantStateEvent,
    PTWEvent,
    ShiftHandoverEvent,
    TagOutEvent,
    WorkOrderEvent,
)
from api.routers.briefs import _brief_recipients, _may_read, _sign_acknowledgment
from api.s3_storage import StorageApiError
from api.services import tenant
from api.services.asset_register import carriers
from api.services.brief_engine import BriefEngine
from api.services.brief_facts import briefs_about, needs_a_look, permit_drawn_again, raised_deviation_open, urgency
from api.services.event_bus import EventBusService
from api.services.identity import display_name, display_names
from api.services.image_utils import clean_photo
from api.services.push import alert_released, note_visitor
from api.services.review_items import changed, still
from api.services.tags import other_prints
from api.services.timeline import phone_time
from api.services.uploads import ReceivedFileDep
from api.utils.failure_families import failure_family
from api.utils.undo import undo
from workers.attribution import evaluate_outcome, previous_work_order
from workers.brief_assembly import assemble_brief
from workers.interviews import interview_finished_job

log = structlog.get_logger(__name__)
router = APIRouter()

# Who may feed operational events into the system. Mirrors the OPA `ingest_event` grant in
# infra/policies/kairos.rego (admin is "*"; the Go connector's internal key resolves to admin).
# These routes create critical-priority briefs and compliance evidence, so they are not open to
# every authenticated role the way field-worker flows (deviation flags, acks) are.
_INGEST_ROLES = ("engineer", "reliability", "admin")
IngestUserDep = Annotated[dict, Depends(require_role(*_INGEST_ROLES))]

# Ceiling on the confidence of an inspection-evidence edge. The reporter used to choose it freely:
# a caller-picked 0.7+ cleared the audit pack's "human review required" flag. The link is a staff
# assertion about a vault document, so it sits above the 0.7 quarantine line but stays
# `unverified` until a human verifies the edge. A caller may go lower, never higher.
INSPECTION_EVIDENCE_CONFIDENCE = 0.85


def _count_recurrences(prior_rows: list[dict], family: str, work_order_id: str | None = None) -> int:
    """Other work orders in the same failure family. A blank code has no family, so two work
    orders that both omit one are not a recurrence. Same mapping on both sides of the compare.
    `work_order_id` is the one just reported: the same work order sent again did not fail again."""
    if not family:
        return 0
    # A job is reported when it opens and again when it closes, and that is one failure.
    return len({
        (row.get("payload") or {}).get("work_order_id") or n for n, row in enumerate(prior_rows)
        if failure_family((row.get("payload") or {}).get("failure_code")) == family
        and (work_order_id is None or (row.get("payload") or {}).get("work_order_id") != work_order_id)
    })


async def _store_event(db, row: dict) -> None:
    """Insert an `operational_events` row; an identical re-post of the same event is a no-op.

    `event_id` is client-supplied, so an upsert would let any ingest role overwrite another
    event's payload, asset and site by posting its id. A duplicate key (Postgres 23505) is read
    back instead: the same event (type, asset, site, payload) is a retry after a partial failure
    and carries on; anything else is a 409 and the stored row is left exactly as it was.
    """
    # Our clock, whatever the sender wrote: when a job reached us decides who may see an older interview programme.
    row = {**row, "received_at": datetime.now(UTC).isoformat()}
    try:
        await asyncio.to_thread(lambda: db.table("operational_events").insert(row).execute())
    except APIError as exc:
        if exc.code != "23505":
            raise
    else:
        return
    stored = await asyncio.to_thread(
        lambda: db.table("operational_events")
        .select("event_type, asset_id, site_id, payload")
        .eq("event_id", row["event_id"])
        .limit(1)
        .execute()
    )
    # `received_at` is stamped per request (models/event.py), so a retry of the same event always
    # differed there and a connector's honest retry got a 409. Compare everything except it, and
    # except `occurred_at` when the sender gave none (the model then sets the two equal).
    sent = row["payload"]
    stamped = {"received_at"}
    if isinstance(sent, dict) and sent.get("occurred_at") == sent.get("received_at"):
        stamped.add("occurred_at")

    def _same(stored_row: dict) -> bool:
        def strip(p: object) -> object:
            return {k: v for k, v in p.items() if k not in stamped} if isinstance(p, dict) else p
        return all(stored_row.get(k) == row[k] for k in ("event_type", "asset_id", "site_id")) and (
            strip(stored_row.get("payload")) == strip(row["payload"])
        )

    if not stored.data or not _same(stored.data[0]):
        log.warning("events.event_id_conflict", event_id=row["event_id"])
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="An event with this event_id already exists.")


async def _canonical_asset(asset_id: str | None, db, current_user: dict | None = None, site_id: str | None = None, *, report: bool = False) -> str | None:
    """The one piece of equipment an event means by a name ("P-101" → "EQ-101").

    Operational systems report the tag they know, and two plants, or two units of one plant, both have a P-101. Filed on
    whichever was registered first, a permit landed on the other machine and a flag held nothing. So a name that can mean
    two is refused with both of them named, and one that means none is a 404.

    `site_id` is the plant the event is about. A site that no equipment carries ("Plant 1") is the sender's own word for
    it and decides nothing. With `report`, something a person saw, it is only where to look first.

    With `current_user`, an asset on another site is reported as not registered too (same 404, so its existence is not
    disclosed). Admin and the connector's service key see every site.
    """
    if not asset_id:
        tenant.guard_asset(current_user, asset_id)  # no asset means the real plant
        return asset_id
    pinned = site_scope(current_user, None) if current_user else None
    spellings = dict.fromkeys((asset_id, asset_id.strip(), asset_id.strip().upper(), *other_prints(asset_id)))
    known = await asyncio.to_thread(carriers, db, filter(None, spellings))
    found: dict[str, str | None] = {}
    for name in filter(None, spellings):
        found = {a: site for a, site in known[name].items()
                 if tenant.on_visible_site(current_user, site, pinned) and not tenant.takes_real_tag(current_user, name, a)}
        if found:
            break
    here = {a: site for a, site in found.items() if site == site_id}
    if not report and site_id and not here and (await asyncio.to_thread(
            lambda: db.table("assets").select("asset_id").eq("site_id", site_id).limit(1).execute())).data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Asset '{asset_id[:64]}' is not registered" + (f" at {site_id}." if found else "."))
    if not found:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Asset '{asset_id[:64]}' is not registered.")
    meant = list(here or found)
    if len(meant) > 1 and not (name in meant and (here or report)):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"'{asset_id[:64]}' is the tag of more than one machine: {', '.join(meant[:5])}. Send the id of the one that is meant.",
        )
    canonical = name if name in meant else meant[0]
    tenant.guard_asset(current_user, canonical)  # a demo report must name a showcase asset
    return canonical


async def _at_its_plant(payload: BaseEvent, db, asset_ids: list[str]) -> None:
    """Files the event under the site its equipment is registered at. Under the sender's own word for it ("Plant 1") a
    failed inspection reached nobody, and a changed permit did not replace the first one."""
    if not (asset_ids := sorted(set(filter(None, asset_ids)))):
        return
    rows = await asyncio.to_thread(lambda: db.table("assets").select("asset_id, site_id").in_("asset_id", asset_ids).execute())
    sites = {r["site_id"] for r in rows.data or [] if r.get("site_id")}
    if len(sites) > 1:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="A permit cannot name equipment of two plants.")
    if sites and payload.site_id not in sites:
        payload.extra.setdefault("site_id", payload.site_id)
        payload.site_id = sites.pop()


def _said(payload: BaseEvent, *more: str) -> str:
    """What an event says, whoever sent it and when. The same number with other words is news, not the same event sent
    again: "gas at 40 % LEL, area closed" was dropped as identical to "leak at the seal"."""
    told = payload.model_dump(mode="json", exclude={"event_id", "source_system", "occurred_at", "received_at"}, exclude_none=True)
    told = {k: " ".join(v.split()).lower() if isinstance(v, str) else v for k, v in told.items()}
    return hashlib.sha256(json.dumps([told, *more], sort_keys=True).encode()).hexdigest()


def _no_field(payload: BaseEvent) -> dict:
    """Names what the sender sent that Kairos stored without using it."""
    return {"stored_not_used": sorted(payload.extra)} if payload.extra else {}


async def _materialise_event_node(
    driver,
    event_id,
    event_type: str,
    occurred_at: str,
    asset_id: str | None,
) -> None:
    """Mirror an operational event into the graph as an `Event` node (Layer 4).

    Events were written to DSQL only, so three of the six designed node types existed and
    `Event` — which already has two indexes declared for it in `init_schema.cypher` — was never
    written. Any traversal that wanted to reach an event had to leave the graph.

    DSQL remains the system of record. `merge_event_node` swallows its own failures, so a
    Neo4j outage degrades the graph view without failing the ingest: losing the event entirely
    because a secondary store was down would be the worse trade.
    """
    from api.services.graph import GraphService

    await GraphService(driver).merge_event_node(
        event_id=str(event_id),
        event_type=event_type,
        occurred_at=occurred_at,
        asset_id=asset_id,
    )


async def _repair_before(db, payload: WorkOrderEvent) -> str | None:
    """The event of the asset's previous work order in the last 30 days, which this new failure puts in doubt.
    None when this work order was reported before: its closeout is not a new failure."""
    def lookup() -> str | None:
        reported = (
            db.table("operational_events").select("event_id")
            .eq("asset_id", payload.asset_id).eq("event_type", payload.event_type)
            .eq("payload->>work_order_id", payload.work_order_id).neq("event_id", payload.event_id)
            .limit(1).execute()
        )
        if reported.data:
            return None
        earlier = (
            db.table("operational_events").select("event_id, payload")
            .eq("asset_id", payload.asset_id).eq("event_type", payload.event_type)
            .filter("payload->>work_order_id", "neq", payload.work_order_id)
            .gte("occurred_at", (payload.occurred_at - timedelta(days=30)).isoformat())
            .lte("occurred_at", payload.occurred_at.isoformat())
            .order("occurred_at", desc=True).limit(20).execute()
        )
        return previous_work_order(earlier.data or [])

    return await asyncio.to_thread(lookup)


@router.post("/work-order", dependencies=[Depends(demo_llm_budget)], summary="Ingest work order event", status_code=status.HTTP_202_ACCEPTED)
async def ingest_work_order(
    payload: WorkOrderEvent,
    current_user: IngestUserDep,
    redis: RedisDep,
    db: DbDep,
    settings: SettingsDep,
    driver: Neo4jDep,
    qdrant: QdrantDep,
    es: ElasticsearchDep,
    visitor: DemoVisitorDep = None,
) -> dict:
    """
    Stores a work order from the maintenance system and prepares a brief for its technician. The same
    work order sent again within 10 minutes answers `deduplicated`.
    """
    site_scope(current_user, payload.site_id, write=True)  # a non-admin may only report for their own site
    tenant.guard_site(current_user, payload.site_id)
    tenant.own_event_id(current_user, payload)
    if visitor:
        await note_visitor(redis, payload.event_id, visitor)
    await same_site_recipient(db, current_user, payload.assigned_technician_id, payload.site_id)
    await tenant.guard_work_order(db, current_user, payload.work_order_id)
    payload.asset_id = await _canonical_asset(payload.asset_id, db, current_user, payload.site_id)
    await _at_its_plant(payload, db, [payload.asset_id])
    bus = EventBusService(redis, settings)

    # Scoped by work_order_id: two *different* work orders on one asset inside the window are
    # two real events, not a duplicate — collapsing them loses the second technician's brief.
    # And by site, here and for permits and alarms: two plants can issue the same number. And by asset: one job can be for two pumps.
    # A closeout is a new fact about the job, not its first report sent again: a quick repair closed
    # inside the window was dropped, and its work order stayed open for good.
    finished = bool((payload.close_notes or "").strip())
    order_key = f"{payload.site_id}:{payload.asset_id}:{payload.work_order_id}" + (":closed" if finished else "")
    content = _said(payload)
    if await bus.is_duplicate(payload.asset_id, payload.event_type, business_id=order_key, content=content):
        log.info("events.work_order_deduplicated", event_id=payload.event_id, asset_id=payload.asset_id)
        return {"status": "deduplicated", "event_id": payload.event_id,
                "message": "Identical event received within dedup window."}

    event_dict = tenant.own_brief(current_user, payload.model_dump(mode="json"))

    # --- Recurrence detection (before insert so we can set event_subtype) ---
    recurring_detected = False
    recurring_brief_task_id = None
    recurrence_count = 0
    this_family = failure_family(payload.failure_code)
    try:
        # Counted from the failure's own date: a work order filed late, or a year of old history, never repeated.
        cutoff_90 = (payload.occurred_at - timedelta(days=90)).isoformat()
        prior_wos = await asyncio.to_thread(
            lambda: db.table("operational_events")
            .select("payload")
            .eq("asset_id", payload.asset_id)
            .eq("event_type", "work_order_created")
            .neq("event_id", payload.event_id)
            .gte("occurred_at", cutoff_90)
            .lte("occurred_at", payload.occurred_at.isoformat())
            .execute()
        )
        recurrence_count = _count_recurrences(prior_wos.data or [], this_family, payload.work_order_id)
        if recurrence_count >= 1:
            recurring_detected = True
    except Exception as exc:
        log.warning("events.recurrence_detection_failed", error=str(exc))

    await _store_event(db, {
        "event_id": payload.event_id,
        "event_type": payload.event_type,
        "source_system": payload.source_system,
        "site_id": payload.site_id,
        "asset_id": payload.asset_id,
        "payload": event_dict,
        "occurred_at": payload.occurred_at.isoformat(),
        "received_at": payload.received_at.isoformat(),
        "event_subtype": "recurring" if recurring_detected else None,
    })

    await _materialise_event_node(
        driver, payload.event_id, payload.event_type,
        payload.occurred_at.isoformat(), payload.asset_id,
    )

    stream_id = await bus.publish_work_order(event_dict)

    await asyncio.to_thread(
        lambda sid=stream_id: db.table("operational_events")
        .update({"redis_stream_id": sid})
        .eq("event_id", payload.event_id)
        .execute()
    )

    # Correlate with other events for the same asset within DEDUP_WINDOW_MINUTES
    await bus.correlate_events(payload.asset_id, str(payload.event_id), payload.occurred_at, db)

    # Delay brief assembly to allow correlated events (e.g. PTW) to arrive first; assembly reads
    # them back from operational_events. The slot is per work order: this brief goes to *this*
    # work order's technician, so a second work order on the asset must not cancel it. Only a
    # re-report of the same work order revokes and re-enqueues.
    window_secs = settings.LATE_ARRIVAL_WINDOW_MINUTES * 60
    pending_key = f"kairos:brief_pending:{payload.asset_id}:{payload.work_order_id}"
    existing_id = await redis.get(pending_key)
    if existing_id:
        from workers.celery_app import celery_app as _app
        _app.control.revoke(existing_id, terminate=False)
        log.info("events.deferred_brief_revoked", asset_id=payload.asset_id, revoked_task=existing_id)
    task = assemble_brief.apply_async(args=[payload.event_type, event_dict], countdown=window_secs)
    await redis.setex(pending_key, window_secs + 60, task.id)
    task_id = task.id

    # Recurring failure brief — dispatched immediately at high priority
    if recurring_detected:
        recurring_event = {
            **event_dict,
            "event_subtype": "recurring",
            "recurrence_count": recurrence_count,
            "failure_family": this_family,
            "brief_priority": "high",
        }
        await bus.publish_work_order(recurring_event)
        recurring_task = assemble_brief.apply_async(
            args=["recurring_failure_detected", recurring_event],
            countdown=0,
        )
        recurring_brief_task_id = recurring_task.id
        log.info(
            "events.recurring_failure_detected",
            asset_id=payload.asset_id,
            failure_code=payload.failure_code,
            failure_family=this_family,
            recurrence_count=recurrence_count,
        )

    # Attribution: if this asset had a prior WO in the last 30 days, evaluate outcome
    try:
        if prior_event_id := await _repair_before(db, payload):
            evaluate_outcome.delay(str(payload.event_id), payload.asset_id, prior_event_id)
            log.info("attribution.enqueued", event_id=str(payload.event_id), asset_id=payload.asset_id)
    except Exception as exc:
        log.warning("attribution.enqueue_failed", error=str(exc))

    if finished:
        try:
            interview_finished_job.delay({
                "site_id": payload.site_id, "asset_id": payload.asset_id,
                "work_order_id": payload.work_order_id, "failure_code": payload.failure_code,
            })
        except Exception as exc:  # the event is stored; an interview is never worth failing it
            log.warning("elicitation.enqueue_failed", work_order_id=payload.work_order_id, error=str(exc))

    await bus.mark_seen(payload.asset_id, payload.event_type, business_id=order_key, content=content)

    log.info("events.work_order_ingested", event_id=payload.event_id, asset_id=payload.asset_id,
             stream_id=stream_id, brief_task_id=task_id, brief_due_in_seconds=window_secs,
             recurring_detected=recurring_detected)
    return {
        "status": "accepted",
        "event_id": payload.event_id,
        **_no_field(payload),
        "stream_entry_id": stream_id,
        "brief_task_id": task_id,
        "brief_due_in_seconds": window_secs,
        "recurring_detected": recurring_detected,
        "recurring_brief_task_id": recurring_brief_task_id,
    }


@router.post("/ptw", dependencies=[Depends(demo_llm_budget)], summary="Ingest Permit-to-Work event", status_code=status.HTTP_202_ACCEPTED)
async def ingest_ptw(
    payload: PTWEvent,
    current_user: IngestUserDep,
    redis: RedisDep,
    db: DbDep,
    settings: SettingsDep,
    driver: Neo4jDep,
    qdrant: QdrantDep,
    es: ElasticsearchDep,
    visitor: DemoVisitorDep = None,
) -> dict:
    """
    Stores a permit to work and writes its safety brief at once. The brief needs two signatures, and
    the hourly limit never holds it.

    Other events' pending briefs are left alone: they go to other recipients.
    """
    site_scope(current_user, payload.site_id, write=True)
    tenant.guard_site(current_user, payload.site_id)
    tenant.own_event_id(current_user, payload)
    if visitor:
        await note_visitor(redis, payload.event_id, visitor)
    await same_site_recipient(db, current_user, payload.issuing_engineer_id, payload.site_id)
    payload.asset_ids = list(dict.fromkeys([await _canonical_asset(a, db, current_user, payload.site_id) for a in payload.asset_ids]))
    if len({tenant.asset_group(a) for a in payload.asset_ids}) > 1:  # a flag on the showcase's equipment would hold a real permit
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="A permit cannot name showcase equipment together with a plant's own.")
    await _at_its_plant(payload, db, payload.asset_ids)
    bus = EventBusService(redis, settings)
    event_dict = payload.model_dump(mode="json")
    primary_asset_id = payload.asset_ids[0] if payload.asset_ids else None

    # Keyed on ptw_id, never on the asset: two distinct permits covering one asset during a
    # turnaround are both real, and dropping the second would drop a safety brief. Only the
    # *same permit* re-reported by a second source system is a duplicate here, and a permit that was changed is not:
    # its new equipment or kind of work needs a brief of its own.
    kind, area = (re.sub(r"[\W_]+", " ", text.lower()).strip() for text in (payload.ptw_type, payload.work_area))
    scope = json.dumps([sorted(set(payload.asset_ids)), kind, area, payload.issuing_engineer_id, payload.extra], sort_keys=True)
    permit_key = f"{payload.site_id}:{payload.ptw_id}"
    if await bus.is_duplicate("", payload.event_type, business_id=permit_key, content=scope) and not await permit_drawn_again(db, payload.ptw_id, primary_asset_id):
        log.info("events.ptw_deduplicated", event_id=payload.event_id, ptw_id=payload.ptw_id)
        return {"status": "deduplicated", "event_id": payload.event_id, "ptw_id": payload.ptw_id}

    await _store_event(db, {
        "event_id": payload.event_id,
        "event_type": payload.event_type,
        "source_system": payload.source_system,
        "site_id": payload.site_id,
        "asset_id": primary_asset_id,
        "payload": event_dict,
        "occurred_at": payload.occurred_at.isoformat(),
        "received_at": payload.received_at.isoformat(),
    })

    await _materialise_event_node(
        driver, payload.event_id, payload.event_type,
        payload.occurred_at.isoformat(), primary_asset_id,
    )

    stream_id = await bus.publish_ptw(event_dict)

    # Publish directly to briefs stream with critical priority — bypasses governor
    await bus.publish(settings.REDIS_STREAM_BRIEFS, {
        **event_dict,
        "priority": "critical",
        "trigger_event_type": payload.event_type,
    })

    await asyncio.to_thread(
        lambda sid=stream_id: db.table("operational_events")
        .update({"redis_stream_id": sid})
        .eq("event_id", payload.event_id)
        .execute()
    )

    engine = BriefEngine(driver, qdrant, es, db, settings)
    brief = await engine.assemble_ptw_brief(payload)
    brief_id = await engine.deliver(brief, redis)

    await bus.mark_seen("", payload.event_type, business_id=permit_key, content=scope)

    log.info("events.ptw_ingested", event_id=payload.event_id, ptw_id=payload.ptw_id,
             stream_id=stream_id, brief_id=brief_id)
    return {"status": "accepted", "event_id": payload.event_id, **_no_field(payload), "priority": "critical",
            "stream_entry_id": stream_id, "brief_id": brief_id}


@router.post("/shift-handover", dependencies=[Depends(demo_llm_budget)], summary="Ingest shift handover event", status_code=status.HTTP_202_ACCEPTED)
async def ingest_shift_handover(
    payload: ShiftHandoverEvent,
    current_user: IngestUserDep,
    redis: RedisDep,
    db: DbDep,
    settings: SettingsDep,
    driver: Neo4jDep,
    qdrant: QdrantDep,
    es: ElasticsearchDep,
    visitor: DemoVisitorDep = None,
) -> dict:
    """Triggers a shift handover brief for the incoming crew."""
    site_scope(current_user, payload.site_id, write=True)
    tenant.guard_site(current_user, payload.site_id)
    tenant.own_event_id(current_user, payload)
    if visitor:
        await note_visitor(redis, payload.event_id, visitor)
    await same_site_recipient(db, current_user, payload.incoming_shift_lead_id, payload.site_id)
    bus = EventBusService(redis, settings)

    # Handovers carry no asset. The crew pair plus the handover time identifies the event, so
    # the same handover posted by both the DCS and the CMMS collapses, while the next shift's
    # handover does not.
    handover_key = (
        f"{payload.outgoing_shift_lead_id}:{payload.incoming_shift_lead_id}:"
        f"{payload.handover_time.isoformat()}"
    )
    content = _said(payload)
    if await bus.is_duplicate("", payload.event_type, business_id=handover_key, content=content):
        log.info("events.shift_handover_deduplicated", event_id=payload.event_id)
        return {"status": "deduplicated", "event_id": payload.event_id}

    event_dict = payload.model_dump(mode="json")

    await _store_event(db, {
        "event_id": payload.event_id,
        "event_type": payload.event_type,
        "source_system": payload.source_system,
        "site_id": payload.site_id,
        "asset_id": None,
        "payload": event_dict,
        "occurred_at": payload.occurred_at.isoformat(),
        "received_at": payload.received_at.isoformat(),
    })

    await _materialise_event_node(
        driver, payload.event_id, payload.event_type,
        payload.occurred_at.isoformat(), None,
    )

    stream_id = await bus.publish_shift_handover(event_dict)

    await asyncio.to_thread(
        lambda sid=stream_id: db.table("operational_events")
        .update({"redis_stream_id": sid})
        .eq("event_id", payload.event_id)
        .execute()
    )

    window_secs = settings.LATE_ARRIVAL_WINDOW_MINUTES * 60
    # Per incoming lead, as for work orders: two areas hand over together, and one slot per site
    # cancelled the first lead's brief.
    pending_key = f"kairos:brief_pending:shift:{payload.site_id}:{payload.incoming_shift_lead_id}"
    existing_id = await redis.get(pending_key)
    if existing_id:
        from workers.celery_app import celery_app as _app
        _app.control.revoke(existing_id, terminate=False)
        log.info("events.deferred_shift_brief_revoked", site_id=payload.site_id, revoked_task=existing_id)
    task = assemble_brief.apply_async(args=[payload.event_type, event_dict], countdown=window_secs)
    await redis.setex(pending_key, window_secs + 60, task.id)
    task_id = task.id

    await bus.mark_seen("", payload.event_type, business_id=handover_key, content=content)

    log.info("events.shift_handover_ingested", event_id=payload.event_id, stream_id=stream_id,
             brief_task_id=task_id, brief_due_in_seconds=window_secs)
    return {"status": "accepted", "event_id": payload.event_id, **_no_field(payload), "stream_entry_id": stream_id,
            "brief_task_id": task_id, "brief_due_in_seconds": window_secs}


@router.post("/alarm", dependencies=[Depends(demo_llm_budget)], summary="Ingest alarm acknowledgment event", status_code=status.HTTP_202_ACCEPTED)
async def ingest_alarm(
    payload: AlarmEvent,
    current_user: IngestUserDep,
    redis: RedisDep,
    db: DbDep,
    settings: SettingsDep,
    driver: Neo4jDep,
    visitor: DemoVisitorDep = None,
) -> dict:
    """Stores that an operator acknowledged a process alarm, and prepares a brief for the site."""
    site_scope(current_user, payload.site_id, write=True)
    tenant.guard_site(current_user, payload.site_id)
    tenant.own_event_id(current_user, payload)
    if visitor:
        await note_visitor(redis, payload.event_id, visitor)
    payload.asset_id = await _canonical_asset(payload.asset_id, db, current_user, payload.site_id)
    await _at_its_plant(payload, db, [payload.asset_id])
    bus = EventBusService(redis, settings)

    # Keyed on alarm_id: a chattering instrument raising two *distinct* alarms on one asset is
    # two events; the same alarm relayed by DCS and CMMS is one. One that became more severe is a new one.
    alarm_key, content = f"{payload.site_id}:{payload.asset_id}:{payload.alarm_id}:{payload.severity.strip().lower()}", _said(payload, str(payload.occurred_at.timestamp() // 600))  # at 01:00 and at 02:00 it rang twice
    if await bus.is_duplicate(payload.asset_id, payload.event_type, business_id=alarm_key, content=content):
        log.info("events.alarm_deduplicated", event_id=payload.event_id, alarm_id=payload.alarm_id)
        return {"status": "deduplicated", "event_id": payload.event_id, "alarm_id": payload.alarm_id}

    event_dict = payload.model_dump(mode="json")

    await _store_event(db, {
        "event_id": payload.event_id,
        "event_type": payload.event_type,
        "source_system": payload.source_system,
        "site_id": payload.site_id,
        "asset_id": payload.asset_id,
        "payload": event_dict,
        "occurred_at": payload.occurred_at.isoformat(),
        "received_at": payload.received_at.isoformat(),
    })

    await _materialise_event_node(
        driver, payload.event_id, payload.event_type,
        payload.occurred_at.isoformat(), payload.asset_id,
    )

    stream_id = await bus.publish(settings.REDIS_STREAM_ALARMS, event_dict)

    await asyncio.to_thread(
        lambda sid=stream_id: db.table("operational_events")
        .update({"redis_stream_id": sid})
        .eq("event_id", payload.event_id)
        .execute()
    )

    # Correlate alarm with other events for the same asset within DEDUP_WINDOW_MINUTES
    await bus.correlate_events(payload.asset_id, str(payload.event_id), payload.occurred_at, db)

    window_secs = settings.LATE_ARRIVAL_WINDOW_MINUTES * 60
    task = assemble_brief.apply_async(args=[payload.event_type, tenant.own_brief(current_user, event_dict)], countdown=window_secs)

    await bus.mark_seen(payload.asset_id, payload.event_type, business_id=alarm_key, content=content)

    log.info("events.alarm_ingested", event_id=payload.event_id, alarm_id=payload.alarm_id,
             stream_id=stream_id, brief_task_id=task.id)
    return {
        "status": "accepted",
        "event_id": payload.event_id,
        **_no_field(payload),
        "stream_entry_id": stream_id,
        "brief_task_id": task.id,
        "brief_due_in_seconds": window_secs,
    }


# =============================================================================
# Physical Deviation Flag (Layer 6 / Layer 8)
# =============================================================================

async def _flag_filed_before(db, item_id: str) -> dict | None:
    """The answer the first send of this flag got, or None when that send stopped before its audit row, its last step."""
    rows = await asyncio.to_thread(
        lambda: db.table("audit_log").select("details")
        .eq("entity_id", item_id).eq("action", "deviation_flag_raised").limit(1).execute()
    )
    if not rows.data:
        return None
    details = rows.data[0].get("details") or {}
    return {
        "status": "duplicate",
        "item_id": item_id,
        "asset_id": details.get("asset_id"),
        "briefs_frozen": details.get("briefs_frozen", 0),
        "stream_entry_id": details.get("stream_id"),
    }


def _set_held(db, briefs: list[dict], held: bool) -> int:
    changed = 0
    for i in range(0, len(briefs), 200):
        # Unsigned ones only: a brief that was signed since the look is finished.
        changed += len(db.table("briefs").update({"delivery_frozen": held}).in_("brief_id", [b["brief_id"] for b in briefs[i:i + 200]])
                       .is_("acknowledged_at", "null").execute().data or [])
    return changed


def _hold_briefs(db, asset_id: str) -> int:
    """Hold every brief about this asset that nobody has finished with, and say how many."""
    return _set_held(db, briefs_about(db, asset_id), True)


def _free_briefs(db, asset_id: str, among: list[dict] | None = None) -> list[dict]:
    """Of the held briefs about this asset, or of `among`, those with no open deviation flag on any of their assets."""
    briefs = among if among is not None else [b for b in briefs_about(
        db, asset_id, "brief_id, recipient_user_id, priority, requires_countersignature, trigger_event_id, trigger_event_type, asset_id, ptw_id, "
                      "acknowledged_at, created_at, delivery_frozen, sources") if b["delivery_frozen"]]
    return [b for b in briefs if not raised_deviation_open(db, b)]


@router.post("/deviation-flag", dependencies=[Depends(demo_record_cap)], summary="Flag a physical deviation from engineering drawings", status_code=status.HTTP_202_ACCEPTED)
async def flag_deviation(
    payload: DeviationFlagEvent,
    current_user: CurrentUserDep,
    db: DbDep,
    redis: RedisDep,
    settings: SettingsDep,
    driver: Neo4jDep,
) -> dict:
    """
    Field technicians flag a physical state that does not match engineering drawings.
    Freezes the asset's unacknowledged briefs until the flag is resolved, which is due in 24 hours.
    With a `flag_id` it is safe to send again: the same flag on the same asset is filed once.
    """
    # A technician types the tag painted on the equipment, which may be an alias. Unresolved, the
    # flag froze no briefs (they are keyed by canonical id) and the insert could fail its FK.
    try:
        payload.asset_id = await _canonical_asset(payload.asset_id, db, current_user, current_user.get("site_id"), report=True)
    except HTTPException as exc:
        if exc.status_code != status.HTTP_404_NOT_FOUND:
            raise
        # What the person saw must still arrive: a flag on the equipment holds its permits.
        raise HTTPException(exc.status_code, f"{str(exc.detail).rstrip('.')}. Flag the equipment it belongs to, and name it in the description.") from exc
    # The reporter is the authenticated user, never a name the client sends: this flag freezes
    # every unacknowledged brief for the asset and only an engineer can lift it.
    reported_by = current_user.get("user_id", "unknown")

    deviation_sla = (datetime.now(UTC) + timedelta(hours=24)).isoformat()
    flagged_at = phone_time(payload.flagged_at)
    item = {
        "asset_id": payload.asset_id,
        "content": payload.description,
        "input_type": "deviation_flag",
        "submitted_by": reported_by,
        "sla_due_at": deviation_sla,
        "session_context": {
            "reported_by": reported_by,
            "affected_topology_path": payload.affected_topology_path,
            "asset_id": payload.asset_id,
            "flagged_at": flagged_at,
        },
    }
    if payload.flag_id:
        # The same id for the same flag, so a phone that never heard the answer can send it again. With the
        # sender in it, nobody can take another person's; with the asset, a corrected tag still reaches the right one.
        item["item_id"] = str(uuid.uuid5(uuid.NAMESPACE_URL, f"deviation_flag:{reported_by}:{payload.flag_id}:{payload.asset_id}"))
    sent_again = False
    try:
        insert_result = await asyncio.to_thread(lambda: db.table("quarantine_items").insert(item).execute())
        item_id = insert_result.data[0]["item_id"]
    except APIError as exc:
        if exc.code != "23505" or not payload.flag_id:
            raise
        item_id, sent_again = item["item_id"], True
        if filed := await _flag_filed_before(db, item_id):
            return filed

    # Freeze all unacknowledged briefs for this asset. Finishing a send that stopped halfway, only while the flag
    # is open: resolved since, nothing would ever release them.
    frozen_count = 0
    if not sent_again or await asyncio.to_thread(raised_deviation_open, db, {"asset_id": payload.asset_id}):
        frozen_count = await asyncio.to_thread(_hold_briefs, db, payload.asset_id)
        # Settled while this was holding them: the release went before the hold, and nothing would free them again.
        if sent_again and (free := await asyncio.to_thread(_free_briefs, db, payload.asset_id)):
            await asyncio.to_thread(_set_held, db, free, False)

    bus = EventBusService(redis, settings)
    stream_id = await bus.publish(settings.REDIS_STREAM_ALARMS, {
        "event_type": "deviation_flag",
        "asset_id": payload.asset_id,
        "description": payload.description,
        "severity": "critical",
        "item_id": item_id,
        "reported_by": reported_by,
    })

    await asyncio.to_thread(
        lambda: db.table("audit_log").insert({
            "action": "deviation_flag_raised",
            "entity_type": "quarantine_item",
            "entity_id": item_id,
            "performed_by": reported_by,
            "details": {
                "asset_id": payload.asset_id,
                "description": payload.description,
                "affected_topology_path": payload.affected_topology_path,
                "flagged_at": flagged_at,
                "briefs_frozen": frozen_count,
                "stream_id": stream_id,
            },
        }).execute()
    )

    log.info("events.deviation_flag_raised", item_id=item_id, asset_id=payload.asset_id, frozen_count=frozen_count)
    return {
        "status": "accepted",
        "item_id": item_id,
        "asset_id": payload.asset_id,
        "briefs_frozen": frozen_count,
        "stream_entry_id": stream_id,
    }


MAX_PHOTO_MB = 10  # a phone sends well under 1 MB, already shrunk


@router.post("/deviation-flag/{item_id}/photo", dependencies=[Depends(demo_upload_cap)],
             summary="Attach a photo to a deviation flag", status_code=status.HTTP_202_ACCEPTED)
async def attach_deviation_photo(item_id: QuarantineItemIdDep, file: ReceivedFileDep, current_user: CurrentUserDep, db: DbDep) -> dict:
    """One photo per flag, from the person who raised it. A JPEG, PNG or WebP picture, checked by its bytes and
    stored without its metadata, such as where it was taken. The same photo sent again is stored once.
    """
    await tenant.guard_row(db, current_user, "quarantine_items", item_id)
    rows = await asyncio.to_thread(
        lambda: db.table("quarantine_items").select("asset_id, session_context")
        .eq("item_id", item_id).eq("input_type", "deviation_flag").eq("submitted_by", current_user.get("user_id"))
        .limit(1).execute()
    )
    if not rows.data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="You have no deviation flag with this id.")
    limit = MAX_PHOTO_MB * 1024 * 1024
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail=f"The photo is over the {MAX_PHOTO_MB} MB limit.")

    sha256 = hashlib.sha256(data).hexdigest()
    accepted = {"status": "accepted", "item_id": item_id}

    def settled(context: dict) -> dict | None:
        if not (stored := context.get("photo")):
            return None
        if stored.get("sha256") == sha256:
            return accepted | {"status": "duplicate"}
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This flag already has a photo.")

    if done := settled(rows.data[0].get("session_context") or {}):
        return done
    photo = await asyncio.to_thread(clean_photo, data)
    if photo is None:
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, detail="Attach a photo: JPEG, PNG or WebP, up to 16 megapixels.")

    path = f"deviation_photos/{item_id}/{sha256[:16]}.jpg"
    try:
        await asyncio.to_thread(db.vault.upload, path, photo, {"content-type": "image/jpeg"})
    except StorageApiError as exc:
        if "already exists" not in str(exc):  # stored by a send that stopped before the row was written
            raise

    def add_photo() -> dict | None:
        """The answer when the flag has a photo already, or None once this one is on it."""
        for _ in range(3):
            # Read again each time: storing the file takes a moment, and a reviewer's question lands in the same column.
            now = db.table("quarantine_items").select("session_context").eq("item_id", item_id).limit(1).execute()
            context = (now.data[0].get("session_context") or {}) if now.data else {}
            if done := settled(context):
                return done
            values = {"session_context": changed(context, photo={"storage_path": path, "sha256": sha256})}
            # Only onto a flag that still has none, so two sends at once cannot replace one photo with another.
            query = db.table("quarantine_items").update(values).eq("item_id", item_id).is_("session_context->photo", "null")
            if still(query, context).execute().data:
                return None
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Others are changing this flag. Try again.")

    if done := await asyncio.to_thread(add_photo):
        return done
    await asyncio.to_thread(
        lambda: db.table("audit_log").insert({
            "action": "deviation_photo_added",
            "entity_type": "quarantine_item",
            "entity_id": item_id,
            "performed_by": current_user.get("user_id", "unknown"),
            "details": {"asset_id": rows.data[0].get("asset_id"), "sha256": sha256, "storage_path": path},
        }).execute()
    )
    log.info("events.deviation_photo_added", item_id=item_id, bytes=len(photo))
    return accepted


@router.post("/deviation-flag/{item_id}/resolve", summary="Resolve a physical deviation flag")
async def resolve_deviation_flag(
    item_id: QuarantineItemIdDep,
    payload: DeviationFlagResolveRequest,
    db: DbDep,
    current_user: dict = Depends(require_role("engineer", "reliability", "admin")),
    redis: RedisDep = None,
    settings: SettingsDep = None,
) -> dict:
    """
    Resolve a deviation flag: confirm it (`promoted`) or dismiss it (`disputed`), unfreeze the
    asset's briefs, alert their readers' devices, and optionally draft a MoC when a topology change is confirmed.
    """
    if payload.resolution not in ("promoted", "disputed"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="resolution must be 'promoted' or 'disputed'")
    # Confirming marks the quarantine item `promoted`, and promotion is reliability/admin only, as on
    # POST /governance/quarantine/{id}/promote. An engineer could promote through here before;
    # dismissing stays open to engineers.
    if payload.resolution == "promoted" and not tenant.has_role(current_user, "reliability", "admin"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Confirming a deviation promotes the quarantine item, which only reliability or admin may do. "
                   "An engineer can dismiss it as not a deviation.",
        )
    await tenant.guard_row(db, current_user, "quarantine_items", item_id)

    result = await asyncio.to_thread(
        lambda: db.table("quarantine_items")
        .select("item_id, review_status, asset_id, content, submitted_by")
        .eq("item_id", item_id)
        .eq("input_type", "deviation_flag")
        .execute()
    )
    if not result.data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Deviation flag '{item_id}' not found")
    item = result.data[0]
    if item["review_status"] != "pending":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"Already '{item['review_status']}'")
    if item.get("submitted_by") == tenant.PIPELINE_SUBMITTER:
        # Confirming one here marked it promoted and stored nothing, and an engineer could dismiss a limit to check.
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This item came from reading a document. Promote or dispute it in the review queue.")

    asset_id = item.get("asset_id")
    now_iso = datetime.now(UTC).isoformat()
    reviewer_id = current_user.get("user_id", "unknown")

    moc_id = f"MOC-{shortuuid.uuid()[:8].upper()}" if payload.moc_warranted and payload.resolution == "promoted" else None
    try:
        # Conditional: a confirm racing a dismiss each wrote its audit row (and a confirm its MoC).
        claim = await asyncio.to_thread(
            lambda: db.table("quarantine_items").update({
                "review_status": payload.resolution,
                "reviewer_id": reviewer_id,
                "reviewed_at": now_iso,
            }).eq("item_id", item_id).eq("review_status", "pending").execute()
        )
        if not claim.data:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This flag was resolved by someone else first.")

        # Release the asset's briefs, unless another flag is still open on it or on a second asset of a permit: that flag holds them.
        held = await asyncio.to_thread(_free_briefs, db, asset_id) if asset_id else []
        # Before the MoC: approval reads the requester from this row, so a MoC must never exist without it.
        await asyncio.to_thread(
            lambda: db.table("audit_log").insert({
                "action": "deviation_flag_resolved",
                "entity_type": "quarantine_item",
                "entity_id": item_id,
                "performed_by": reviewer_id,
                "details": {
                    "asset_id": asset_id,
                    "resolution": payload.resolution,
                    "moc_warranted": payload.moc_warranted,
                    "moc_id": moc_id,
                    "notes": payload.notes,
                    "briefs_unfrozen": len(held),
                },
            }).execute()
        )
        # Before the MoC too: a retry after a failed release would draft a second one.
        if held:
            await asyncio.to_thread(_set_held, db, held, False)
            # A flag raised since the check above had its hold undone by this release: put it back.
            free = await asyncio.to_thread(_free_briefs, db, asset_id, held)
            if again := [b for b in held if b not in free]:
                await asyncio.to_thread(_set_held, db, again, True)
                held = free
        if moc_id:
            await asyncio.to_thread(
                lambda: db.table("moc_items").insert({
                    "moc_id": moc_id,
                    "asset_id": asset_id,
                    "description": f"Physical deviation confirmed: {item.get('content', '')}. {payload.notes or ''}".strip(),
                    "conflicting_sources": [],
                    "blast_radius": [],
                    "status": "draft",
                }).execute()
            )
    except HTTPException:
        raise
    except Exception:
        # The flag back in the queue, then its briefs held, so the person can try again. In this order, because another
        # resolver that looks between the two must see the flag open. `reviewed_at` is this request's own mark.
        async def reopen():
            await asyncio.to_thread(
                lambda: db.table("quarantine_items").update({"review_status": "pending", "reviewer_id": None, "reviewed_at": None})
                .eq("item_id", item_id).eq("reviewed_at", now_iso).execute()
            )
            if asset_id and await asyncio.to_thread(raised_deviation_open, db, {"asset_id": asset_id}):
                await asyncio.to_thread(_hold_briefs, db, asset_id)

        await undo(reopen, item_id=item_id, asset_id=asset_id)
        raise

    # No device has heard of those written while the flag was open. Last: the decision is stored.
    if unread := [b for b in held if not b.get("acknowledged_at")]:
        await alert_released(redis, settings, db, asset_id, unread)
    log.info("events.deviation_flag_resolved", item_id=item_id, resolution=payload.resolution, moc_id=moc_id)
    return {
        "status": "resolved",
        "item_id": item_id,
        "resolution": payload.resolution,
        "briefs_unfrozen": len(held),
        "moc_id": moc_id,
    }


@router.post("/plant-state", summary="Set plant operating state for a site", status_code=status.HTTP_202_ACCEPTED)
async def set_plant_state(
    payload: PlantStateEvent,
    db: DbDep,
    # Admin only for real accounts (owner decision 2026-11-30): the state pauses briefs site-wide.
    # `demo` is named so the public demo keeps the showcase-only control its UI shows (the handler
    # fences a demo write to a showcase site). Mirrors ADMIN_VIEW_ROLES in use-role.ts.
    current_user: dict = Depends(require_role("admin", "demo")),
) -> dict:
    """
    Sets or updates the plant operating state for a site.
    turnaround/shutdown/emergency suppresses all non-critical briefs for that site.
    """
    site_scope(current_user, payload.site_id, write=True)  # an engineer may only set their own site's state
    tenant.guard_site(current_user, payload.site_id)
    now_iso = datetime.now(UTC).isoformat()
    set_by = current_user.get("user_id", "unknown")

    await asyncio.to_thread(
        lambda: db.table("plant_operating_states").insert({
            "site_id": payload.site_id,
            "state": payload.state,
            "set_by": set_by,
            "set_at": now_iso,
            "expires_at": payload.expires_at.isoformat() if payload.expires_at else None,
        }).execute()
    )
    await asyncio.to_thread(
        lambda: db.table("audit_log").insert({
            "action": "plant_state_changed",
            "entity_type": "site",
            "entity_id": payload.site_id,
            "performed_by": set_by,
            "details": {
                "state": payload.state,
                "expires_at": payload.expires_at.isoformat() if payload.expires_at else None,
            },
        }).execute()
    )
    log.info("events.plant_state_set", site_id=payload.site_id, state=payload.state, set_by=set_by)
    # The page renders "Set by … · when" straight from this response; returning neither left it
    # reading "Set by · —" after every change.
    return {
        "status": "set",
        "site_id": payload.site_id,
        "site_name": tenant.SITE_NAMES.get(payload.site_id),
        "state": payload.state,
        "set_by": await display_name(db, set_by) or set_by,
        "set_at": now_iso,
        "expires_at": payload.expires_at.isoformat() if payload.expires_at else None,
    }


@router.post("/tag-out", dependencies=[Depends(demo_llm_budget)], summary="Ingest equipment tag-out event", status_code=status.HTTP_202_ACCEPTED)
async def ingest_tag_out(
    payload: TagOutEvent,
    current_user: IngestUserDep,
    redis: RedisDep,
    db: DbDep,
    settings: SettingsDep,
    driver: Neo4jDep,
    visitor: DemoVisitorDep = None,
) -> dict:
    """
    Stores that equipment was locked or tagged out, and prepares a brief.
    """
    site_scope(current_user, payload.site_id, write=True)
    tenant.guard_site(current_user, payload.site_id)
    tenant.own_event_id(current_user, payload)
    if visitor:
        await note_visitor(redis, payload.event_id, visitor)
    payload.asset_id = await _canonical_asset(payload.asset_id, db, current_user, payload.site_id)
    await _at_its_plant(payload, db, [payload.asset_id])
    bus = EventBusService(redis, settings)

    # Scoped by the event id: a second, different tag-out on the same asset inside the window is a
    # real event (its own audit row); only the same tag-out re-sent is a duplicate. A second source
    # reporting the same tag-out is stored too, and the brief cool-down (same queue, asset and kind
    # within 4 h) keeps it from paging the site twice.
    if await bus.is_duplicate(payload.asset_id, payload.event_type, business_id=payload.event_id):
        log.info("events.tag_out_deduplicated", event_id=payload.event_id, asset_id=payload.asset_id)
        return {"status": "deduplicated", "event_id": payload.event_id}

    event_dict = payload.model_dump(mode="json")

    await _store_event(db, {
        "event_id": payload.event_id,
        "event_type": payload.event_type,
        "source_system": payload.source_system,
        "site_id": payload.site_id,
        "asset_id": payload.asset_id,
        "payload": event_dict,
        "occurred_at": payload.occurred_at.isoformat(),
        "received_at": payload.received_at.isoformat(),
        "event_subtype": None,
    })

    await _materialise_event_node(
        driver, payload.event_id, payload.event_type,
        payload.occurred_at.isoformat(), payload.asset_id,
    )

    stream_id = await bus.publish(settings.REDIS_STREAM_TAG_OUT, event_dict)

    await asyncio.to_thread(
        lambda sid=stream_id: db.table("operational_events")
        .update({"redis_stream_id": sid})
        .eq("event_id", payload.event_id)
        .execute()
    )

    await asyncio.to_thread(
        lambda: db.table("audit_log").insert({
            "action": "equipment_tag_out",
            "entity_type": "asset",
            "entity_id": payload.asset_id,
            "performed_by": current_user.get("user_id", "unknown"),
            "details": {
                "reported_performed_by": payload.performed_by,  # source-system claim, unverified
                "tag_out_reason": payload.tag_out_reason,
                "expected_return_date": payload.expected_return_date.isoformat() if payload.expected_return_date else None,
                "stream_id": stream_id,
            },
        }).execute()
    )

    window_secs = settings.LATE_ARRIVAL_WINDOW_MINUTES * 60
    task = assemble_brief.apply_async(args=[payload.event_type, tenant.own_brief(current_user, event_dict)], countdown=window_secs)

    await bus.mark_seen(payload.asset_id, payload.event_type, business_id=payload.event_id)

    log.info("events.tag_out_ingested", event_id=payload.event_id, asset_id=payload.asset_id,
             stream_id=stream_id, brief_task_id=task.id)
    return {
        "status": "accepted",
        "event_id": payload.event_id,
        **_no_field(payload),
        "stream_entry_id": stream_id,
        "brief_task_id": task.id,
        "brief_due_in_seconds": window_secs,
    }


@router.post("/inspection-complete", dependencies=[Depends(demo_llm_budget)], summary="Ingest inspection completion event", status_code=status.HTTP_202_ACCEPTED)
async def ingest_inspection_complete(
    payload: InspectionCompleteEvent,
    current_user: IngestUserDep,
    redis: RedisDep,
    db: DbDep,
    settings: SettingsDep,
    driver: Neo4jDep,
    visitor: DemoVisitorDep = None,
) -> dict:
    """
    Receives an inspection completion event. Creates a Neo4j knowledge edge if document_id
    provided, and that document must be an inspection report already in the vault: the edge is
    compliance evidence, so it cannot point at an id the caller made up. Triggers brief on failed
    result or non-empty findings. Correlates with other events for the same asset.
    """
    from api.services.graph import GraphService

    site_scope(current_user, payload.site_id, write=True)
    tenant.guard_site(current_user, payload.site_id)
    tenant.own_event_id(current_user, payload)
    if visitor:
        await note_visitor(redis, payload.event_id, visitor)
    payload.asset_id = await _canonical_asset(payload.asset_id, db, current_user, payload.site_id)
    await _at_its_plant(payload, db, [payload.asset_id])

    if payload.document_id:
        doc = await asyncio.to_thread(
            lambda: db.table("documents")
            .select("document_id, document_type, access_tags")
            .eq("document_id", payload.document_id)
            .limit(1)
            .execute()
        )
        if not doc.data or doc.data[0].get("document_type") != "inspection_report":
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="document_id must be an inspection_report already in the vault.",
            )
        # A demo inspection would otherwise link (and, once promoted, verify) a real document.
        tenant.guard_document(current_user, doc.data[0])
        await same_plant(db, current_user, "documents", payload.document_id)

    # Scoped by inspection_type so a statutory and a routine inspection closing on the same
    # asset within the window are both recorded; only the same inspection re-reported collapses. Its day counts too:
    # a history sent in one go has many inspections of one kind, and the failed one after a passed one was dropped.
    content = _said(payload, payload.occurred_at.date().isoformat())
    if await EventBusService(redis, settings).is_duplicate(
        payload.asset_id, payload.event_type, business_id=f"{payload.asset_id}:{payload.inspection_type}", content=content
    ):
        log.info("events.inspection_deduplicated", event_id=payload.event_id, asset_id=payload.asset_id)
        return {"status": "deduplicated", "event_id": payload.event_id}

    now = datetime.now(UTC)
    event_dict = payload.model_dump(mode="json")

    # Recorded first, as the system of record: if the graph edge or the quarantine row below
    # fails, the event is already stored and a retry (`_store_event` accepts an
    # identical re-post) finishes the job.
    await _store_event(db, {
        "event_id": payload.event_id,
        "event_type": payload.event_type,
        "source_system": payload.source_system,
        "site_id": payload.site_id,
        "asset_id": payload.asset_id,
        "payload": event_dict,
        "occurred_at": payload.occurred_at.isoformat(),
        "received_at": payload.received_at.isoformat(),
    })

    await _materialise_event_node(
        driver, payload.event_id, payload.event_type,
        payload.occurred_at.isoformat(), payload.asset_id,
    )

    # Create Neo4j knowledge edge if a supporting document is referenced
    edge_id = None
    if payload.document_id:
        graph = GraphService(driver)
        await graph.merge_document_node(
            payload.document_id,
            {
                # document_type is required for clause evidence matching in
                # /compliance/{gaps,audit-pack}; an untyped Document counts as no evidence.
                "document_type": "inspection_report",
                "inspection_type": payload.inspection_type,
                "result": payload.result,
            },
        )
        edge_result = await graph.create_knowledge_edge(
            source_id=payload.asset_id,
            source_label="Asset",
            target_id=payload.document_id,
            target_label="Document",
            relationship_type="INSPECTION_RECORD",
            valid_from=now,
            authority_level=4,
            document_id=payload.document_id,
            # The reporter can lower the edge's confidence (routing it to human review) but never
            # raise it above the server's own figure.
            confidence=min(payload.confidence, INSPECTION_EVIDENCE_CONFIDENCE),
            verification_status="unverified",
        )
        edge_id = edge_result.get("edge_id")

    # Quarantine low-confidence findings
    quarantine_item_id = None
    if payload.confidence < 0.7:
        # A retry after a later step failed re-ran this insert and left one review item per attempt.
        qi = await asyncio.to_thread(
            lambda: db.table("quarantine_items").select("item_id")
            .eq("asset_id", payload.asset_id).eq("session_context->>event_id", payload.event_id).limit(1).execute()
        )
        if not qi.data:
            qi = await asyncio.to_thread(lambda: db.table("quarantine_items").insert({
                "asset_id": payload.asset_id,
                "content": f"Inspection {payload.inspection_type}: {payload.findings or payload.result}",
                "input_type": "field_observation",
                "submitted_by": current_user.get("user_id", "unknown"),
                "session_context": {
                    "event_id": payload.event_id,
                    "inspection_type": payload.inspection_type,
                    "result": payload.result,
                    "confidence": payload.confidence,
                    "document_id": payload.document_id,
                },
            }).execute())
        quarantine_item_id = qi.data[0]["item_id"]

    bus = EventBusService(redis, settings)
    brief_task_id = None
    trigger_brief = needs_a_look(payload.result) or bool(payload.findings)

    if trigger_brief:
        stream_id = await bus.publish(settings.REDIS_STREAM_WORK_ORDERS, event_dict)
        task = assemble_brief.apply_async(args=["inspection_complete", tenant.own_brief(current_user, event_dict)], countdown=0)
        brief_task_id = task.id
    else:
        stream_id = await bus.publish(settings.REDIS_STREAM_INSPECTIONS, event_dict)

    await asyncio.to_thread(
        lambda sid=stream_id: db.table("operational_events")
        .update({"redis_stream_id": sid})
        .eq("event_id", payload.event_id)
        .execute()
    )

    # Correlate with other events for same asset
    await bus.correlate_events(payload.asset_id, str(payload.event_id), payload.occurred_at, db)

    await bus.mark_seen(
        payload.asset_id, payload.event_type, business_id=f"{payload.asset_id}:{payload.inspection_type}", content=content
    )

    log.info("events.inspection_complete_ingested", event_id=payload.event_id, asset_id=payload.asset_id,
             result=payload.result, edge_id=edge_id, brief_triggered=trigger_brief)
    return {
        "status": "accepted",
        "event_id": payload.event_id,
        **_no_field(payload),
        "stream_entry_id": stream_id,
        "edge_id": edge_id,
        "quarantine_item_id": quarantine_item_id,
        "brief_task_id": brief_task_id,
    }


@router.get("/plant-state/{site_id}", summary="Get current plant operating state for a site")
async def get_plant_state_endpoint(
    site_id: str,
    current_user: CurrentUserDep,
    db: DbDep,
    redis: RedisDep,
    settings: SettingsDep,
) -> dict:
    """Returns the active plant operating state for the operator dashboard banner."""
    site_id = site_scope(current_user, site_id)  # admin: any site; others: only their own
    bus = EventBusService(redis, settings)
    state = await bus.get_plant_state(site_id, db)
    # Who set it and when, for the "Set by … · when" line. No row (or an expired one) means the site
    # is on its configured default, which nobody set.
    latest = await asyncio.to_thread(
        lambda: db.table("plant_operating_states")
        .select("state, set_by, set_at, expires_at")
        .eq("site_id", site_id)
        .order("set_at", desc=True)
        .limit(1)
        .execute()
    )
    row = (latest.data or [None])[0]
    if not row or row.get("state") != state:
        return {"site_id": site_id, "site_name": tenant.SITE_NAMES.get(site_id), "state": state, "set_by": None, "set_at": None, "expires_at": None}
    return {
        "site_id": site_id,
        "site_name": tenant.SITE_NAMES.get(site_id),
        "state": state,
        "set_by": await display_name(db, row.get("set_by")) or row.get("set_by"),
        "set_at": row.get("set_at"),
        "expires_at": row.get("expires_at"),
    }


# Only work orders carry `priority` in their payload; every other type's priority follows from what it
# is. One derivation for the list, the summary and the detail page, so they cannot disagree.
EVENT_PRIORITIES = ("critical", "high", "normal", "low")


def event_priority(event_type: str | None, payload: dict | None) -> str:
    p = payload or {}
    if event_type == "ptw_generated":
        return "critical"  # published to the brief stream at critical priority (`ingest_ptw`)
    if event_type == "alarm_acknowledged":
        return urgency(p.get("severity") or "not given")
    if event_type == "inspection_complete":
        return "high" if needs_a_look(p.get("result")) else "normal"  # it triggers a brief (`ingest_inspection_complete`)
    return urgency(p.get("priority"))


def _matches_text(event: dict, q: str | None) -> bool:
    """Free-text match on what a row shows: id, asset, type, and the payload's text (its description)."""
    if not q:
        return True
    payload = event.get("payload") or {}
    hay = " ".join([
        event.get("event_id") or "", event.get("asset_id") or "", (event.get("event_type") or "").replace("_", " "),
        *(v for v in payload.values() if isinstance(v, str)),
    ]).lower()
    return q.lower() in hay


def _events_query(db, current_user: dict, columns: str, event_type: str | None, since: str | None, *, count: bool = False):
    """The feed's one scoped read: the caller's site (and the showcase sites when visible), newest first."""
    query = (
        db.table("operational_events")
        .select(columns, count="exact" if count else None)
        .order("occurred_at", desc=True)
        .order("event_id")  # a tie-break, so a page boundary never repeats or skips a row
    )
    if event_type:
        query = query.eq("event_type", event_type)
    if since:
        query = query.gte("occurred_at", since)
    query = tenant.pin_site(query, current_user, site_scope(current_user, None))
    return tenant.scope_site(query, current_user)


def _scan_events(db, current_user: dict, event_type: str | None = None, since: str | None = None) -> list[dict]:
    """Every visible event, for filters a column cannot answer (derived priority, payload text).

    shortcut: filters and counts in Python over every visible row (hundreds today); store priority in
    a column and page in SQL once the table reaches tens of thousands of events.
    """
    rows: list[dict] = []
    while True:
        batch = (
            _events_query(db, current_user, _FEED_COLUMNS, event_type, since)
            .range(len(rows), len(rows) + 999)
            .execute()
            .data or []
        )
        rows += batch
        if not batch or len(batch) < 1000:
            return rows


_FEED_COLUMNS = "event_id,event_type,event_subtype,asset_id,site_id,occurred_at,payload"


def _parse_since(occurred_after: str | None) -> str | None:
    if not occurred_after:
        return None
    # Parsed, not passed through: the value lands in a PostgREST filter.
    try:
        return datetime.fromisoformat(occurred_after.replace("Z", "+00:00")).isoformat()
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="occurred_after must be an ISO 8601 time"
        ) from None


async def _acknowledged_ids(db, user_id: str | None, event_ids: list[str]) -> set[str]:
    """The events among `event_ids` the caller has acknowledged (`acknowledge_event` writes one audit row each)."""
    if not user_id or not event_ids:
        return set()
    rows = await asyncio.to_thread(
        lambda: db.table("audit_log")
        .select("entity_id")
        .eq("action", "brief_acknowledged")
        .eq("entity_type", "event")
        .eq("performed_by", user_id)
        .in_("entity_id", event_ids)
        .execute()
    )
    return {r["entity_id"] for r in (rows.data or [])}


@router.get("/", summary="List operational events")
async def list_events(
    current_user: CurrentUserDep,
    db: DbDep,
    event_type: str | None = Query(None),
    priority: str | None = Query(None, pattern="^(critical|high|normal|low)$"),
    q: str | None = Query(None, max_length=100, description="Matches id, asset, type and the event's text"),
    occurred_after: str | None = Query(None, max_length=40, description="ISO 8601; only events at or after it"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0, le=10_000_000),
) -> dict:
    """Returns the paginated event feed used by the operational-events workspace."""
    since = _parse_since(occurred_after)
    q = (q or "").strip() or None
    if priority or q:
        # Priority is derived and the text lives in the payload, so these filters need every row.
        scanned = await asyncio.to_thread(_scan_events, db, current_user, event_type, since)
        matched = [e for e in scanned if _matches_text(e, q) and (
            not priority or event_priority(e.get("event_type"), e.get("payload")) == priority)]
        total, page = len(matched), matched[offset:offset + limit]
    else:
        try:
            result = await asyncio.to_thread(
                lambda: _events_query(db, current_user, _FEED_COLUMNS, event_type, since, count=True)
                .range(offset, offset + limit - 1)
                .execute()
            )
            total, page = result.count or 0, result.data or []
        except APIError as exc:
            if offset == 0 or not is_range_past_end(exc):
                raise
            # A range past the last row is PostgREST's PGRST103 (416): an empty page with the real
            # total, as the audit log does, not a 500.
            head = await asyncio.to_thread(
                lambda: _events_query(db, current_user, "event_id", event_type, since, count=True).range(0, 0).execute()
            )
            total, page = head.count or 0, []
    acked = await _acknowledged_ids(db, current_user.get("user_id"), [e["event_id"] for e in page if e.get("event_id")])
    items = [
        {**e, "priority": event_priority(e.get("event_type"), e.get("payload")), "acknowledged": e.get("event_id") in acked}
        for e in page
    ]
    return {"items": items, "total": total, "limit": limit, "offset": offset}


SUMMARY_DAYS = 14


@router.get("/summary", summary="Event counts by priority, type and day")
async def event_summary(
    current_user: CurrentUserDep,
    db: DbDep,
    event_type: str | None = Query(None),
    priority: str | None = Query(None, pattern="^(critical|high|normal|low)$"),
    q: str | None = Query(None, max_length=100),
    tz_offset: int = Query(0, ge=-840, le=840, description="The viewer's UTC offset in minutes east (IST is 330), so days are theirs"),
) -> dict:
    """Facet counts for the feed's filter tabs and its daily-volume chart, over every visible event.

    Each facet counts under the OTHER active filters (the priority counts follow the type and search,
    the type counts follow the priority and search), so a tab's number is what clicking it shows. The
    chart follows all three. Days are the viewer's calendar days (`tz_offset`, UTC without it) and end
    today, so a quiet week shows as quiet and the Overview and Events charts count a day alike."""
    q = (q or "").strip() or None
    rows = await asyncio.to_thread(_scan_events, db, current_user)
    for e in rows:
        e["priority"] = event_priority(e.get("event_type"), e.get("payload"))
    texty = [e for e in rows if _matches_text(e, q)]
    by_priority = Counter(e["priority"] for e in texty if not event_type or e["event_type"] == event_type)
    by_type = Counter(e["event_type"] for e in texty if not priority or e["priority"] == priority)

    shift = timedelta(minutes=tz_offset)
    today = (datetime.now(UTC) + shift).date()
    days = [(today - timedelta(days=SUMMARY_DAYS - 1 - i)).isoformat() for i in range(SUMMARY_DAYS)]
    daily: dict[str, Counter] = {d: Counter() for d in days}
    for e in texty:
        if (event_type and e["event_type"] != event_type) or (priority and e["priority"] != priority):
            continue
        day = (datetime.fromisoformat(e["occurred_at"].replace("Z", "+00:00")).astimezone(UTC) + shift).date().isoformat()
        if day in daily:
            daily[day][e["priority"]] += 1
    return {
        "total": len(rows),
        "by_priority": dict(by_priority),
        "by_type": dict(by_type),
        "daily": [{"day": d, **daily[d]} for d in days],
    }


_PERSON_KEY = re.compile(r"_(id|by)$")


@router.get("/{event_id}", summary="Get event with correlated event IDs")
async def get_event(
    event_id: str,
    current_user: CurrentUserDep,
    db: DbDep,
) -> dict:
    """Returns an operational event with its correlated events, priority, the caller's acknowledgement,
    the brief it triggered (when the caller may open it) and the people its payload names."""
    result = await asyncio.to_thread(
        lambda: db.table("operational_events")
        .select("event_id, event_type, event_subtype, asset_id, site_id, occurred_at, payload, compound_event_id, redis_stream_id, received_at")
        .eq("event_id", event_id)
        .execute()
    )
    site = site_scope(current_user, None)
    if not result.data or not tenant.on_visible_site(current_user, result.data[0].get("site_id"), site):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Event '{event_id}' not found")

    event = result.data[0]
    payload = event.get("payload") or {}
    user_id = current_user.get("user_id")

    async def correlated() -> list[dict]:
        if not event.get("compound_event_id"):
            return []
        corr = await asyncio.to_thread(
            lambda: db.table("operational_events")
            .select("event_id, event_type, occurred_at")
            .eq("compound_event_id", event["compound_event_id"])
            .neq("event_id", event_id)
            .order("occurred_at")
            .execute()
        )
        return corr.data or []

    async def briefs() -> list[dict]:
        rows = await asyncio.to_thread(
            lambda: db.table("briefs")
            .select("brief_id, recipient_user_id, requires_countersignature, created_at")
            .eq("trigger_event_id", event_id)
            .order("created_at")
            .execute()
        )
        return rows.data or []

    async def ack() -> dict | None:
        if not user_id:
            return None
        rows = await asyncio.to_thread(
            lambda: db.table("audit_log")
            .select("timestamp")
            .eq("action", "brief_acknowledged")
            .eq("entity_type", "event")
            .eq("entity_id", event_id)
            .eq("performed_by", user_id)
            .limit(1)
            .execute()
        )
        return (rows.data or [None])[0]

    people_ids = [v for k, v in payload.items() if isinstance(v, str) and _PERSON_KEY.search(k)]
    corr, triggered, my_ack, people = await asyncio.gather(
        correlated(), briefs(), ack(), display_names(db, [*people_ids, user_id]),
    )

    recipients = _brief_recipients(current_user)
    # The caller's own brief first; otherwise one they may open (a PTW brief is open to staff).
    readable = [b for b in triggered if _may_read(b, current_user)]
    mine = next((b for b in readable if b.get("recipient_user_id") in recipients), None)
    brief = mine or (readable[0] if readable else None)
    # Mirrors `acknowledge_event`: staff or a recipient, never on a public record, and the demo account only
    # on the showcase plant.
    group = tenant.site_group(event.get("site_id"))
    can_ack = (
        my_ack is None and (tenant.has_role(current_user, *_INGEST_ROLES) or mine is not None)
        and (group == "demo" if tenant.is_demo_user(current_user) else group != "public")
    )

    return {
        **event,
        "priority": event_priority(event.get("event_type"), payload),
        "site_name": tenant.SITE_NAMES.get(event.get("site_id") or ""),
        "correlated_event_ids": [c["event_id"] for c in corr],
        "correlated_events": corr,
        "brief_id": brief["brief_id"] if brief else None,
        "acknowledged": my_ack is not None,
        "acknowledged_at": my_ack["timestamp"] if my_ack else None,
        "acknowledged_by": (people.get(user_id) or user_id) if my_ack else None,
        "can_ack": can_ack,
        "people": {uid: people[uid] for uid in people_ids if uid in people},
    }


@router.post("/{event_id}/ack", summary="Acknowledge receipt of a brief")
async def acknowledge_event(
    event_id: str,
    payload: EventAck,
    current_user: CurrentUserDep,
    db: DbDep,
) -> dict:
    """
    Records cryptographically signed acknowledgment of a proactive brief.
    Audit trail: what knowledge was available, when delivered, confirmed by whom.

    Who, in what role, when and the signature are all produced here from the verified token and the
    server clock. The body's `user_id`, `role`, `acknowledged_at` and `signature` are ignored: the
    audit trail the compliance role reads must not show acknowledgements the named person never made.
    """
    user_id = current_user.get("user_id", "unknown")
    await tenant.guard_row(db, current_user, "operational_events", event_id)

    # Each ack is a server-signed audit row, so it needs an event that exists on the caller's site
    # (same 404 as `get_event`) and a caller with a stake in it: staff, or the recipient of a brief
    # that event triggered. Otherwise any role could mint unlimited signed rows for any id.
    site = site_scope(current_user, None)
    event = await asyncio.to_thread(
        lambda: db.table("operational_events")
        .select("event_id, site_id")
        .eq("event_id", event_id)
        .limit(1)
        .execute()
    )
    if not event.data or not tenant.on_visible_site(current_user, event.data[0].get("site_id"), site):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Event '{event_id}' not found")
    if not tenant.has_role(current_user, *_INGEST_ROLES):
        brief = await asyncio.to_thread(
            lambda: db.table("briefs")
            .select("brief_id")
            .eq("trigger_event_id", event_id)
            .in_("recipient_user_id", _brief_recipients(current_user))
            .limit(1)
            .execute()
        )
        if not brief.data:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not a recipient of this event.")

    # Idempotent: one acknowledgement per user per event, a repeat returns the first.
    # ponytail: check-then-insert, so two simultaneous first acks can both write; a unique index
    # on audit_log would close that and is a schema change.
    prior = await asyncio.to_thread(
        lambda: db.table("audit_log")
        .select("id")
        .eq("action", "brief_acknowledged")
        .eq("entity_id", event_id)
        .eq("performed_by", user_id)
        .limit(1)
        .execute()
    )
    if prior.data:
        return {"status": "acknowledged", "event_id": event_id, "user_id": user_id, "repeat": True}

    now = datetime.now(UTC).isoformat()
    signature = _sign_acknowledgment(app_settings.APP_SECRET_KEY, event_id, user_id, "acknowledged", now)
    await asyncio.to_thread(
        lambda: db.table("audit_log").insert({
            "action": "brief_acknowledged",
            "entity_type": "event",
            "entity_id": event_id,
            "performed_by": user_id,
            "details": {
                "event_id": event_id,
                "timestamp": now,
                "signature": signature,
                "signature_alg": "HMAC-SHA256",
                "role": current_user.get("role"),
                "notes": payload.notes,
            },
        }).execute()
    )
    log.info("events.brief_acknowledged", event_id=event_id, user_id=user_id)
    return {"status": "acknowledged", "event_id": event_id, "user_id": user_id}
