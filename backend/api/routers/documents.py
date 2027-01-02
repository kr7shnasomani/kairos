"""
Documents router — Layer 2: Immutable Evidence Vault + Layer 3: Perception Engine.
Handles document ingestion into the vault, triggers the extraction pipeline,
and surfaces extraction status and results.
"""

import asyncio
import hashlib
import time
from datetime import UTC, datetime, timedelta
from pathlib import PurePosixPath
from typing import Literal

import shortuuid
import structlog
from fastapi import APIRouter, Body, Depends, Form, HTTPException, Query, Response, status
from opentelemetry import trace
from pydantic import BaseModel, Field

from api.cloud import is_range_past_end
from api.config import settings
from api.dependencies import (
    CurrentUserDep,
    DbDep,
    ElasticsearchDep,
    Neo4jDep,
    QdrantDep,
    SettingsDep,
    TemporalDep,
    allowed_authority,
    demo_export_cap,
    demo_llm_budget,
    demo_upload_cap,
    require_role,
    site_scope,
)
from api.models.document import DocumentStatus, ExtractionResult, VaultDocument
from api.services import tenant
from api.services.conflicts import replaced, replacing
from api.services.corpus import UNVERIFIED_AUTHORITY, is_test_artifact
from api.services.field_notes import as_row, is_note, note_text, promoted_items
from api.services.graph import GraphService, entities_from_edges, person_names_from_edges
from api.services.identity import display_name
from api.services.limits import LIMITS_UNREAD
from api.services.limits import label as limit_label
from api.services.metrics import ingestion_duration
from api.services.ner import NER_TEXT_BUDGET, NERService
from api.services.old_values import old_values_in
from api.services.pid import sheet_count
from api.services.pii import PIIService
from api.services.search_engine import SearchEngineService
from api.services.topology import TopologyGraphUnavailable, TopologyVerificationService, as_fixture, is_fixture
from api.services.uploads import ReceivedFileDep, UploadLinkRequest, upload_link
from api.services.vector_store import VectorStoreService
from api.utils.files import is_locked, real_type, safe_filename, why_not_read
from workflows.document_pipeline import DocumentIngestionWorkflow

log = structlog.get_logger(__name__)
router = APIRouter()

# Fixed vocabulary: `document_type` becomes a storage path segment and feeds briefs and compliance
# matching, so a free-text value is both a path-injection input and a way to impersonate a type.
DOCUMENT_TYPES = frozenset({
    "oem_manual", "procedure", "inspection_report", "ptw", "shift_log", "regulation", "pid_drawing",
    "incident_report",  # not an inspection: an accident report must never count as proof that one was done
})

# `occurred_at` sets valid_from. Future dates are refused and the past is bounded, so an uploader
# cannot backdate a forged document ahead of every genuine one.
OCCURRED_AT_MAX_AGE = timedelta(days=30 * 365)


async def _checked_type(data: bytes, name: str, declared: str | None) -> str:
    """What the file really is. The browser's word for it was stored before, so a PDF sent as text became noise, and a
    file nobody can read was accepted and failed later in the reader's own code words."""
    mime = await asyncio.to_thread(real_type, data, name, (declared or "").split(";", 1)[0].strip().lower())
    if mime is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=why_not_read(data, name))
    if mime == "application/pdf" and await asyncio.to_thread(is_locked, data):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail="This PDF is locked with a password. Save a copy without the password and upload that.")
    return mime


def parse_occurred_at(value: str | None, now: datetime) -> str | None:
    """Validate the source-document timestamp; returns ISO 8601 (UTC) or None. Raises ValueError."""
    if not value:
        return None
    parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    if parsed > now + timedelta(days=1):
        raise ValueError("occurred_at is in the future")
    if parsed < now - OCCURRED_AT_MAX_AGE:
        raise ValueError("occurred_at is more than 30 years in the past")
    return parsed.isoformat()


def _access_tags(current_user: dict, authority_level: int, filed_for: str | None = None) -> dict:
    """Permission tags stamped onto a vault artifact at ingestion (Layer 2).

    ARCHITECTURE.md L2 specifies six things each artifact receives; this was the missing one.
    The spec says the tags are "derived from the source system's IAM configuration" — Kairos has
    **no external source-system IAM feed** (no SAP/Maximo/DMS identity plane), so deriving them
    from an imaginary one would be fabrication. They are derived instead from the deployment's
    own enforced RBAC, and `derived_from` says so plainly rather than implying an upstream
    authority that does not exist. If an EAM IAM feed is ever connected, that becomes the source
    and `derived_from` changes with it.

    `required_action` is not decorative: it is the actual OPA action that gates document reads
    (`read_documents`), so the tag records the rule the API really enforces rather than a
    parallel scheme that could silently drift from it.

    `site_id` is `filed_for`, the registered site of the equipment the file is for: a paper that an administrator files
    for another plant is that plant's, and under the uploader's site, or none, others could replace it. Without
    equipment it comes from the verified token, never from the request, the same rule as `site_scope`.
    """
    return {
        # A showcase upload (demo role) is stamped with the showcase site, which is what routes it to
        # the `_demo` stores and hides it from real accounts (`services/tenant.py`).
        "site_id": tenant.DEMO_SITES[0] if tenant.is_demo_user(current_user) else (filed_for or current_user.get("site_id") or None),
        "required_action": "read_documents",
        # Authority 1–2 are regulatory/engineering standards, 3–4 controlled operational
        # documents, 5 informational field material. This mirrors the authority hierarchy that
        # already governs retrieval rather than inventing a second classification axis.
        "classification": (
            "regulatory" if authority_level <= 2
            else "controlled" if authority_level <= 4
            else "informational"
        ),
        "ingested_by": current_user.get("user_id", "unknown"),
        "derived_from": "kairos_rbac",
    }


async def _showcase_asset(db, document_id: str) -> str:
    """A showcase document's asset (its first link), else the showcase placeholder asset."""
    link = await asyncio.to_thread(
        lambda: db.table("document_asset_links").select("asset_id").eq("document_id", document_id).limit(1).execute()
    )
    return (link.data or [{}])[0].get("asset_id") or tenant.DEMO_GENERAL_ASSET


class TopologyElementDecision(BaseModel):
    """One engineer verdict on one extracted P&ID element."""

    element_id: str
    # No "corrected": nothing stores the corrected reading, so it verified the wrong one.
    decision: Literal["confirmed", "rejected"]
    note: str | None = None


class TopologyVerifyRequest(BaseModel):
    decisions: list[TopologyElementDecision] = Field(min_length=1)


@router.post("/upload-link", dependencies=[Depends(demo_upload_cap)], summary="One-time link to send a big document straight to storage")
async def document_upload_link(payload: UploadLinkRequest, current_user: CurrentUserDep, db: DbDep, settings: SettingsDep) -> dict:
    """PUT the file to `url` with `headers`, then call `/documents/ingest` with `upload_id` in place of `file`."""
    return await upload_link(current_user, db, settings, payload.size)


