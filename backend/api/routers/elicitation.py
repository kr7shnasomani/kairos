"""
Elicitation Engine router — Layer 6: Tacit Knowledge Elicitation.
Triggers graph-derived micro-interviews at work order closeout and routes
operator responses into quarantine for human review and graph promotion.
"""

import asyncio
import hashlib
import json
import re
from datetime import UTC, date, datetime, timedelta
from pathlib import PurePosixPath
from typing import Any

import shortuuid
import structlog
from fastapi import APIRouter, Depends, Form, HTTPException, status
from pydantic import BaseModel, Field, field_validator
from temporalio.client import WorkflowFailureError
from temporalio.common import WorkflowIDReusePolicy
from temporalio.exceptions import WorkflowAlreadyStartedError
from temporalio.service import RPCError, RPCStatusCode

from api.config import get_settings
from api.dependencies import (
    CurrentUserDep,
    DbDep,
    OffboardingSessionIdDep,
    QuarantineItemIdDep,
    SettingsDep,
    TemporalDep,
    demo_answer_cap,
    demo_llm_budget,
    demo_upload_cap,
    require_role,
    site_scope,
)
from api.dsql import every_row
from api.models.document import AnswerInfoRequest
from api.services import tenant
from api.services.info_requests import may_answer, save_answer, waiting_for
from api.services.interviews import ELICITATION_QUEUE, interview_reasons, session_waits, start_interview
from api.services.timeline import as_utc, phone_time
from api.services.uploads import ReceivedFileDep, UploadLinkRequest, upload_link

log = structlog.get_logger(__name__)
_AUDIO_TYPES = frozenset({"audio/wav", "audio/x-wav", "audio/wave", "audio/webm", "audio/ogg", "audio/mpeg", "audio/mp3", "audio/mp4", "audio/x-m4a", "audio/aac"})


def _audio_type(content_type: str | None) -> str | None:
    """The allow-listed audio type (parameters such as `;codecs=opus` dropped), or None for anything
    else. The client's value was stored verbatim before; a non-audio file is now refused outright."""
    base = (content_type or "").split(";", 1)[0].strip().lower()
    return base if base in _AUDIO_TYPES else None


async def _site_of(db, asset_id: str | None) -> str | None:
    rows = await asyncio.to_thread(
        lambda: db.table("assets").select("site_id").eq("asset_id", asset_id or "").limit(1).execute()
    )
    return rows.data[0].get("site_id") if rows.data else None


async def _guard_site(db, user: dict, asset_id: str | None, missing: str) -> None:
    """404 when the asset sits on a site the caller cannot see; the answer does not say which.

    Elicitation is outside OPA's site checks (opa.py), so each handler applies the token's site here.
    An asset with no site row fails closed for a site-pinned caller.
    """
    pinned = site_scope(user, None)
    if pinned is None:
        return
    if not tenant.on_visible_site(user, await _site_of(db, asset_id), pinned):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=missing)


async def _session(db, user: dict, work_order_id: str) -> dict:
    """The work order's latest micro-interview, or 404 when it has none or it is on another site."""
    missing = f"No elicitation session found for work order '{work_order_id}'"
    result = await asyncio.to_thread(
        lambda: db.table("elicitation_sessions")
        .select("session_id, work_order_id, asset_id, questions, status, created_at")
        .eq("work_order_id", work_order_id)
        .order("created_at", desc=True)
        .limit(1)
        .execute()
    )
    if not result.data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=missing)
    session = result.data[0]
    await _guard_site(db, user, session.get("asset_id"), missing)
    return session


async def _prior_result(temporal, workflow_id: str) -> dict | None:
    """The result of an earlier submission with this id, or None when there was none or it failed."""
    try:
        return await temporal.get_workflow_handle(workflow_id).result()
    except RPCError as exc:
        if exc.status == RPCStatusCode.NOT_FOUND:
            return None
        raise
    except WorkflowFailureError:
        return None

router = APIRouter()

# Staff who administer off-boarding programmes. Anyone else may see a programme only if they are
# the person being offboarded (see `_require_staff_or_subject`).
_STAFF_ROLES = frozenset({"engineer", "reliability", "admin"})

_UNSAFE_PATH_CHARS = re.compile(r"[^A-Za-z0-9._-]")


def _safe_segment(value: str | None, default: str) -> str:
    """One storage-path segment from a client-supplied name: base name only, `[A-Za-z0-9._-]`.

    The API may write anywhere in the bucket, so a name like
    `../../x` must never reach the object path. Leading dots are stripped so `..` and hidden names
    collapse to the default.
    """
    base = PurePosixPath((value or "").replace("\\", "/")).name
    return _UNSAFE_PATH_CHARS.sub("_", base).lstrip(".")[:100] or default