@router.post("/ingest", dependencies=[Depends(demo_llm_budget), Depends(demo_upload_cap)], summary="Ingest a document into the immutable vault", status_code=status.HTTP_202_ACCEPTED)
async def ingest_document(
    current_user: CurrentUserDep,
    db: DbDep,
    temporal: TemporalDep,
    file: ReceivedFileDep,
    asset_id: str | None = Form(None, description="Canonical asset ID to link this document to"),
    document_type: str = Form(..., description="oem_manual, procedure, inspection_report, ptw, shift_log, regulation, pid_drawing, incident_report"),
    source_system: str = Form("manual_upload"),
    authority_level: int = Form(4, ge=1, le=5, description="1=Regulatory 2=Engineering 3=OEM 4=Procedure 5=Field"),
    occurred_at: str | None = Form(None, description="Source document timestamp ISO8601 (e.g. 2024-01-15T08:30:00Z)"),
) -> dict:
    """
    Ingests a document into the immutable vault (private file storage).

    - Computes SHA-256 before anything touches the file.
    - Duplicate SHA-256 is idempotent: returns the existing document_id immediately.
    - Stores the original artifact byte-for-byte unchanged — no preprocessing before storage.
    - Inserts rows in `documents` and `extraction_jobs`, links to asset if provided.
    - Triggers the durable `DocumentIngestionWorkflow` via Temporal.

    Returns immediately with document_id + job_id. Poll /documents/{document_id}/status.
    """
    _ingest_start = time.monotonic()
    uploader = current_user.get("user_id", "unknown")
    now_dt = datetime.now(UTC)

    # Validate every uploader-controlled input before touching the file or the vault.
    if document_type not in DOCUMENT_TYPES:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail=f"document_type must be one of: {', '.join(sorted(DOCUMENT_TYPES))}")
    try:
        occurred_at = parse_occurred_at(occurred_at, now_dt)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"Invalid occurred_at: {exc}") from exc
    tenant.guard_asset(current_user, asset_id)  # a demo upload must be filed against a showcase asset
    filed_for = None
    if asset_id:
        known_asset = await asyncio.to_thread(
            lambda: db.table("assets").select("asset_id, site_id").eq("asset_id", asset_id).limit(1).execute()
        )
        # Another plant's equipment gets the same answer: the limits in the file would go in force there.
        if not known_asset.data or not tenant.on_visible_site(current_user, known_asset.data[0].get("site_id"), site_scope(current_user, None)):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"Unknown asset_id '{asset_id}'.")
        filed_for = known_asset.data[0].get("site_id")

    # Authority 1-3 may only be asserted by a designated role; everyone else is capped, and the
    # request records both the level asked for and who asserted the level that stuck.
    requested_authority = authority_level
    role = current_user.get("role", "")
    authority_level = allowed_authority(current_user, authority_level)
    if authority_level != requested_authority:
        log.warning("ingest.authority_capped", user_id=uploader, role=role, requested=requested_authority)

    # Abuse guard: reject oversized uploads. The declared size is checked first, then the read is
    # bounded so an undeclared oversize body is never buffered in full. Starlette has already
    # spooled the multipart body by now, so the true pre-parse limit is the proxy's request_body cap.
    max_bytes = settings.MAX_UPLOAD_MB * 1024 * 1024
    if file.size is not None and file.size > max_bytes:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                            detail=f"File exceeds the {settings.MAX_UPLOAD_MB} MB limit.")
    file_bytes = await file.read(max_bytes + 1)
    if len(file_bytes) > max_bytes:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                            detail=f"File exceeds the {settings.MAX_UPLOAD_MB} MB limit.")
    sha256 = hashlib.sha256(file_bytes).hexdigest()
    mime_type = await _checked_type(file_bytes, file.filename or "", file.content_type)

    # The extractor reads one sheet. A longer file was accepted and its other sheets left out, so the
    # reviewer verified, and permits then listed, only part of the isolation points.
    if document_type == "pid_drawing":
        sheets = await asyncio.to_thread(sheet_count, file_bytes, mime_type)
        if sheets is not None and sheets != 1:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"A P&ID is read one sheet at a time and this file has {sheets}. Split it and upload each sheet.",
            )

    # Idempotency: same file ingested twice returns the existing record. Per plant: a manual a demo visitor
    # had uploaded first answered "duplicate" to the real plant, which could then never file its own.
    existing = await asyncio.to_thread(
        lambda: db.table("documents")
        .select("document_id, sha256_hash, status, access_tags, vault_url, mime_type, document_type, authority_level")
        .eq("sha256_hash", sha256)
        .execute()
    )
    uploader_group = "demo" if tenant.is_demo_user(current_user) else None
    if existing_doc := next((d for d in existing.data if tenant.document_group(d) == uploader_group), None):
        log.info("ingest.duplicate", sha256=sha256, document_id=existing_doc["document_id"])
        # Only name a record the caller may open: returning another site's document id told an
        # uploader that site holds this exact file, and gave them its id.
        doc_site = (existing_doc.get("access_tags") or {}).get("site_id")
        visible = tenant.on_visible_site(current_user, doc_site, site_scope(current_user, None))
        if visible and (job_id := await _retry_failed_extraction(db, temporal, existing_doc)):
            await _audit(db, "document_extraction_retried", existing_doc["document_id"], uploader, {"job_id": job_id})
            return {
                "status": "accepted",
                "document_id": existing_doc["document_id"],
                "job_id": job_id,
                "sha256": sha256,
                "workflow": "triggered",
                "message": "This file is already in the vault. Its extraction had not finished, so it is running again.",
            }
        return {
            "status": "duplicate",
            "document_id": existing_doc["document_id"] if visible else None,
            "sha256": sha256,
            "message": "Identical file already exists in the vault.",
        }

    document_id = f"DOC-{shortuuid.uuid()[:12].upper()}"
    # The API may write anywhere in the bucket, so the path is built only from vetted parts.
    storage_path = f"{document_type}/{document_id}/{safe_filename(file.filename)}"
    display_name = PurePosixPath((file.filename or "").replace("\\", "/")).name[:255] or "upload"
    now = now_dt.isoformat()

    # Upload raw bytes — no transformation, no preprocessing (Layer 2 immutability)
    try:
        await asyncio.to_thread(
            lambda: db.vault.upload(
                storage_path,
                file_bytes,
                {"content-type": mime_type},
            )
        )
    except Exception as exc:
        log.error("ingest.storage_upload_failed", document_id=document_id, error=str(exc))
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Vault storage upload failed.")

    # Where the file is. It does not open in a browser: GET /{document_id}/artifact-url makes a link that does.
    vault_url = f"s3://{settings.S3_VAULT_HOST.split('.')[0]}/{storage_path}"

    # Insert canonical vault record + job atomically-ish; clean up blob if DB fails
    try:
        await asyncio.to_thread(
            lambda: db.table("documents").insert({
                "document_id": document_id,
                "sha256_hash": sha256,
                "file_name": display_name,
                "file_size_bytes": len(file_bytes),
                "mime_type": mime_type,
                "document_type": document_type,
                "authority_level": authority_level,
                "source_system": source_system,
                "vault_url": vault_url,
                "status": "active",
                "ingested_at": now,
                "ingested_by": uploader,
                "occurred_at": occurred_at,
                "access_tags": _access_tags(current_user, authority_level, filed_for),
            }).execute()
        )
    except Exception as exc:
        # Blob is in Storage but no vault record points at it: remove the orphaned blob.
        log.error("ingest.db_insert_failed", document_id=document_id, error=str(exc))
        try:
            await asyncio.to_thread(
                lambda: db.vault.remove([storage_path])
            )
        except Exception as cleanup_exc:
            log.error("ingest.orphan_cleanup_failed", storage_path=storage_path, error=str(cleanup_exc))
        if "23505" in str(exc):  # the same file arrived twice at once, or the other plant holds it (migration 020)
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                detail="This exact file was filed a moment ago, or is already in the other plant's vault. Nothing was stored.",
            ) from exc
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Vault DB registration failed.")

    # The vault record now exists, so its file stays whatever happens next (the vault is immutable;
    # deleting the file here once left an active record with nothing behind it).
    try:
        job_result = await asyncio.to_thread(
            lambda: db.table("extraction_jobs").insert({
                "document_id": document_id,
                "pipeline_stage": "queued",
                "progress_pct": 0,
                "created_at": now,
            }).execute()
        )
    except Exception as exc:
        log.error("ingest.job_queue_failed", document_id=document_id, error=str(exc))
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Stored in the vault as {document_id}, but extraction could not be queued.",
        ) from exc

    job_id = job_result.data[0]["job_id"]

    # Link to canonical asset if provided
    if asset_id:
        await asyncio.to_thread(
            lambda: db.table("document_asset_links").insert({
                "document_id": document_id,
                "asset_id": asset_id,
                "linked_at": now,
            }).execute()
        )

    # Audit trail (fire-and-forget on failure — document is already committed)
    try:
        await asyncio.to_thread(
            lambda: db.table("audit_log").insert({
                "action": "document_ingested",
                "entity_type": "document",
                "entity_id": document_id,
                "performed_by": uploader,
                "details": {
                    "sha256": sha256,
                    "document_type": document_type,
                    "authority_level": authority_level,
                    "authority_requested": requested_authority,
                    "authority_asserted_by": uploader,
                    "uploader_role": role,
                    "file_name": display_name,
                    "asset_id": asset_id,
                    "source_system": source_system,
                },
            }).execute()
        )
    except Exception as exc:
        log.warning("ingest.audit_log_failed", document_id=document_id, error=str(exc))

    # Trigger durable extraction workflow via Temporal
    # Pass vault_path (not file bytes) — activities download from Storage directly
    try:
        await temporal.start_workflow(
            DocumentIngestionWorkflow.run,
            args=[{
                "document_id": document_id,
                "vault_path": storage_path,
                "mime_type": mime_type,
                "asset_id": asset_id,
                "document_type": document_type,
                "authority_level": authority_level,
                "job_id": str(job_id),
            }],
            id=f"ingest-{document_id}",
            task_queue=settings.TEMPORAL_TASK_QUEUE,
        )
        workflow_status = "triggered"
    except Exception as exc:
        # Temporal down: vault record and DB row are committed. The job says so, and uploading the same
        # file again starts it (`_retry_failed_extraction`); left `queued` it waited for nobody.
        log.warning("ingest.temporal_unavailable", document_id=document_id, error=str(exc))
        workflow_status = "workflow_pending"
        await asyncio.to_thread(
            lambda: db.table("extraction_jobs").update({
                "pipeline_stage": "failed",
                "error": "The extraction service was unavailable. The file is safe in the vault. Upload the same file again to retry.",
            }).eq("job_id", job_id).execute()
        )

    ingestion_duration.record(time.monotonic() - _ingest_start, {"document_type": document_type})
    trace.get_current_span().set_attribute("document_type", document_type)  # the ingestion dashboard reads traces
    log.info(
        "ingest.complete",
        document_id=document_id,
        sha256=sha256,
        job_id=str(job_id),
        workflow=workflow_status,
    )
    return {
        "status": "accepted",
        "document_id": document_id,
        "job_id": str(job_id),
        "sha256": sha256,
        "vault_path": storage_path,
        "authority_level": authority_level,
        "authority_requested": requested_authority,
        "authority_capped": authority_level != requested_authority,
        "workflow": workflow_status,
        "message": f"Document queued for extraction. Poll /documents/{document_id}/status for progress.",
    }


@router.get("/", summary="List vault documents")
async def list_documents(
    current_user: CurrentUserDep,
    db: DbDep,
    asset_id: str | None = None,
    document_type: str | None = None,
    doc_status: str | None = None,
    # Bounded: limit=-1 and offsets past the end answered 500, and limit had no ceiling at all.
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0, le=10_000_000),
) -> dict:
    """Documents in the vault, filtered by asset, type or status. Files left by tests are hidden and counted in
    `excluded_test_documents`.

    The exclusion is in the query, because filtering a page afterwards would under-fill it and make
    `total` wrong. The ids come from a `file_name` scan with `is_test_artifact()` (`services/corpus.py`),
    so the rule for a test file stays in one place.
    """
    pinned = site_scope(current_user, None)
    base_filters_query = tenant.scope_document_site(
        db.table("documents").select("document_id, file_name"), current_user, pinned
    )
    query = tenant.scope_document_site(db.table("documents").select("*", count="exact"), current_user, pinned)

    if document_type:
        query = query.eq("document_type", document_type)
        base_filters_query = base_filters_query.eq("document_type", document_type)
    if doc_status:
        query = query.eq("status", doc_status)
        base_filters_query = base_filters_query.eq("status", doc_status)

    if asset_id:
        # Get document IDs linked to this asset first
        link_result = await asyncio.to_thread(
            lambda: db.table("document_asset_links")
            .select("document_id")
            .eq("asset_id", asset_id)
            .execute()
        )
        linked_ids = [r["document_id"] for r in (link_result.data or [])]
        if not linked_ids:
            return {"items": [], "total": 0, "limit": limit, "offset": offset, "excluded_test_documents": 0}
        query = query.in_("document_id", linked_ids)
        base_filters_query = base_filters_query.in_("document_id", linked_ids)

    # shortcut: one extra read of (document_id, file_name) for every matching document, so the
    # test-artifact rule (`corpus.is_test_artifact`, a case-insensitive prefix match with literal
    # underscores) runs exactly as written; a PostgREST `ilike` would read `_` as a wildcard and
    # could hide real evidence. Fine at ~500 documents; move the rule into a generated column or
    # an indexed boolean once the vault reaches tens of thousands.
    candidates = await asyncio.to_thread(lambda: base_filters_query.execute())
    excluded_ids = [r["document_id"] for r in (candidates.data or []) if is_test_artifact(r.get("file_name"))]
    excluded_test_documents = len(excluded_ids)
    # Chunked, not one `.not_.in_()` with the whole list — The query builder puts every value
    # in the URL (see corpus.py's own `_LOOKUP_CHUNK`), so a long enough exclusion list becomes
    # an over-long query string. 87+ test artifacts already exist on this vault; chunking is
    # what keeps this endpoint correct as that count keeps growing, not just today.
    _CHUNK = 200
    for start in range(0, len(excluded_ids), _CHUNK):
        query = query.not_.in_("document_id", excluded_ids[start : start + _CHUNK])

    try:
        result = await asyncio.to_thread(
            lambda: query.order("ingested_at", desc=True).range(offset, offset + limit - 1).execute()
        )
        items = result.data or []
        total = result.count or 0
    except Exception as exc:
        if offset == 0 or not is_range_past_end(exc):
            raise
        # A range past the last row is PostgREST's 416, not an error: an empty page with the real
        # total, so ?page=9999 shows an empty table and a pager instead of crashing the screen.
        head = await asyncio.to_thread(lambda: query.range(0, 0).execute())
        items, total = [], head.count or 0

    # Attach asset_links per document (one batch query, no N+1) so consumers such as
    # the projects portfolio can classify documents by the equipment class of their
    # linked assets. Without this the list omits asset_links and everything reads as
    # "Unclassified".
    doc_ids = [d["document_id"] for d in items]
    if doc_ids:
        links_result = await asyncio.to_thread(
            lambda: db.table("document_asset_links")
            .select("document_id, asset_id")
            .in_("document_id", doc_ids)
            .execute()
        )
        links_by_doc: dict[str, list[str]] = {}
        for row in (links_result.data or []):
            links_by_doc.setdefault(row["document_id"], []).append(row["asset_id"])
        for d in items:
            d["asset_links"] = links_by_doc.get(d["document_id"], [])

    return {
        "items": items,
        "total": total,
        "limit": limit,
        "offset": offset,
        "excluded_test_documents": excluded_test_documents,
    }


@router.get("/{document_id}/status", summary="Poll extraction pipeline status")
async def get_extraction_status(
    document_id: str,
    current_user: CurrentUserDep,
    db: DbDep,
) -> DocumentStatus:
    """Returns the current status of the OCR → NER → graph extraction pipeline for a document."""
    result = await asyncio.to_thread(
        lambda: db.table("extraction_jobs")
        .select("*")
        .eq("document_id", document_id)
        .order("created_at", desc=True)
        .limit(1)
        .execute()
    )
    if not result.data:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No extraction job found for document '{document_id}'",
        )
    row = result.data[0]
    return DocumentStatus(
        document_id=document_id,
        pipeline_stage=row["pipeline_stage"],
        progress_percent=row["progress_pct"],
        ocr_confidence=row.get("ocr_confidence"),
        ner_entity_count=row.get("entity_count"),
        graph_edges_created=row.get("graph_edges"),
        review_items_pending=row.get("review_pending", 0),
        error=row.get("error"),
        updated_at=datetime.fromisoformat(row["created_at"]) if row.get("created_at") else datetime.now(UTC),
    )


@router.get("/{document_id}/old-values", summary="Get replaced values the document still gives")
async def get_old_values(
    document_id: str,
    current_user: CurrentUserDep,
    db: DbDep,
    driver: Neo4jDep,
    es: ElasticsearchDep,
    settings_dep: SettingsDep,
) -> dict:
    """
    Values this document still gives that a later source replaces, each with the conflict it belongs to. Such a
    document needs review until a new version supersedes it. Empty for a document that is already superseded, and
    null when the search index holds no text of it to check.
    """
    return {"items": await old_values_in(db, GraphService(driver), SearchEngineService(es, settings_dep), document_id,
                                         user=current_user, pinned=site_scope(current_user, None))}


@router.get("/{document_id}/extraction", summary="Get extraction results (entities, facts)")
async def get_extraction_results(
    document_id: str,
    current_user: CurrentUserDep,
    db: DbDep,
    driver: Neo4jDep,
    es: ElasticsearchDep,
) -> ExtractionResult:
    """
    Returns structured extraction results: extracted entities, confidence scores,
    graph edges created, and items routed to human review.

    Entities are read back from what the pipeline actually wrote — the graph edges carrying this
    `document_id` — rather than re-running NER, so the view shows exactly what entered the graph.
    Low-confidence entities never reach the graph; they are the quarantine rows whose
    `session_context.document_id` names this document.

    `characters_read` below `characters_total` means names and tags were looked for in the opening
    part of the document only. Search always covers the whole text.
    """
    doc_result = await asyncio.to_thread(
        lambda: db.table("documents").select("document_id, mime_type").eq("document_id", document_id).execute()
    )
    if not doc_result.data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Document '{document_id}' not found")

    try:
        blast = await GraphService(driver).get_blast_radius(document_id)
        entities = entities_from_edges(document_id, blast.get("affected", []))
    except Exception as exc:  # noqa: BLE001 — a graph outage degrades to "no entities", not a 500
        log.warning("document.extraction_graph_unavailable", document_id=document_id, error=str(exc))
        entities = []

    review_result = await asyncio.to_thread(
        lambda: db.table("quarantine_items")
        .select("item_id, content, review_status, submitted_at, session_context")
        .eq("session_context->>document_id", document_id)
        .order("submitted_at", desc=True)
        .limit(100)
        .execute()
    )
    review_items = [
        {
            "item_id": r.get("item_id"),
            "content": r.get("content"),
            "review_status": r.get("review_status"),
            "submitted_at": r.get("submitted_at"),
        }
        for r in (review_result.data or [])
    ]

    job_result = await asyncio.to_thread(
        lambda: db.table("extraction_jobs")
        .select("entity_count, graph_edges, pipeline_stage, error")
        .eq("document_id", document_id)
        .order("created_at", desc=True)
        .limit(1)
        .execute()
    )
    job = job_result.data[0] if job_result.data else {}

    # Derived from the stored mime type rather than persisted separately — the vault already
    # records exactly which path the document had to take, so a new column would duplicate it.
    mime = (doc_result.data[0] or {}).get("mime_type", "") if doc_result.data else ""
    went_through_ocr = mime.startswith("image/") or mime == "application/pdf"

    # The text length is not stored, so it is measured on the indexed copy: the same text the pipeline read.
    # A drawing or a held scan has none.
    characters: int | None = None
    try:
        found = await es.search(
            index=tenant.every_store(settings.ELASTICSEARCH_INDEX_DOCUMENTS),
            body={"query": {"term": {"document_id": document_id}}, "size": 1, "_source": ["content"]},
            ignore_unavailable=True,
        )
        if hits := found["hits"]["hits"]:
            characters = len(hits[0]["_source"].get("content") or "")
    except Exception as exc:  # noqa: BLE001 (the entities still show without it)
        log.warning("document.extraction_length_unavailable", document_id=document_id, error=str(exc))

    return ExtractionResult(
        document_id=document_id,
        characters_read=min(characters, NER_TEXT_BUDGET) if characters is not None else None,
        characters_total=characters,
        limits_unread=_limits_unread(job),
        not_read=_not_read(job),
        extraction_model=f"{settings.NVIDIA_NIM_NER_MODEL} + {settings.NVIDIA_NIM_OCR_MODEL}",
        entities=entities,
        graph_edges_created=job.get("graph_edges") or 0,
        vector_chunks_indexed=0,
        review_items=review_items,
        extraction_path="ocr" if mime.startswith("image/") else "pdf" if mime == "application/pdf" else "native",
        # Only images can carry handwriting. A digital PDF has a text layer; a scanned one is an
        # image and is caught by the branch above.
        handwriting_suspect=mime.startswith("image/") and went_through_ocr,
    )