def _is_subject(session: dict, user: dict) -> bool:
    """Is `user` the person this programme is about? Matched on id, or on e-mail as a fallback."""
    uid = user.get("user_id")
    email = (user.get("email") or "").lower()
    return bool(uid and session.get("personnel_id") == uid) or bool(
        email and (session.get("personnel_email") or "").lower() == email
    )


def _is_staff_or_subject(session: dict, user: dict) -> bool:
    return tenant.has_role(user, *_STAFF_ROLES) or _is_subject(session, user)


async def _plants_of(db, sessions: list[dict]) -> dict[str, set[str]]:
    """The site each of these programmes belongs to: that of whoever started it, else where the person had worked by
    then. A job recorded later does not count, or a plant could open a programme by naming its person on one."""
    started, jobs = await asyncio.gather(
        asyncio.to_thread(lambda: db.table("audit_log").select("entity_id, site_id:details->>site_id").eq("action", "offboarding_programme_created")
                          .in_("entity_id", [s["id"] for s in sessions]).execute()),
        asyncio.to_thread(lambda: every_row(
            db.table("operational_events").select("site_id, received_at, person:payload->>assigned_technician_id").eq("event_type", "work_order_created")
            .in_("payload->>assigned_technician_id", sorted({s["personnel_id"] for s in sessions})).order("event_id"))),
    )
    by_start = {r["entity_id"]: {r["site_id"]} for r in started.data or [] if r["site_id"]}
    return {s["id"]: by_start.get(s["id"]) or {
        j["site_id"] for j in jobs if j["person"] == s["personnel_id"] and as_utc(j["received_at"]) <= as_utc(s["created_at"])
    } for s in sessions}


async def _at_own_plant(db, sessions: list[dict], user: dict) -> list[dict]:
    """Those of these programmes that staff of one plant may see: another plant's hold a name and a retirement date.
    One that names no site is shown to all staff, like every other record without one."""
    if user.get("role") in ("admin", "demo") or not sessions:
        return sessions
    own, plants = user.get("site_id"), await _plants_of(db, sessions)
    return [s for s in sessions if _is_subject(s, user) or bool(own) and (
        not plants[s["id"]] or any(tenant.on_visible_site(user, p, own) for p in plants[s["id"]]))]


async def _require_staff_or_subject(db, session: dict, user: dict) -> None:
    """403 unless the caller is staff or the person being offboarded, 404 for another plant's. Programme rows carry the
    person's e-mail and retirement date, and completing an item ends the knowledge-capture interview."""
    if not _is_staff_or_subject(session, user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Off-boarding programmes are restricted to staff and the person concerned.",
        )
    if not await _at_own_plant(db, [session], user):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Session '{session['id']}' not found")


class ElicitationTriggerRequest(BaseModel):
    work_order_id: str = Field(..., min_length=1, max_length=128)
    asset_id: str = Field(..., min_length=1, max_length=128)
    failure_code: str = Field(..., min_length=1, max_length=128)
    equipment_class: str = Field(..., max_length=128)
    resolution_time_hours: float = Field(0.0, ge=0, le=100_000)
    novel_troubleshooting: bool = False
    # Accepted for older clients and ignored: the interview records the authenticated caller.
    triggered_by: str | None = Field(None, max_length=128)


class ElicitationAnswer(BaseModel):
    """
    One answer in a micro-interview.

    Typed explicitly because the previous `list[dict[str, str]]` gave callers no contract: an
    integer index produced `"Input should be a valid string"` pointing at a key the caller had
    invented, with nothing to say what the real key was. `question` carries the question *text*
    (the questions are a `string[]`, so the text is the identifier); `question_index` is accepted
    as an alternative for callers that held the position instead.
    """

    answer: str = Field(..., max_length=4000)
    question: str | None = Field(None, max_length=1000)
    question_index: int | None = Field(None, ge=0)


class ElicitationResponseRequest(BaseModel):
    responses: list[ElicitationAnswer] = Field(..., min_length=1, max_length=50)
    # Accepted for older clients and ignored: the submitter is always the authenticated user.
    submitted_by: str | None = None
    # One id per interview, made by the client. A retry or an offline replay sends the same id, and
    # the server answers it with the first submission's result instead of filing the answers twice.
    submission_id: str | None = Field(None, pattern=r"^[A-Za-z0-9-]{8,64}$")