def vault_storage_path(vault_url: str | None) -> str | None:
    """The Storage object path inside the vault bucket, recovered from a document's stored `vault_url`.

    The documents table keeps only that address, so this is the one place the path is parsed. Rows written
    before 13 December 2026 hold a web address instead, with the same path in it.
    """
    if (vault_url or "").startswith("s3://"):
        return vault_url.removeprefix("s3://").partition("/")[2] or None
    return (vault_url or "").partition("/object/authenticated/kairos-vault/")[2] or None


def release_workflow_params(doc: dict, asset_id: str | None, job_id: str, reviewed_by: str | None) -> dict:
    """Workflow params to re-run extraction on a document already in the vault: one a human released
    from the OCR gate, or (`reviewed_by` None) one whose last run failed.

    Same shape as ingestion, plus `ocr_reviewed_by`, which tells `run_ocr` that a person has looked at
    the scan and accepted it — the gate is recorded as overridden rather than silently skipped.
    Raises ValueError when the vault path cannot be recovered: re-running without the artifact would
    extract nothing.
    """
    vault_path = vault_storage_path(doc.get("vault_url"))
    if not vault_path:
        raise ValueError(f"Vault storage path unavailable for {doc.get('document_id')}")
    return {
        "document_id": doc["document_id"],
        "vault_path": vault_path,
        "mime_type": doc.get("mime_type") or "application/octet-stream",
        "asset_id": asset_id,
        "document_type": doc.get("document_type") or "unknown",
        "authority_level": doc.get("authority_level") or 4,
        "job_id": job_id,
        "ocr_reviewed_by": reviewed_by,
    }


async def _released_by(db, document_id: str) -> str | None:
    """Who accepted this scan as readable. That decision holds when the document is read again for another reason."""
    found = await asyncio.to_thread(
        lambda: db.table("audit_log").select("performed_by").eq("action", "ocr_review_released")
        .eq("entity_id", document_id).order("timestamp", desc=True).limit(1).execute()
    )
    return found.data[0]["performed_by"] if found.data else None


_STRANDED_AFTER = timedelta(hours=1)


async def _release_stranded(db, document_id: str, latest):
    """An attachment is started by its email's run. If that run died in between, the attachment has no job, or one
    that waits for nobody. Mark it failed, so uploading the file again starts it."""
    job = latest.data[0] if latest.data else None
    if job is None:
        return await asyncio.to_thread(lambda: db.table("extraction_jobs").insert({
            "document_id": document_id, "pipeline_stage": "failed", "progress_pct": 0, "error": "It was never started.",
            "created_at": datetime.now(UTC).isoformat(),
        }).execute())
    waiting_since = datetime.fromisoformat(str(job["created_at"]).replace("Z", "+00:00"))
    if job["pipeline_stage"] == "queued" and datetime.now(UTC) - waiting_since > _STRANDED_AFTER:
        marked = await asyncio.to_thread(
            lambda: db.table("extraction_jobs").update({"pipeline_stage": "failed", "error": "It was never started."})
            .eq("job_id", job["job_id"]).eq("pipeline_stage", "queued").execute()
        )
        return marked if marked.data else latest
    return latest


def _limits_unread(job: dict) -> bool:
    return job.get("pipeline_stage") == "complete" and any(s in (job.get("error") or "") for s in (LIMITS_UNREAD, "not registered at this plant"))


def _not_read(job: dict) -> str | None:
    """What the reader saw in the file and did not read, in words."""
    said = (job.get("error") or "").replace(LIMITS_UNREAD, "").strip() if job.get("pipeline_stage") == "complete" else ""
    return said or None


async def _retry_failed_extraction(db, temporal, doc: dict) -> str | None:
    """Re-run a current document whose last extraction failed; the job id, or None when there is nothing to retry."""
    document_id = doc["document_id"]
    if doc.get("status") != "active":
        return None
    latest = await asyncio.to_thread(
        lambda: db.table("extraction_jobs").select("job_id, pipeline_stage, error, created_at")
        .eq("document_id", document_id).order("created_at", desc=True).limit(1).execute()
    )
    if doc.get("source_system") == "email_attachment":
        latest = await _release_stranded(db, document_id, latest)
    # A finished run whose limits the model did not answer about may be sent again too.
    if not latest.data or not (latest.data[0].get("pipeline_stage") == "failed" or _limits_unread(latest.data[0])):
        return None
    job = latest.data[0]
    link = await asyncio.to_thread(
        lambda: db.table("document_asset_links").select("asset_id").eq("document_id", document_id).limit(1).execute()
    )
    try:
        params = release_workflow_params(
            doc, link.data[0]["asset_id"] if link.data else None, str(job["job_id"]), await _released_by(db, document_id),
        )
    except ValueError as exc:  # no readable vault path: answer "duplicate", as for any file already stored
        log.warning("document.retry_not_possible", document_id=document_id, error=str(exc))
        return None
    # Conditional, so two uploads of the file at once start one run.
    claim = await asyncio.to_thread(
        lambda: db.table("extraction_jobs").update({"pipeline_stage": "queued", "progress_pct": 0, "error": None})
        .eq("job_id", job["job_id"]).eq("pipeline_stage", job["pipeline_stage"]).execute()
    )
    if not claim.data:
        return None
    try:
        await temporal.start_workflow(
            DocumentIngestionWorkflow.run, args=[params],
            id=f"retry-{document_id}-{shortuuid.uuid()[:8]}", task_queue=settings.TEMPORAL_TASK_QUEUE,
        )
    except Exception as exc:
        log.error("document.retry_workflow_failed", document_id=document_id, error=str(exc))
        await asyncio.to_thread(
            lambda: db.table("extraction_jobs").update({"pipeline_stage": job["pipeline_stage"], "error": job.get("error")})
            .eq("job_id", job["job_id"]).execute()
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="The extraction service is unavailable. The file is safe in the vault. Try again.",
        ) from exc
    log.info("document.extraction_retried", document_id=document_id, job_id=job["job_id"])
    return str(job["job_id"])


class OcrReviewDecision(BaseModel):
    note: str | None = Field(None, max_length=1000, description="Why the reviewer released or rejected the scan")


async def _held_job(db, document_id: str) -> dict:
    """The document's latest extraction job, which must be the one the OCR gate stopped (409 otherwise)."""
    result = await asyncio.to_thread(
        lambda: db.table("extraction_jobs").select("*").eq("document_id", document_id)
        .order("created_at", desc=True).limit(1).execute()
    )
    job = result.data[0] if result.data else None
    if not job or job.get("pipeline_stage") != "review_required":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Document '{document_id}' is not held for OCR review.",
        )
    return job


async def _claim_held(db, job: dict) -> None:
    """Take the held job off review, conditionally: a release racing a reject (or a double release)
    each read it held and went on, starting extraction on a rejected scan or two workflows."""
    claim = await asyncio.to_thread(
        lambda: db.table("extraction_jobs").update({"review_pending": 0})
        .eq("job_id", job["job_id"]).eq("review_pending", 1).execute()
    )
    if not claim.data:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Another reviewer decided this document first.")


async def _audit(db, action: str, document_id: str, user_id: str, details: dict) -> None:
    try:
        await asyncio.to_thread(
            lambda: db.table("audit_log").insert({
                "action": action, "entity_type": "document", "entity_id": document_id,
                "performed_by": user_id, "details": details,
            }).execute()
        )
    except Exception as exc:  # noqa: BLE001 — the decision itself is already committed
        log.warning("document.ocr_review_audit_failed", document_id=document_id, action=action, error=str(exc))


@router.post("/{document_id}/extract-form", summary="Send a form's fields to the review queue")
async def extract_form_fields(
    document_id: str,
    db: DbDep,
    current_user: dict = Depends(require_role("engineer", "reliability", "admin")),
) -> dict:
    """
    Read a form or checklist's fields (table cells and `label: value` lines) into quarantine items.

    Run only when a person asks, never on ingest: one checklist is about a dozen review items, and a
    queue that fills by itself teaches reviewers to approve without looking. The fields go to
    quarantine and nowhere else (`services/forms.py`). A second request for the same document is a
    409, because the first one's items are already in the queue. Deterministic, no model call.
    """
    await tenant.guard_row(db, current_user, "documents", document_id)
    doc_result = await asyncio.to_thread(
        lambda: db.table("documents").select("document_id, access_tags").eq("document_id", document_id).limit(1).execute()
    )
    if not doc_result.data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Document '{document_id}' not found")
    existing, link_result = await asyncio.gather(
        asyncio.to_thread(
            lambda: db.table("quarantine_items").select("item_id", count="exact")
            .eq("session_context->>source", "form_extraction")
            .eq("session_context->>document_id", document_id).limit(1).execute()
        ),
        asyncio.to_thread(
            lambda: db.table("document_asset_links").select("asset_id").eq("document_id", document_id).limit(1).execute()
        ),
    )
    if existing.count:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"This document's form fields are already in the review queue ({existing.count} items).",
        )
    asset_id = link_result.data[0]["asset_id"] if link_result.data else None
    if not asset_id and tenant.is_demo_document(doc_result.data[0]):
        asset_id = tenant.DEMO_GENERAL_ASSET  # a NULL asset means real, so a showcase item always carries one

    from workers.extraction import extract_form  # lazy: pulls in the worker's client imports

    user_id = current_user.get("user_id", "unknown")
    result = await extract_form(document_id, asset_id, submitted_by=user_id)
    await _audit(db, "form_fields_extracted", document_id, user_id, {"fields": result["fields"], "status": result["status"]})
    log.info("document.form_fields_extracted", document_id=document_id, fields=result["fields"], status=result["status"])
    return result


@router.post("/{document_id}/ocr-review/release", summary="Release a document held by the OCR gate")
async def release_held_document(
    document_id: str,
    db: DbDep,
    temporal: TemporalDep,
    decision: OcrReviewDecision | None = None,
    current_user: dict = Depends(require_role("reliability", "admin")),
) -> dict:
    """
    A reviewer has looked at the original scan and judged it legible: re-run extraction past the gate.

    Human-only, like quarantine promotion (reliability/admin). Extracted facts still enter the graph as
    `unverified` edges and low-confidence entities still quarantine, so releasing the scan does not
    verify what is read from it. The previous job row is kept; the release gets a new one.
    """
    await tenant.guard_row(db, current_user, "documents", document_id, public_ok=True)
    held = await _held_job(db, document_id)
    reviewer = current_user.get("user_id", "unknown")

    doc_result = await asyncio.to_thread(
        lambda: db.table("documents")
        .select("document_id, vault_url, mime_type, document_type, authority_level, status")
        .eq("document_id", document_id).limit(1).execute()
    )
    if not doc_result.data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Document '{document_id}' not found")
    if doc_result.data[0].get("status") == "superseded":
        # Releasing it would index and link a replaced version as if it were current.
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail=f"Document '{document_id}' has been superseded. Reject it, its replacement is the one to read.")
    link_result = await asyncio.to_thread(
        lambda: db.table("document_asset_links").select("asset_id").eq("document_id", document_id).limit(1).execute()
    )
    asset_id = link_result.data[0]["asset_id"] if link_result.data else None

    try:
        params = release_workflow_params(doc_result.data[0], asset_id, "pending", reviewer)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc

    await _claim_held(db, held)
    try:
        job_result = await asyncio.to_thread(
            lambda: db.table("extraction_jobs").insert({
                "document_id": document_id, "pipeline_stage": "queued", "progress_pct": 0,
                "created_at": datetime.now(UTC).isoformat(),
            }).execute()
        )
    except Exception:
        # Nothing was started, so the document goes back to being held.
        await asyncio.to_thread(
            lambda: db.table("extraction_jobs").update({"review_pending": 1}).eq("job_id", held["job_id"]).execute()
        )
        raise
    job_id = str(job_result.data[0]["job_id"])
    params["job_id"] = job_id

    try:
        await temporal.start_workflow(
            DocumentIngestionWorkflow.run,
            args=[params],
            id=f"ocr-release-{document_id}-{shortuuid.uuid()[:8]}",
            task_queue=settings.TEMPORAL_TASK_QUEUE,
        )
    except Exception as exc:
        log.error("document.ocr_release_workflow_failed", document_id=document_id, error=str(exc))
        await asyncio.to_thread(
            lambda: db.table("extraction_jobs").update({
                "pipeline_stage": "review_required", "error": held.get("error"), "review_pending": 1,
            }).eq("job_id", job_id).execute()
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="The extraction workflow could not be started — the document is still held. Try again.",
        ) from exc

    await _audit(db, "ocr_review_released", document_id, reviewer, {
        "note": (decision.note if decision else None), "held_job_id": held.get("job_id"),
        "gate_reason": held.get("error"), "release_job_id": job_id,
    })
    log.info("document.ocr_review_released", document_id=document_id, reviewer=reviewer, job_id=job_id)
    return {"status": "released", "document_id": document_id, "job_id": job_id}


@router.post("/{document_id}/ocr-review/reject", summary="Reject a document held by the OCR gate")
async def reject_held_document(
    document_id: str,
    db: DbDep,
    decision: OcrReviewDecision | None = None,
    current_user: dict = Depends(require_role("reliability", "admin")),
) -> dict:
    """
    A reviewer judged the scan unreadable: nothing is extracted from it, ever, from this job.

    The vault artifact is never deleted (immutability) — the job is closed as `rejected` so it leaves the
    review state, and a legible rescan is ingested as a new document (and may supersede this one).
    """
    await tenant.guard_row(db, current_user, "documents", document_id, public_ok=True)
    held = await _held_job(db, document_id)
    reviewer = current_user.get("user_id", "unknown")
    note = (decision.note if decision else None) or "scan unreadable"
    rejected = await asyncio.to_thread(
        lambda: db.table("extraction_jobs").update({
            "pipeline_stage": "rejected", "review_pending": 0,
            "error": f"Rejected at OCR review: {note}",
            "completed_at": datetime.now(UTC).isoformat(),
        }).eq("job_id", held["job_id"]).eq("review_pending", 1).execute()
    )
    if not rejected.data:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Another reviewer decided this document first.")
    await _audit(db, "ocr_review_rejected", document_id, reviewer, {
        "note": note, "job_id": held.get("job_id"), "gate_reason": held.get("error"),
    })
    log.info("document.ocr_review_rejected", document_id=document_id, reviewer=reviewer)
    return {"status": "rejected", "document_id": document_id}


# Types a browser renders without running anything, so "Open" can show them instead of downloading.
# The link pins the type the browser is told, so a text file (CSV and email included) is only ever
# plain text. Everything else (HTML, SVG, spreadsheets, unknown) is always a download.
_INLINE_AS = {mime: mime for mime in ("application/pdf", "image/png", "image/jpeg", "image/webp")} | {
    mime: "text/plain; charset=utf-8" for mime in (
        "text/plain", "text/markdown", "text/csv", "message/rfc822", "application/mbox", "text/rfc822-headers")
}


@router.get("/{document_id}/artifact-url", summary="Get a short-lived signed URL to open the vault artifact")
async def get_artifact_url(
    document_id: str,
    current_user: CurrentUserDep,
    db: DbDep,
    inline: bool = Query(False, description="Open in the browser when the type is safe to render"),
) -> dict:
    """A link that opens the original file in a browser, for a short time.

    The vault is private and its stored address needs an Authorization header, which a plain browser
    navigation cannot send. Here the token is in the link itself.
    """
    doc_result = await asyncio.to_thread(
        lambda: db.table("documents")
        .select("vault_url, file_name, mime_type")
        .eq("document_id", document_id)
        .limit(1)
        .execute()
    )
    if not doc_result.data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Document '{document_id}' not found")

    storage_path = vault_storage_path(doc_result.data[0].get("vault_url"))
    if not storage_path:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Artifact storage path unavailable")

    # `download` makes the storage server answer with `Content-Disposition: attachment`, so an artifact is
    # never rendered in the storage origin whatever content type it was uploaded with.
    file_name = safe_filename(doc_result.data[0].get("file_name"))
    shown_as = _INLINE_AS.get(doc_result.data[0].get("mime_type")) if inline else None
    options = {"content_type": shown_as} if shown_as else {"download": file_name}
    try:
        signed_url = await asyncio.to_thread(
            lambda: db.vault.create_signed_url(storage_path, 3600, options)
        )
    except Exception as exc:
        log.error("artifact.sign_failed", document_id=document_id, error=str(exc))
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Could not sign artifact URL.")

    return {"signed_url": signed_url, "expires_in": 3600, "file_name": file_name, "shown_as": shown_as}