@router.post("/trigger", dependencies=[Depends(demo_llm_budget)], summary="Trigger micro-interview if elicitation conditions are met")
async def trigger_elicitation(
    payload: ElicitationTriggerRequest,
    db: DbDep,
    temporal: TemporalDep,
    current_user: dict = Depends(require_role("engineer", "reliability", "admin")),
) -> dict:
    """Starts a short interview about a finished job, if the job was unusual: a rare failure, a repair slower
    than nine in ten of its kind, or one the technician marked as new.
    """
    tenant.guard_asset(current_user, payload.asset_id)
    await tenant.guard_work_order(db, current_user, payload.work_order_id)
    await _guard_site(db, current_user, payload.asset_id, f"Asset '{payload.asset_id}' not found")
    # A new session becomes the work order's latest, so it would replace an interview still waiting
    # for its answers (the technician's questions changed under them).
    if await session_waits(db, payload.work_order_id):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This work order already has an open interview.")

    reasons, technician = await interview_reasons(
        db, site_id=await _site_of(db, payload.asset_id), asset_id=payload.asset_id, work_order_id=payload.work_order_id, failure_code=payload.failure_code,
        hours=payload.resolution_time_hours, novel=payload.novel_troubleshooting,
    )
    if not reasons:
        return {"triggered": False, "reasons": [], "message": "No elicitation conditions met"}

    workflow_id = f"elicitation-{payload.work_order_id}-{shortuuid.uuid()[:6]}"
    await start_interview(
        temporal, workflow_id=workflow_id, work_order_id=payload.work_order_id, asset_id=payload.asset_id,
        failure_code=payload.failure_code, addressee=technician or current_user.get("user_id", "unknown"),
    )

    log.info("elicitation.triggered",
             work_order_id=payload.work_order_id,
             workflow_id=workflow_id,
             reasons=reasons)
    return {"triggered": True, "workflow_id": workflow_id, "reasons": reasons}


@router.get("/waiting", summary="Interviews and reviewer questions waiting for the signed-in person")
async def list_waiting(current_user: CurrentUserDep, db: DbDep) -> dict:
    """What the caller still has to answer: interviews about their own jobs (or their site's, when the job
    named no technician), and questions a reviewer asked about something they sent."""
    interviews, info_requests = await asyncio.gather(_open_interviews(db, current_user), waiting_for(db, current_user))
    return {"interviews": interviews, "info_requests": info_requests}


async def _open_interviews(db, user: dict) -> list[dict]:
    """Interviews with questions ready, addressed like a brief: to the person, or to their site. The demo
    is one shared login over a plant whose people cannot sign in, so it is offered every showcase one."""
    query = db.table("elicitation_sessions").select("work_order_id, asset_id, questions, created_at").eq("status", "questions_ready")
    if tenant.is_demo_user(user):
        query = query.like("asset_id", f"{tenant.DEMO_PREFIX}*")
    else:
        query = query.in_("triggered_by", [user.get("user_id", ""), *([f"site-{s}"] if (s := user.get("site_id")) else [])])
    found = await asyncio.to_thread(lambda: query.order("created_at", desc=True).limit(20).execute())
    latest = {}  # answering a work order answers its latest interview, so an older one is not offered
    for row in found.data or []:
        latest.setdefault(row["work_order_id"], row)
    return [
        {**{k: r.get(k) for k in ("work_order_id", "asset_id", "created_at")}, "question_count": len(r.get("questions") or [])}
        for r in latest.values()
    ]


@router.post("/info-requests/{item_id}/answer", summary="Answer a reviewer's question about something you sent")
async def answer_info_request(
    item_id: QuarantineItemIdDep, payload: AnswerInfoRequest, current_user: CurrentUserDep, db: DbDep,
) -> dict:
    """Only the person who sent the item may answer. The answer is kept on the item, which stays in review."""
    await tenant.guard_row(db, current_user, "quarantine_items", item_id)
    found = await asyncio.to_thread(
        lambda: db.table("quarantine_items").select("item_id, asset_id, submitted_by, review_status, session_context")
        .eq("item_id", item_id).execute()
    )
    # The same answer for someone else's item as for a missing one.
    if not found.data or not may_answer(found.data[0], current_user):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Quarantine item '{item_id}' not found")
    user_id = current_user.get("user_id", "unknown")
    await save_answer(db, found.data[0], user_id, payload.answer)
    await asyncio.to_thread(
        lambda: db.table("audit_log").insert({
            "action": "quarantine_info_answered", "entity_type": "quarantine_item", "entity_id": item_id,
            "performed_by": user_id, "details": {"asset_id": found.data[0].get("asset_id")},
        }).execute()
    )
    log.info("quarantine.info_answered", item_id=item_id)
    return {"status": "answered", "item_id": item_id}