@router.get("/{document_id}/topology", summary="Get extracted P&ID topology for engineer verification")
async def get_document_topology(
    document_id: str,
    current_user: CurrentUserDep,
    db: DbDep,
) -> dict:
    """
    Returns the topology JSON extracted from a pid_drawing document.
    All elements are unverified — engineer must confirm element-by-element before canonical promotion.
    """
    result = await asyncio.to_thread(
        lambda: db.table("quarantine_items")
        .select("session_context, item_id, submitted_at")
        .eq("content", f"PID_TOPOLOGY_MANIFEST:{document_id}")
        .eq("input_type", "deviation_flag")
        .limit(1)
        .execute()
    )
    if not result.data:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No P&ID topology found for document '{document_id}'. "
                   "Ensure it was ingested with document_type='pid_drawing'.",
        )

    ctx = result.data[0]["session_context"]
    svc = TopologyVerificationService(db)
    statuses = await svc.element_statuses(document_id)
    summary = svc.summarize(statuses)
    if is_fixture(ctx):
        summary, statuses = as_fixture(summary, statuses)
    return {
        "document_id": document_id,
        "manifest_item_id": str(result.data[0]["item_id"]),
        # Derived from what reviewers actually did, element by element. This was previously a
        # hardcoded "unverified" literal, so every element rendered identically forever.
        **summary,
        "elements": statuses,
        "topology": ctx.get("topology", {}),
        # "vision_model" = real extraction; "demo_fixture" = fell back (show a demo chip).
        "topology_source": ctx.get("topology_source", "demo_fixture"),
        "extracted_at": result.data[0]["submitted_at"],
    }


@router.post("/{document_id}/topology/verify", summary="Engineer verification of P&ID topology elements")
async def verify_document_topology(
    document_id: str,
    payload: TopologyVerifyRequest,
    db: DbDep,
    driver: Neo4jDep,
    current_user: dict = Depends(require_role("engineer", "reliability", "admin")),
) -> dict:
    """
    Records element-by-element engineer verification and promotes each confirmed element's
    existing graph edge from `unverified` to `verified`.

    This is the gate the architecture calls non-negotiable regardless of model accuracy: the
    perception engine produces *candidate* topology, and a qualified engineer decides, element by
    element, what becomes canonical. Safety-critical groups (isolation boundaries, instrumentation
    loops) must be fully confirmed before `canonical_ready` turns true.
    """
    await tenant.guard_row(db, current_user, "documents", document_id)
    manifest = await asyncio.to_thread(
        lambda: db.table("quarantine_items")
        .select("session_context")
        .eq("content", f"PID_TOPOLOGY_MANIFEST:{document_id}")
        .limit(1)
        .execute()
    )
    if manifest.data and is_fixture(manifest.data[0].get("session_context")):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This topology is a stand-in fixture, not extracted from the drawing, so it cannot be verified.",
        )
    svc = TopologyVerificationService(db, GraphService(driver))
    try:
        result = await svc.verify_elements(
            document_id=document_id,
            decisions=[d.model_dump() for d in payload.decisions],
            reviewer_id=current_user.get("user_id", ""),
        )
    except TopologyGraphUnavailable as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"The graph could not record the decision on {exc.element_id}, so it was not saved. "
                   f"Saved before it: {', '.join(exc.applied) or 'none'}. Try again.",
        ) from exc
    if not result["applied"] and result["unknown_elements"]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"No decision applied — unknown element ids or decisions: {result['unknown_elements']}",
        )
    await asyncio.to_thread(
        lambda: db.table("audit_log").insert({
            "action": "topology_elements_verified",
            "entity_type": "document",
            "entity_id": document_id,
            "performed_by": current_user.get("user_id", ""),
            "details": {
                "applied": result["applied"],
                "verification_status": result["verification_status"],
                "canonical_ready": result["canonical_ready"],
            },
        }).execute()
    )
    return result


async def _field_note(db, document_id: str, current_user: dict) -> VaultDocument:
    found = await promoted_items(db, [document_id])
    pinned = site_scope(current_user, None)
    if not found or not tenant.on_visible_site(current_user, found[0][1], pinned):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"Document '{document_id}' not found in vault",
        )
    item, site_id = found[0]
    row = as_row(item, site_id)
    text = note_text(item) or item.get("content") or ""
    asset_id = tenant.present_asset({"asset_id": item.get("asset_id")})["asset_id"]
    return VaultDocument(
        **{**row, "authority_level": row["authority_level"] or UNVERIFIED_AUTHORITY},
        sha256_hash=hashlib.sha256(text.encode()).hexdigest(),
        file_size_bytes=len(text.encode()),
        mime_type="text/plain",
        source_system=item["input_type"],
        ingested_at=datetime.fromisoformat(item["submitted_at"]),
        ingested_by=item.get("submitted_by") or "unknown",
        ingested_by_name=await display_name(db, item.get("submitted_by")),
        asset_links=[asset_id] if asset_id else [],
        showcase=tenant.is_demo_id(item.get("asset_id")),
        field_note={
            "text": text,
            "recorded_at": row["occurred_at"],
            "approved_at": item.get("reviewed_at"),
            "approved_by": await display_name(db, item.get("reviewer_id")) or item.get("reviewer_id"),
            "work_order_id": item.get("work_order_id"),
        },
    )


@router.get("/{document_id}", summary="Get vault document metadata")
async def get_document(
    document_id: str,
    current_user: CurrentUserDep,
    db: DbDep,
) -> VaultDocument:
    """Returns the vault metadata for a document including SHA-256 hash, version chain, and status.

    An approved field note is cited as `PROMOTED-<item_id>` and has no file: it answers here with its text in
    `field_note`, so a citation of it opens like any other."""
    if is_note(document_id):
        return await _field_note(db, document_id, current_user)
    result = await asyncio.to_thread(
        lambda: db.table("documents").select("*").eq("document_id", document_id).execute()
    )
    if not result.data:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Document '{document_id}' not found in vault",
        )
    doc = result.data[0]

    links_result = await asyncio.to_thread(
        lambda: db.table("document_asset_links")
        .select("asset_id")
        .eq("document_id", document_id)
        .execute()
    )
    asset_links = [r["asset_id"] for r in (links_result.data or [])]

    # `ingested_by` is the uploader's user id, which the detail page printed raw
    # ("3m ago · ff28c093-…"). Resolve a readable name; loaders and connectors write non-UUID ids
    # that are not auth users, so a failed lookup keeps the id rather than failing the read.
    ingested_by_name = await display_name(db, doc["ingested_by"])

    # The pointer lives on the newer version, so the older one has to look it up.
    superseded_by = None
    if doc["status"] == "superseded":
        newer = await asyncio.to_thread(
            lambda: db.table("documents").select("document_id").eq("version_chain", document_id).limit(1).execute()
        )
        superseded_by = newer.data[0]["document_id"] if newer.data else None

    # What the pipeline did with each file attached to an email; its newest run says it.
    attachments: list[dict] = []
    if doc["mime_type"] in ("message/rfc822", "application/mbox", "text/rfc822-headers"):
        read = await asyncio.to_thread(
            lambda: db.table("audit_log").select("details").eq("action", "email_attachments_read")
            .eq("entity_id", document_id).order("timestamp", desc=True).limit(1).execute()
        )
        attachments = (read.data[0].get("details") or {}).get("attachments") or [] if read.data else []

    return VaultDocument(
        document_id=doc["document_id"],
        sha256_hash=doc["sha256_hash"],
        file_name=doc["file_name"],
        file_size_bytes=doc["file_size_bytes"],
        mime_type=doc["mime_type"],
        document_type=doc["document_type"],
        authority_level=doc["authority_level"],
        source_system=doc["source_system"],
        vault_url=doc.get("vault_url"),
        ingested_at=datetime.fromisoformat(doc["ingested_at"]),
        ingested_by=doc["ingested_by"],
        ingested_by_name=ingested_by_name,
        status=doc["status"],
        version_chain=doc.get("version_chain"),
        superseded_by=superseded_by,
        asset_links=asset_links,
        # Was hardcoded `[]` — the field existed on the response model and was never populated
        # from anything, so the artifact always reported no access tags.
        access_tags=doc.get("access_tags") or {},
        attached_to=(doc.get("access_tags") or {}).get("attached_to"),
        attachments=attachments,
        showcase=tenant.is_demo_document(doc),
    )


@router.post("/{document_id}/redacted", dependencies=[Depends(demo_export_cap)], summary="Export a document's text with PII redacted (DPDP)")
async def get_redacted_document(
    document_id: str,
    current_user: CurrentUserDep,
    es: ElasticsearchDep,
    db: DbDep,
    driver: Neo4jDep,
) -> dict:
    """The document's text with names, emails, phone numbers and ID numbers masked, for sharing outside the plant
    (DPDP Act 2023). The stored copy is never changed.

    A POST, not a GET: every export writes an audit row and can fall back to a NER model call, so a
    prefetch or a read-only sweep must never trigger one.

    Names come from the Person nodes the pipeline linked to this document (`MENTIONS_PERSON`). Running
    NER again takes up to two minutes, so it is only the fallback for a document that never reached the
    graph. Structured identifiers are matched by pattern.
    """
    if is_note(document_id):  # 404 once its approval is taken back, or on another site: the index still holds its words
        await _field_note(db, document_id, current_user)
    # The document may be real or showcase; the id is unique across both, so look in both.
    result = await es.search(
        index=tenant.every_store(settings.ELASTICSEARCH_INDEX_DOCUMENTS),
        body={"query": {"term": {"document_id": document_id}}, "size": 1},
        ignore_unavailable=True,
    )
    hits = result.get("hits", {}).get("hits", [])
    if not hits:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No indexed text for document '{document_id}' — it may still be in extraction.",
        )

    source = hits[0].get("_source", {})
    text = source.get("content") or ""

    affected: list[dict] | None
    try:
        affected = (await GraphService(driver).get_blast_radius(document_id)).get("affected", [])
    except Exception as exc:  # noqa: BLE001 — fall back to live NER rather than fail the export
        log.warning("document.redaction_graph_unavailable", document_id=document_id, error=str(exc))
        affected = None
    if affected and not is_note(document_id):  # a note's names never went through the pipeline
        person_names = person_names_from_edges(affected)
    else:
        ner_result = await NERService().extract_entities(text) if text else {"entities": []}
        person_names = [
            e["text"] for e in ner_result.get("entities", []) if e.get("entity_type") == "PERSON"
        ]

    redaction = await asyncio.to_thread(PIIService().redact, text, person_names)  # a long document is seconds of regex

    log.info(
        "document.redacted_export",
        document_id=document_id,
        performed_by=current_user.get("user_id", "unknown"),
        pii_found=redaction["pii_found"],
        counts=redaction["counts"],
    )

    # ARCHITECTURE.md requires redaction operations to be "logged and auditable" — a
    # structlog line alone is not auditable, so every export lands in audit_log with the
    # PII type counts. Counts only: never the matched values, or the audit trail would
    # itself become the PII leak.
    try:
        await asyncio.to_thread(
            lambda: db.table("audit_log").insert({
                "action": "pii_redacted_export",
                "entity_type": "document",
                "entity_id": document_id,
                "performed_by": current_user.get("user_id", "unknown"),
                "details": {
                    "pii_found": redaction["pii_found"],
                    "pii_counts": redaction["counts"],
                    "pii_span_count": len(redaction["spans"]),
                    "basis": "DPDP Act 2023 export boundary",
                },
            }).execute()
        )
    except Exception as exc:
        log.warning("document.redaction_audit_failed", document_id=document_id, error=str(exc))

    return {
        "document_id": document_id,
        "document_type": source.get("document_type"),
        "redacted_text": redaction["redacted_text"],
        "pii_found": redaction["pii_found"],
        "pii_counts": redaction["counts"],
        "pii_span_count": len(redaction["spans"]),
        "note": "DPDP Act 2023 export boundary. Vault original is unmodified and retains full text.",
    }


# Superseding a document of this authority or stronger closes the validity window on facts that
# briefs and safety answers rely on, so it needs a stronger role and an approved MoC first.
GATED_SUPERSEDE_AUTHORITY = 3
SUPERSEDE_GATED_ROLES = frozenset({"admin", "reliability"})


def supersede_moc_id(document_id: str, new_document_id: str, attempt: int = 1) -> str:
    """Deterministic MoC id for one (old, new) pair, so a repeat request finds the same record.
    `attempt` counts up after a rejection: a decided MoC stays decided, and asking again opens the next."""
    digest = hashlib.sha256(f"{document_id}>{new_document_id}".encode()).hexdigest()
    return f"MOC-SUP-{digest[:10].upper()}" + (f"-{attempt}" if attempt > 1 else "")


async def _refuse_while_read(db, document_id: str) -> None:
    """409 while the pipeline still reads this document: what it sets is not known yet."""
    latest = await asyncio.to_thread(
        lambda: db.table("extraction_jobs").select("pipeline_stage").eq("document_id", document_id)
        .order("created_at", desc=True).limit(1).execute()
    )
    if latest.data and latest.data[0]["pipeline_stage"] not in ("complete", "pid_topology_queued", "failed", "review_required", "rejected"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=f"Document '{document_id}' is still being read. Try again in a minute.",
        )


async def _refuse_for_another_plant(db, graph: GraphService, user: dict, document_id: str) -> None:
    """403 when replacing this paper would take a fact out of force at a plant the caller does not belong to, or one that
    still waits there for its check."""
    if (pinned := site_scope(user, None)) is None:
        return
    linked, waiting = await asyncio.gather(
        asyncio.to_thread(lambda: db.table("document_asset_links").select("asset_id").eq("document_id", document_id).execute()),
        asyncio.to_thread(lambda: db.table("quarantine_items").select("asset_id").eq("session_context->>document_id", document_id).eq("review_status", "pending").execute()),
    )
    assets = {*await graph.assets_of(document_id), *(r["asset_id"] for r in [*(linked.data or []), *(waiting.data or [])] if r["asset_id"])}
    rows = await asyncio.to_thread(lambda: db.table("assets").select("site_id").in_("asset_id", sorted(assets)).execute())
    if any(not tenant.on_visible_site(user, r["site_id"], pinned) for r in rows.data or []):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="This document is also about equipment at another plant. An administrator has to replace it.",
        )


async def _supersede_moc(db, document_id: str, new_document_id: str, mark: str) -> tuple[str, str | None]:
    """The MoC that decides this supersession and its status (None when it is not opened yet): the first
    one not rejected. A rejection used to refuse every later request for the same two documents.

    `mark` stands for the limits that would be lost now (`conflicts.replaced`). An approval given while they were
    others is spent: it was used after the new value had been refused, and left no limit at all."""
    attempt = 1
    while True:
        moc_id = supersede_moc_id(document_id, new_document_id, attempt)
        found = await asyncio.to_thread(
            lambda mid=moc_id: db.table("moc_items").select("moc_id, status, conflicting_sources").eq("moc_id", mid).execute()
        )
        if not found.data:
            return moc_id, None
        moc = found.data[0]
        spent = moc["status"] == "approved" and mark and (moc.get("conflicting_sources") or [{}])[0].get("limits") != mark
        if moc["status"] != "rejected" and not spent:
            return moc_id, moc["status"]
        attempt += 1