@router.get("/{work_order_id}/questions", summary="Return generated questions for mobile delivery")
async def get_questions(
    work_order_id: str,
    current_user: CurrentUserDep,
    db: DbDep,
) -> dict:
    """The questions for a job. `status` is `pending` while they are still being written."""
    session = await _session(db, current_user, work_order_id)
    return {
        "session_id": session["session_id"],
        "work_order_id": session["work_order_id"],
        "asset_id": session["asset_id"],
        "status": session["status"],
        "questions": session["questions"],
        "created_at": session["created_at"],
    }


@router.post("/{work_order_id}/responses", summary="Submit Q&A responses into quarantine")
async def submit_responses(
    work_order_id: str,
    payload: ElicitationResponseRequest,
    current_user: CurrentUserDep,
    db: DbDep,
    temporal: TemporalDep,
) -> dict:
    """Sends the answers to review. `submission_id` makes a retry safe: the same one is stored once."""
    # Answers belong to an interview: with no session there is no question to answer, and the row
    # would be filed with no asset, which reads as the real plant.
    session = await _session(db, current_user, work_order_id)
    asset_id = session.get("asset_id") or ""
    tenant.guard_asset(current_user, asset_id)
    questions = session.get("questions") or []
    if session.get("status") == "pending" or not questions:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="The interview questions are not ready yet.")
    if any(r.question_index is not None and r.question_index >= len(questions) for r in payload.responses):
        raise HTTPException(status_code=422, detail=f"question_index must be below {len(questions)}.")

    workflow_id = f"elicitation-store-{work_order_id}-{payload.submission_id or shortuuid.uuid()[:6]}"
    if payload.submission_id and (prior := await _prior_result(temporal, workflow_id)) is not None:
        return prior
    if session.get("status") == "completed":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This interview has already been answered.")
    try:
        result: dict[str, Any] = await temporal.execute_workflow(
            "StoreElicitationResponseWorkflow",
            {
                "work_order_id": work_order_id,
                "asset_id": asset_id,
                # Workflow input must be plain JSON, not Pydantic models.
                "responses": [r.model_dump(exclude_none=True) for r in payload.responses],
                "submitted_by": current_user.get("user_id", "unknown"),
                "questions": questions,
                "session_id": session["session_id"],
            },
            id=workflow_id,
            id_reuse_policy=WorkflowIDReusePolicy.ALLOW_DUPLICATE_FAILED_ONLY,
            task_queue=ELICITATION_QUEUE,
        )
    except WorkflowAlreadyStartedError:
        # The same submission is already running (a retry raced the first request): share its result.
        result = await temporal.get_workflow_handle(workflow_id).result()
    if result.get("status") == "already_answered":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This interview has already been answered.")

    log.info("elicitation.responses_submitted",
             work_order_id=work_order_id,
             item_id=result.get("item_id"))
    return result


@router.get("/{work_order_id}/voice", summary="What a voice note for this work order or tag is filed against")
async def get_voice_target(
    work_order_id: str,
    current_user: CurrentUserDep,
    db: DbDep,
) -> dict:
    """The asset a voice note on `work_order_id` would be filed against, by the same resolution the
    upload uses, so the page can say a tag is unknown before anyone records."""
    return {"work_order_id": work_order_id, "asset_id": await _voice_asset(db, current_user, work_order_id)}


async def _voice_asset(db, user: dict, work_order_id: str) -> str:
    """The asset a work-order id or tag resolves to on a site the caller can see, else 404."""
    asset_id = await tenant.work_order_asset(db, work_order_id, user, site_scope(user, None))
    missing = f"No work order or asset '{work_order_id}'."
    if not asset_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=missing)
    await _guard_site(db, user, asset_id, missing)
    return asset_id


@router.post("/upload-link", dependencies=[Depends(demo_upload_cap)], summary="One-time link to send a big voice note straight to storage")
async def voice_upload_link(payload: UploadLinkRequest, current_user: CurrentUserDep, db: DbDep, settings: SettingsDep) -> dict:
    """PUT the audio to `url` with `headers`, then call `/elicitation/{work_order_id}/voice` with `upload_id` in place of `file`."""
    return await upload_link(current_user, db, settings, payload.size)


@router.post(
    "/{work_order_id}/voice", dependencies=[Depends(demo_llm_budget), Depends(demo_upload_cap)],
    summary="Ingest voice note — transcribe via Whisper, route to quarantine",
    status_code=status.HTTP_202_ACCEPTED,
)
async def ingest_voice_note(
    work_order_id: str,
    file: ReceivedFileDep,
    submitted_by: str | None = Form(None),  # ignored: the submitter is the authenticated user
    recorded_at: datetime | None = Form(None, description="When it was recorded, if it waited on the phone (ISO 8601)"),
    device_transcript: str | None = Form(
        None, max_length=20_000, description="A draft of the text the phone wrote itself. Used only if the transcription here fails for good"),
    current_user: CurrentUserDep = None,
    db: DbDep = None,
) -> dict:
    """Stores a voice note, turns it into text in the background and sends the text to review. The work order or
    tag must be one Kairos knows.
    """
    settings = get_settings()
    submitted_by = current_user.get("user_id", "unknown")
    content_type = _audio_type(file.content_type)
    if content_type is None:
        raise HTTPException(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="Upload an audio file: WAV, MP3, M4A, AAC, OGG or WEBM.",
        )
    # The note is filed against what the tag resolves to, so a tag that resolves to nothing, or to an
    # asset on another site, is refused before anything is stored or transcribed.
    asset_id = await _voice_asset(db, current_user, work_order_id)
    tenant.guard_asset(current_user, asset_id)  # a demo note must name a showcase asset

    # Reject oversized audio as early as the body allows: the declared size first, then a running
    # total over 1 MB chunks, so an oversized or unsized upload is never held in memory whole.
    max_bytes = settings.MAX_UPLOAD_MB * 1024 * 1024
    too_big = HTTPException(
        status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail=f"File exceeds the {settings.MAX_UPLOAD_MB} MB limit."
    )
    if file.size is not None and file.size > max_bytes:
        raise too_big
    chunks: list[bytes] = []
    total = 0
    while chunk := await file.read(1024 * 1024):
        total += len(chunk)
        if total > max_bytes:
            raise too_big
        chunks.append(chunk)
    audio_bytes = b"".join(chunks)
    sha256 = hashlib.sha256(audio_bytes).hexdigest()

    # SHA-256 dedup, per tag: a note whose tag was corrected after its first send still reaches the right one. And per
    # asset: two plants can both have a WO-1001, and the second one's note was not stored.
    existing = await asyncio.to_thread(
        lambda: db.table("quarantine_items")
        .select("item_id")
        .eq("session_context->>sha256", sha256)
        .eq("work_order_id", work_order_id)
        .eq("asset_id", asset_id)
        .limit(1)
        .execute()
    )
    if existing.data:
        return {
            "status": "duplicate",
            "item_id": existing.data[0]["item_id"],
            "message": "Identical audio already in quarantine",
        }

    safe_name = _safe_segment(file.filename, "audio.wav")
    storage_path = f"voice_notes/{_safe_segment(work_order_id, 'unknown')}/{sha256[:8]}_{safe_name}"
    try:
        await asyncio.to_thread(
            lambda: db.vault.upload(
                storage_path,
                audio_bytes,
                # Allow-listed: the client's content type was stored verbatim, so an "audio" upload
                # could be stored as text/html and served back as a page.
                {"content-type": content_type},
            )
        )
    except Exception as exc:
        if "Duplicate" not in str(exc) and "already exists" not in str(exc):
            raise
        log.info("elicitation.voice_note_already_in_storage", storage_path=storage_path)

    from workers.voice_transcription import transcribe_voice_note
    task = transcribe_voice_note.delay(
        work_order_id=work_order_id,
        asset_id=asset_id,
        storage_path=storage_path,
        sha256=sha256,
        submitted_by=submitted_by,
        filename=safe_name,
        recorded_at=phone_time(recorded_at),
        # Only when there is one: a worker still on the release before this does not know the argument.
        **({"device_transcript": draft} if (draft := (device_transcript or "").strip()) else {}),
    )

    log.info("elicitation.voice_note_queued",
             work_order_id=work_order_id,
             storage_path=storage_path,
             task_id=task.id)

    return {
        "status": "accepted",
        "work_order_id": work_order_id,
        "task_id": task.id,
        "storage_path": storage_path,
        "sha256": sha256,
        "message": "Voice note stored. Transcription and NER running asynchronously.",
    }


# =============================================================================
# Off-Boarding Interview Series (Task 31)
# =============================================================================

class OffboardingCreateRequest(BaseModel):
    personnel_id: str = Field(..., min_length=1, max_length=128)
    personnel_email: str = Field(..., min_length=3, max_length=254, pattern=r"^[^@\s]+@[^@\s]+$")
    retirement_date: date
    session_interval_days: int = Field(12, ge=1, le=90)

    @field_validator("retirement_date")
    @classmethod
    def _in_future(cls, value: date) -> date:
        # A programme for someone who has already left cannot hold a single session with them.
        if value <= datetime.now(UTC).date():
            raise ValueError("retirement_date must be in the future")
        return value


class OffboardingAnswer(BaseModel):
    question_index: int = Field(ge=0)
    answer: str = Field(max_length=4000)


class OffboardingResponseRequest(BaseModel):
    item_id: str  # UUID of offboarding_session_items row
    responses: list[OffboardingAnswer] = Field(max_length=20)
    submitted_by: str | None = None  # accepted and ignored: the submitter is the authenticated user