@router.post("/{document_id}/supersede", summary="Mark a document as superseded by a newer version")
async def supersede_document(
    document_id: str,
    current_user: CurrentUserDep,
    response: Response,
    db: DbDep,
    driver: Neo4jDep,
    es: ElasticsearchDep,
    qdrant: QdrantDep,
    settings_dep: SettingsDep,
    new_document_id: str = Body(..., embed=True, max_length=100, description="document_id of the replacement document"),
) -> dict:
    """
    Closes the validity window on the old document and links it to the new version.
    The old artifact is NEVER deleted — immutability is non-negotiable.

    Authority 1-3 documents (regulatory, engineering, OEM) are gated: only reliability/admin may
    request it, and the request only creates a MoC in `pending_approval` (202). Nothing is closed
    or flagged until that MoC is approved (`POST /governance/moc/{id}/approve`); repeating the same
    request afterwards applies it. After a rejection, repeating it opens a new MoC. The same holds at any level when a limit
    the old document sets, or that still waits for its check, would have no document left behind it, and for a drawing with confirmed
    isolation points; an engineer may ask for those. Other documents supersede immediately.
    A document that is still being read cannot be replaced (409), and neither can one with such a limit by one still being read.

    Side effects once applied:
    - All Neo4j edges referencing this document have their valid_to window closed.
    - The ES document and every Qdrant chunk are flagged `status: superseded`, so the old
      version stops surfacing in default retrieval (ARCHITECTURE.md §8). Neither is deleted —
      a time-travel query still has to reach them.
    - Blast-radius analysis is computed and returned.
    - If any affected edge carried authority_level <= 3 (OEM/Engineering/Regulatory),
      a MoC draft is created in moc_items for engineering review.
    """
    if new_document_id == document_id:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="A document cannot supersede itself.")

    # Verify both documents exist
    old_result = await asyncio.to_thread(
        lambda: db.table("documents")
        .select("document_id, status, authority_level, access_tags")
        .eq("document_id", document_id)
        .execute()
    )
    if not old_result.data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Document '{document_id}' not found")
    showcase = tenant.is_demo_document(old_result.data[0])
    tenant.guard_document(current_user, old_result.data[0])
    await tenant.guard_row(db, current_user, "documents", new_document_id)
    # A showcase MoC carries a showcase asset, so it is recognised as showcase (a NULL asset means real).
    moc_asset = await _showcase_asset(db, document_id) if showcase else None
    new_result = await asyncio.to_thread(
        lambda: db.table("documents")
        .select("document_id, status, authority_level, ingested_by, version_chain")
        .eq("document_id", new_document_id)
        .execute()
    )
    # Repeating an applied supersession re-runs its effects (edges, indexes): the response asks for
    # exactly that when an index was unreachable, and it used to answer 409 "already superseded".
    reapply = (
        old_result.data[0]["status"] == "superseded"
        and bool(new_result.data)
        and new_result.data[0].get("version_chain") == document_id
    )
    if old_result.data[0]["status"] == "superseded" and not reapply:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Document '{document_id}' is already superseded.",
        )
    pinned = site_scope(current_user, None)
    if not new_result.data or (pinned and not tenant.on_visible_site(
        current_user, await tenant.record_site(db, "documents", new_document_id) or pinned, pinned,
    )):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Replacement document '{new_document_id}' not found in vault. Ingest it first.",
        )
    if new_result.data[0]["status"] != "active":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Replacement document '{new_document_id}' is not active.",
        )

    actor = current_user.get("user_id", "unknown")
    approved_moc_id: str | None = None
    graph = GraphService(driver)
    by_level = (old_result.data[0].get("authority_level") or 5) <= GATED_SUPERSEDE_AUTHORITY
    if by_level and not tenant.has_role(current_user, *SUPERSEDE_GATED_ROLES):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Role '{current_user.get('role', '')}' cannot supersede a document of authority "
                   f"{old_result.data[0]['authority_level']}. Required: {sorted(SUPERSEDE_GATED_ROLES)}",
        )
    lost, mark = [], ""
    if not reapply:
        # Replacing a paper closes its limits. That is a change of the limit, so it takes the same second person.
        await _refuse_while_read(db, document_id)
        lost, mark = await replacing(db, graph, document_id)
        if lost:
            await _refuse_while_read(db, new_document_id)
        # A paper that names no plant can be about equipment at several.
        await _refuse_for_another_plant(db, graph, current_user, document_id)
    # Permits take their isolation points from a confirmed drawing, so removing one is a safety decision too.
    isolates = [] if reapply else await graph.isolates(document_id)
    if isolates:  # an approval given before more of the drawing was confirmed is spent
        mark += "." + hashlib.sha256("|".join(isolates).encode()).hexdigest()
    if by_level or lost or isolates:
        moc_id, moc_status = await _supersede_moc(db, document_id, new_document_id, mark)
        if moc_status == "approved":
            approved_moc_id = moc_id
        else:
            if moc_status is None:
                moc_blast = await graph.get_blast_radius(document_id)
                new_row = new_result.data[0]
                # Before the MoC: approval reads the requester from this row, so a MoC must never exist without it.
                await asyncio.to_thread(
                    lambda: db.table("audit_log").insert({
                        "action": "document_supersede_requested",
                        "entity_type": "document",
                        "entity_id": document_id,
                        "performed_by": actor,
                        "details": {"new_document_id": new_document_id, "moc_id": moc_id},
                    }).execute()
                )
                await asyncio.to_thread(
                    lambda: db.table("moc_items").insert({
                        "moc_id": moc_id,
                        "asset_id": moc_asset,
                        "description": (
                            f"Supersede '{document_id}' (authority {old_result.data[0]['authority_level']}) with "
                            f"'{new_document_id}' (authority {new_row.get('authority_level')}, "
                            f"uploaded by {new_row.get('ingested_by')}). Requested by {actor}. "
                            f"{moc_blast['affected_count']} downstream items require review."
                            # Without the values, as in a conflict's own MoC: nobody has checked them yet.
                            + (f" No other document gives the same value for: {', '.join(sorted({limit_label(f['relationship_type']).lower() + ' of ' + f['asset_id'] for f in lost})[:10])}."
                               if lost else "")
                            + (" It is a confirmed drawing: permits stop taking isolation points from it." if isolates else "")
                        ),
                        "conflicting_sources": [{"old": document_id, "new": new_document_id, "limits": mark}],
                        "blast_radius": moc_blast.get("affected", [])[:50],  # cap payload size
                        "status": "pending_approval",
                    }).execute()
                )
                log.info("document.supersede_requested", old=document_id, new=new_document_id, moc_id=moc_id)
            response.status_code = status.HTTP_202_ACCEPTED
            return {
                "status": "pending_moc_approval",
                "old_document_id": document_id,
                "new_document_id": new_document_id,
                "moc_required": True,
                "moc_id": moc_id,
                "message": "Approve the MoC, then repeat this request to apply the supersession.",
            }

    now = datetime.now(UTC)

    # Graph first, vault status last: superseded first, a graph failure left the old edges open and
    # the retry refused. Closing only touches open edges, so a repeat is safe.
    def may(own: list[dict], in_force: dict[str, list[dict]]) -> list[str] | None:
        gone, confirmed, still = replaced(document_id, own, in_force)
        return None if gone and (approved_moc_id is None or not mark.startswith(still)) else confirmed

    closed_count = await (graph.close_validity_windows_for_document(document_id, now) if reapply else graph.replace_document(document_id, now, may))
    if closed_count is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="The limits of this equipment changed a moment ago. Look at them and ask again.",
        )
    await asyncio.to_thread(
        lambda: db.table("documents").update({
            "version_chain": document_id,
        }).eq("document_id", new_document_id).execute()
    )
    await asyncio.to_thread(
        lambda: db.table("documents").update({
            "status": "superseded",
        }).eq("document_id", document_id).execute()
    )
    # Again, for an extraction that wrote its edges after the first close and finished before the status
    # changed. One that finishes later reads the status and closes its own (`_reapply_supersession`).
    closed_count += await graph.close_validity_windows_for_document(document_id, now)

    # Propagate the status to the retrieval indexes. DSQL stays the source of truth, so a
    # failure here is reported rather than raised — but it is NOT swallowed: an un-flagged index
    # keeps serving the old version as current, which is the exact §8 failure this closes.
    index_errors: list[str] = []
    try:
        await es.update(
            index=tenant.store_for(settings_dep.ELASTICSEARCH_INDEX_DOCUMENTS, "demo" if showcase else None),
            id=document_id,
            body={"doc": {"status": "superseded"}},
        )
    except Exception as exc:
        # Only the store name goes back to the caller; the exception text stays in the log
        # (code scanning py/stack-trace-exposure).
        index_errors.append("elasticsearch")
        log.warning("document.supersede_es_update_failed", document_id=document_id, error=str(exc))

    try:
        await VectorStoreService(qdrant, settings_dep).mark_superseded(
            tenant.store_for(settings_dep.QDRANT_COLLECTION_DOCUMENTS, "demo" if showcase else None), document_id
        )
    except Exception as exc:
        index_errors.append("qdrant")
        log.warning("document.supersede_qdrant_update_failed", document_id=document_id, error=str(exc))

    # Blast-radius analysis
    blast = await graph.get_blast_radius(document_id)

    # MoC required if any affected edge had authority_level <= 3 (OEM/Engineering/Regulatory)
    moc_required = any(
        edge.get("edge", {}).get("authority_level", 5) <= 3
        for edge in blast.get("affected", [])
    )
    # A repeat finishes what the first try left undone: the MoC that its audit row names may be missing.
    recorded = await asyncio.to_thread(
        lambda: db.table("audit_log").select("details").eq("action", "document_superseded")
        .eq("entity_id", document_id).limit(1).execute()
    ) if reapply else None
    first = not (recorded and recorded.data)
    moc_id = approved_moc_id
    if approved_moc_id is None and not first:
        moc_id = (recorded.data[0].get("details") or {}).get("moc_created")
    elif moc_required and approved_moc_id is None:
        moc_id = f"MOC-{shortuuid.uuid()[:8].upper()}"

    # Before the MoC: approval reads the requester from this row, so a MoC must never exist without it.
    await asyncio.to_thread(
        lambda: db.table("audit_log").insert({
            "action": "document_superseded" if first else "document_supersede_reapplied",
            "entity_type": "document",
            "entity_id": document_id,
            "performed_by": actor,
            "details": {
                "new_document_id": new_document_id,
                "edges_closed": closed_count,
                "blast_radius_count": blast["affected_count"],
                "moc_created": moc_id,
            },
        }).execute()
    )

    if moc_id and approved_moc_id is None and not (await asyncio.to_thread(
        lambda: db.table("moc_items").select("moc_id").eq("moc_id", moc_id).execute()
    )).data:
        await asyncio.to_thread(
            lambda: db.table("moc_items").insert({
                "moc_id": moc_id,
                "asset_id": moc_asset,
                "description": (
                    f"Document '{document_id}' superseded by '{new_document_id}'. "
                    f"{closed_count} graph edges closed. "
                    f"{blast['affected_count']} downstream items require review."
                ),
                "conflicting_sources": [{"old": document_id, "new": new_document_id}],
                "blast_radius": blast.get("affected", [])[:50],  # cap payload size
                "status": "draft",
            }).execute()
        )

    log.info(
        "document.superseded",
        old=document_id,
        new=new_document_id,
        edges_closed=closed_count,
        blast_radius=blast["affected_count"],
        moc_id=moc_id,
        index_errors=index_errors,
    )
    return {
        "status": "superseded",
        "old_document_id": document_id,
        "new_document_id": new_document_id,
        "edges_closed": closed_count,
        "blast_radius": blast,
        "moc_required": moc_required,
        "moc_id": moc_id,
        # Non-empty means the vault is superseded but an index still serves the old version as
        # current — re-run the supersede once the store is reachable.
        "index_errors": index_errors,
    }