def _session_dates(start: datetime, retirement: date, sessions: int, interval_days: int) -> list[datetime]:
    """When each session runs: every `interval_days`, squeezed so the last lands before retirement.

    Sessions were scheduled `now + i * interval` with no look at the retirement date, so a late start
    put the last sessions after the expert had left. Fewer days than sessions keeps one per day and
    drops the rest (the families are ordered by how much of this person's work they cover)."""
    days_left = (retirement - start.date()).days  # >= 1: the request refuses a past date
    sessions = max(1, min(sessions, days_left))
    if sessions > 1:
        interval_days = min(interval_days, (days_left - 1) // (sessions - 1))
    return [start + timedelta(days=i * interval_days) for i in range(sessions)]


async def _guard_session(db, session_id: str, user: dict) -> None:
    """404 for an unknown programme, 403 unless `user` is staff or the person it is about."""
    result = await asyncio.to_thread(
        lambda: db.table("offboarding_sessions")
        .select("id, personnel_id, personnel_email, created_at")
        .eq("id", session_id)
        .maybe_single()
        .execute()
    )
    if not (result and result.data):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Session '{session_id}' not found")
    await _require_staff_or_subject(db, result.data, user)


@router.post("/offboarding", summary="Start off-boarding interview programme", status_code=status.HTTP_201_CREATED)
async def create_offboarding_programme(
    payload: OffboardingCreateRequest,
    db: DbDep,
    current_user: dict = Depends(require_role("engineer", "admin")),
) -> dict:
    """Plans a series of interviews for someone who is leaving, about the equipment they worked on most."""
    tenant.guard_person(current_user, payload.personnel_id)

    # Identify top equipment classes from this person's WO history
    wo_result = await asyncio.to_thread(
        lambda: tenant.scope_site(
            db.table("operational_events")
            .select("asset_id")
            .eq("event_type", "work_order_created")
            .filter("payload->>assigned_technician_id", "eq", payload.personnel_id),
            current_user,
        ).execute()
    )
    asset_ids = list({row["asset_id"] for row in (wo_result.data or []) if row.get("asset_id")})

    equipment_families: list[str] = []
    if asset_ids:
        assets_result = await asyncio.to_thread(
            lambda: db.table("assets")
            .select("asset_id, equipment_class")
            .in_("asset_id", asset_ids)
            .execute()
        )
        # Count by equipment_class, take top 6
        class_counts: dict[str, int] = {}
        for row in (assets_result.data or []):
            ec = (row.get("equipment_class") or "GENERAL").strip().upper()
            class_counts[ec] = class_counts.get(ec, 0) + 1
        equipment_families = [k for k, _ in sorted(class_counts.items(), key=lambda x: -x[1])][:6]

    # Pad to 6 with site-wide common classes if needed
    if len(equipment_families) < 6:
        all_assets = await asyncio.to_thread(
            lambda: tenant.scope(db.table("assets").select("equipment_class"), current_user, "asset_id").execute()
        )
        site_classes = [(r["equipment_class"] or "").strip().upper() for r in (all_assets.data or []) if r.get("equipment_class")]
        for cls in site_classes:
            if cls not in equipment_families:
                equipment_families.append(cls)
            if len(equipment_families) >= 6:
                break

    # Always have at least one family
    if not equipment_families:
        equipment_families = ["GENERAL"]
    now_utc = datetime.now(UTC)
    schedule = _session_dates(now_utc, payload.retirement_date, len(equipment_families), payload.session_interval_days)
    equipment_families = equipment_families[: len(schedule)]

    # Create offboarding_sessions row
    session_row = await asyncio.to_thread(
        lambda: db.table("offboarding_sessions").insert({
            "personnel_id": payload.personnel_id,
            "personnel_email": payload.personnel_email,
            "retirement_date": payload.retirement_date.isoformat(),
            "total_sessions": len(equipment_families),
            "session_interval_days": payload.session_interval_days,
            "status": "scheduled",
            "created_by": current_user.get("user_id", "unknown"),
        }).execute()
    )
    session_id = session_row.data[0]["id"]

    # Session 1 fires in 10s; the rest on their schedule.
    schedule[0] = now_utc + timedelta(seconds=10)
    # One insert for every item, so a failure part-way leaves no programme with some of its sessions.
    try:
        item_rows = await asyncio.to_thread(
            lambda: db.table("offboarding_session_items").insert([
                {"session_id": session_id, "session_number": i + 1, "equipment_family": family,
                 "scheduled_for": schedule[i].isoformat(), "status": "pending", "questions": []}
                for i, family in enumerate(equipment_families)
            ]).execute()
        )
    except Exception:
        await asyncio.to_thread(
            lambda: db.table("offboarding_sessions").update({"status": "cancelled"}).eq("id", session_id).execute()
        )
        raise

    from workers.offboarding import generate_offboarding_questions

    items_created = []
    for row in sorted(item_rows.data, key=lambda r: r["session_number"]):
        when = schedule[row["session_number"] - 1]
        # Only the first session is queued. The rest are days away and `generate_due_questions` starts
        # them: Redis hands a message held for longer than an hour to a worker again, every hour.
        if row["session_number"] == 1:
            generate_offboarding_questions.apply_async(args=[row["id"]], eta=when)
        items_created.append({"item_id": row["id"], "session_number": row["session_number"],
                              "equipment_family": row["equipment_family"], "scheduled_for": when.isoformat()})

    await asyncio.to_thread(
        lambda: db.table("audit_log").insert({
            "action": "offboarding_programme_created",
            "entity_type": "offboarding_session",
            "entity_id": session_id,
            "performed_by": current_user.get("user_id", "unknown"),
            "details": {"personnel_id": payload.personnel_id, "personnel_email": payload.personnel_email, "total_sessions": len(equipment_families),
                        "site_id": current_user.get("site_id")},
        }).execute()
    )

    log.info("offboarding.programme_created", session_id=session_id, personnel_id=payload.personnel_id, sessions=len(equipment_families))
    return {"session_id": session_id, "personnel_id": payload.personnel_id, "total_sessions": len(equipment_families), "items": items_created}


@router.get("/offboarding", summary="List all active off-boarding programmes")
async def list_offboarding_programmes(
    current_user: CurrentUserDep,
    db: DbDep,
) -> dict:
    """Interview programmes. Staff see those of their own plant; anyone else sees only their own."""
    result = await asyncio.to_thread(
        lambda: tenant.scope(
            db.table("offboarding_sessions")
            .select("id, personnel_id, personnel_email, retirement_date, total_sessions, status, created_at")
            .neq("status", "cancelled"),
            current_user, "personnel_id", nullable=True,
        ).order("created_at", desc=True).execute()
    )
    sessions = await _at_own_plant(db, [s for s in (result.data or []) if _is_staff_or_subject(s, current_user)], current_user)

    # Completed items for every programme in one query (it was one count query per programme).
    done: dict[str, int] = {}
    if sessions:
        completed = await asyncio.to_thread(
            lambda: db.table("offboarding_session_items")
            .select("session_id")
            .in_("session_id", [s["id"] for s in sessions])
            .eq("status", "completed")
            .execute()
        )
        for row in completed.data or []:
            done[row["session_id"]] = done.get(row["session_id"], 0) + 1
    items: list[dict[str, Any]] = [
        {**s, "sessions_completed": done.get(s["id"], 0),
         "completion_pct": round(100 * done.get(s["id"], 0) / max(s["total_sessions"], 1))}
        for s in sessions
    ]

    return {"items": items, "total": len(items)}


@router.get("/offboarding/{session_id}", summary="Get off-boarding programme detail with all session items")
async def get_offboarding_programme(
    session_id: OffboardingSessionIdDep,
    current_user: CurrentUserDep,
    db: DbDep,
) -> dict:
    """One programme and its sessions. Open to staff and to the person it is about."""
    # maybe_single(), not single(): single() raises PGRST116 on zero rows, which made the
    # 404 below unreachable and turned every unknown session into a 500.
    session_result = await asyncio.to_thread(
        lambda: db.table("offboarding_sessions").select("*").eq("id", session_id).maybe_single().execute()
    )
    if not (session_result and session_result.data):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Session '{session_id}' not found")
    await _require_staff_or_subject(db, session_result.data, current_user)

    items_result = await asyncio.to_thread(
        lambda: db.table("offboarding_session_items")
        .select("id, session_number, equipment_family, status, scheduled_for, completed_at")
        .eq("session_id", session_id)
        .order("session_number")
        .execute()
    )
    return {**session_result.data, "session_items": items_result.data or []}


@router.get("/offboarding/{session_id}/questions", summary="Return questions for all items in this off-boarding session")
async def get_offboarding_questions(
    session_id: OffboardingSessionIdDep,
    current_user: CurrentUserDep,
    db: DbDep,
) -> dict:
    """The questions of every session in a programme."""
    await _guard_session(db, session_id, current_user)
    items_result = await asyncio.to_thread(
        lambda: db.table("offboarding_session_items")
        .select("id, session_number, equipment_family, status, questions, scheduled_for")
        .eq("session_id", session_id)
        .order("session_number")
        .execute()
    )
    if not items_result.data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"No items found for session '{session_id}'")

    ready = [i for i in items_result.data if i["status"] == "questions_ready"]
    return {
        "session_id": session_id,
        "total_items": len(items_result.data),
        "items_ready": len(ready),
        "items": items_result.data,
    }


@router.post("/offboarding/{session_id}/responses", dependencies=[Depends(demo_answer_cap)],
             summary="Submit responses for an off-boarding session item")
async def submit_offboarding_responses(
    session_id: OffboardingSessionIdDep,
    payload: OffboardingResponseRequest,
    current_user: CurrentUserDep,
    db: DbDep,
) -> dict:
    """Sends the answers of one session to review. Open to staff and to the person the programme is about."""
    # The submitter is the authenticated user; `payload.submitted_by` is accepted and ignored.
    submitter = current_user.get("user_id", "unknown")
    # Only staff or the person being offboarded may answer or complete a programme item.
    await _guard_session(db, session_id, current_user)
    await tenant.guard_row(db, current_user, "offboarding_sessions", session_id)
    # Fetch the specific session item
    item_result = await asyncio.to_thread(
        lambda: db.table("offboarding_session_items")
        .select("id, session_number, equipment_family, questions, status")
        .eq("id", payload.item_id)
        .eq("session_id", session_id)
        .maybe_single()
        .execute()
    )
    if not (item_result and item_result.data):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Item '{payload.item_id}' not found in session '{session_id}'")

    item = item_result.data
    questions = item.get("questions") or []
    if any(r.question_index >= len(questions) for r in payload.responses):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail=f"This session has {len(questions)} questions.")
    # Claim the item before storing anything: only a `questions_ready` item takes answers, once.
    # The update is conditional, so two submissions racing for the same item store one answer set.
    claimed = await asyncio.to_thread(
        lambda: db.table("offboarding_session_items").update({
            "status": "completed",
            "completed_at": datetime.now(UTC).isoformat(),
        }).eq("id", payload.item_id).eq("status", "questions_ready").execute()
    )
    if item.get("status") != "questions_ready" or not claimed.data:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This session has already been answered." if item.get("status") == "completed"
            else "This session's questions are not ready yet.",
        )

    # Fetch session for personnel_id
    session_result = await asyncio.to_thread(
        lambda: db.table("offboarding_sessions")
        .select("id, personnel_id, total_sessions, status, created_at")
        .eq("id", session_id)
        .maybe_single()
        .execute()
    )
    session = (session_result.data if session_result else None) or {}

    plants = (await _plants_of(db, [session]))[session["id"]] if session else set()

    def _insert_answers():
        return db.table("quarantine_items").insert({
            # A showcase programme's answers hang off the showcase placeholder asset, so they are
            # recognised as showcase and never reach a real reviewer's queue.
            "asset_id": tenant.DEMO_GENERAL_ASSET if tenant.is_demo_id(session.get("personnel_id")) else None,
            "content": json.dumps([r.model_dump() for r in payload.responses]),
            "input_type": "offboarding_response",
            "submitted_by": submitter,
            "session_context": {
                "session_id": session_id,
                "site_id": next(iter(plants)) if len(plants) == 1 else None,  # whose reviewers see it
                "session_number": item["session_number"],
                "equipment_family": item["equipment_family"],
                "questions": item["questions"],
                "personnel_id": session.get("personnel_id", ""),
            },
        }).execute()

    try:
        quarantine_row = await asyncio.to_thread(_insert_answers)
    except Exception:
        # The answers were not stored: hand the item back so the expert can submit again.
        await asyncio.to_thread(
            lambda: db.table("offboarding_session_items").update({"status": "questions_ready", "completed_at": None})
            .eq("id", payload.item_id).execute()
        )
        raise
    item_id_q = quarantine_row.data[0]["item_id"]

    # Check if all items complete → mark programme completed
    remaining = await asyncio.to_thread(
        lambda: db.table("offboarding_session_items")
        .select("id", count="exact")
        .eq("session_id", session_id)
        .neq("status", "completed")
        .execute()
    )
    # Nothing wrote `in_progress`, so a real programme read "Scheduled" until its last session.
    programme_status = "completed" if (remaining.count or 0) == 0 else "in_progress"
    if session.get("status") != programme_status:
        await asyncio.to_thread(
            lambda: db.table("offboarding_sessions").update({"status": programme_status}).eq("id", session_id).execute()
        )

    log.info("offboarding.response_submitted", session_id=session_id, item_id=payload.item_id, quarantine_item_id=item_id_q)
    return {
        "quarantine_item_id": item_id_q,
        "session_id": session_id,
        "item_id": payload.item_id,
        "programme_completed": (remaining.count or 0) == 0,
    }
