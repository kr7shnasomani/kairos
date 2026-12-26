"""
Document pipeline — Temporal.io durable workflow.
Crash-resilient: if the activity worker dies mid-ingestion, Temporal resumes
from the last completed activity checkpoint on restart.

Param convention: workflow receives vault_path (not raw bytes) so activities
download directly from S3 — the vault is the source of truth.
"""

import asyncio
import hashlib
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog
from temporalio import activity, workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError, ApplicationError, WorkflowAlreadyStartedError, is_cancelled_exception

log = structlog.get_logger(__name__)

DEFAULT_RETRY = RetryPolicy(
    initial_interval=timedelta(seconds=5),
    backoff_coefficient=2.0,
    maximum_interval=timedelta(minutes=5),
    maximum_attempts=5,
    # A file that is wrong stays wrong: retrying a failed integrity check or an unreadable
    # artifact five times only re-crashes the single ingestion worker with the same input.
    non_retryable_error_types=["BadFile"],
)


# =============================================================================
# Activity helpers — shared client factory (sync, thread-safe)
# =============================================================================

_db_client = None
_redis_client = None
_neo4j_driver = None
_qdrant_client = None
_es_client = None


def _get_db():
    """Returns one cached client per worker process."""
    global _db_client
    if _db_client is None:
        from api.cloud import connect

        _db_client = connect()
    return _db_client


def _get_redis():
    """Returns a cached sync Redis client — one connection per worker process."""
    global _redis_client
    if _redis_client is None:
        import os

        import redis as sync_redis
        _redis_client = sync_redis.from_url(
            os.environ.get("REDIS_URL", "redis://kairos-redis:6379"),
            decode_responses=True,
        )
    return _redis_client


def _get_neo4j_driver():
    """Returns a cached async Neo4j driver — one per worker process."""
    global _neo4j_driver
    if _neo4j_driver is None:
        import os

        from neo4j import AsyncGraphDatabase
        _neo4j_driver = AsyncGraphDatabase.driver(
            os.environ.get("NEO4J_URI", "bolt://kairos-neo4j:7687"),
            auth=(
                os.environ.get("NEO4J_USERNAME", "neo4j"),
                os.environ.get("NEO4J_PASSWORD", "kairos_dev_password"),
            ),
        )
    return _neo4j_driver


async def _group_of(document_id: str, metadata: dict[str, Any]) -> str | None:
    """`demo` when this document belongs to the showcase plant and `public` for a real plant's public record,
    so it is indexed into that sibling collection and index instead of the real ones (`services/tenant.py`).

    Decided in the activity, not the workflow, so the workflow's recorded history is unchanged.
    The asset in the metadata is the cheap signal; otherwise the vault row's `access_tags.site_id`
    (stamped from the uploader's site) is read once.
    """
    from api.services import tenant

    if group := tenant.document_group(metadata):
        return group
    try:
        row = await asyncio.to_thread(
            lambda: _get_db().table("documents").select("access_tags").eq("document_id", document_id).limit(1).execute()
        )
        return tenant.document_group((row.data or [{}])[0])
    except Exception as exc:
        # Raised, not False: guessing "real" put a showcase document into the real collection and
        # index. The indexing activity retries (DEFAULT_RETRY), so a blip only delays it.
        log.warning("index.showcase_lookup_failed", document_id=document_id, error=str(exc))
        raise


def _get_qdrant_client():
    """Returns a cached async Qdrant client — one per worker process."""
    global _qdrant_client
    if _qdrant_client is None:
        import os

        from qdrant_client import AsyncQdrantClient
        _qdrant_client = AsyncQdrantClient(
            url=os.environ.get("QDRANT_URL", "http://kairos-qdrant:6333"),
            api_key=os.environ.get("QDRANT_API_KEY") or None,  # required for Qdrant Cloud (else 403)
        )
    return _qdrant_client


def _get_es_client():
    """Returns a cached async Elasticsearch client — one per worker process."""
    global _es_client
    if _es_client is None:
        import os

        from elasticsearch import AsyncElasticsearch
        _es_client = AsyncElasticsearch(
            [os.environ.get("ELASTICSEARCH_URL", "http://kairos-elasticsearch:9200")]
        )
    return _es_client


# Temporal refuses a step whose input or result passes 2 MB, and the document's text travels between steps.
_MAX_TEXT_BYTES = 1_900_000
_ATTACHMENT_LIST_BYTES = 150_000  # at most 71 names of 255 characters, with the reason a file was not read
_DRAWING_READ_ATTEMPTS = 3


# =============================================================================
# Activity 1: store_in_vault
# =============================================================================

async def _quarantine_once(db, row: dict[str, Any], doc_key: str, document_id: str) -> bool:
    """Insert a pipeline quarantine row unless the same one (content, source document) exists.

    Temporal retries an activity up to five times, and each attempt re-inserted every row, so one
    drawing could leave five copies of each element in the review queue. Returns True if inserted.
    """
    existing = await asyncio.to_thread(
        lambda: db.table("quarantine_items")
        .select("item_id")
        .eq("content", row["content"])
        .eq(f"session_context->>{doc_key}", document_id)
        .limit(1)
        .execute()
    )
    if existing.data:
        return False
    await asyncio.to_thread(lambda: db.table("quarantine_items").insert(row).execute())
    return True


async def _audit_once(db, row: dict[str, Any]) -> None:
    """Insert a pipeline audit row unless this document already has one for the same action (a retried step)."""
    existing = await asyncio.to_thread(
        lambda: db.table("audit_log").select("entity_id")
        .eq("action", row["action"]).eq("entity_id", row["entity_id"]).limit(1).execute()
    )
    if not existing.data:
        await asyncio.to_thread(lambda: db.table("audit_log").insert(row).execute())


async def _announce_review(fields: dict[str, str]) -> None:
    """Tell the review stream. Best effort: the job row already holds the state, and nothing reads this
    stream to act on it, so Redis being down must not fail an ingestion."""
    try:
        await asyncio.to_thread(lambda: _get_redis().xadd("kairos:events:review_required", fields, maxlen=1000))
    except Exception as exc:  # noqa: BLE001
        log.warning("activity.review_event_failed", document_id=fields.get("document_id"), error=str(exc))


@activity.defn
async def store_in_vault(
    document_id: str,
    vault_path: str,
    mime_type: str,
    job_id: str,
) -> dict[str, Any]:
    """
    Downloads the document from S3, verifies its SHA-256 against
    the canonical hash in the documents table, and advances the job to ocr_running.
    The vault is the source of truth — bytes come from Storage, not workflow params.
    """
    db = _get_db()

    # Download raw bytes from vault
    file_bytes = await asyncio.to_thread(
        lambda: db.vault.download(vault_path)
    )
    computed_sha256 = hashlib.sha256(file_bytes).hexdigest()

    # Verify SHA-256 against canonical record
    doc_result = await asyncio.to_thread(
        lambda: db.table("documents")
        .select("sha256_hash")
        .eq("document_id", document_id)
        .execute()
    )
    if not doc_result.data:
        raise ApplicationError(f"Document '{document_id}' not found in vault registry", type="BadFile", non_retryable=True)

    canonical_sha256 = doc_result.data[0]["sha256_hash"]
    if computed_sha256 != canonical_sha256:
        raise ApplicationError(
            f"SHA-256 integrity check FAILED for {document_id}: "
            f"expected={canonical_sha256} computed={computed_sha256}",
            type="BadFile",
            non_retryable=True,
        )

    # Advance job stage → ocr_running
    await asyncio.to_thread(
        lambda: db.table("extraction_jobs").update({
            "pipeline_stage": "ocr_running",
            "progress_pct": 10,
            "started_at": datetime.now(UTC).isoformat(),
        }).eq("job_id", job_id).execute()
    )

    log.info(
        "activity.vault_verified",
        document_id=document_id,
        sha256=computed_sha256,
        bytes=len(file_bytes),
    )
    return {
        "sha256": computed_sha256,
        "bytes_downloaded": len(file_bytes),
        "verified": True,
    }


# =============================================================================
# Activity 2: run_ocr
# =============================================================================

async def _file_email_attachments(db, document_id: str, result: dict[str, Any]) -> list[dict[str, Any]]:
    """File an email's attachments beside it and say in its text what was read. Returns the runs to start."""
    from api.services import tenant
    from api.services.email_archive import file_attachments, said_in_text

    last_try = not activity.in_activity() or activity.info().attempt >= DEFAULT_RETRY.maximum_attempts
    runs, outcome = await file_attachments(db, document_id, result["attachments"], give_up=last_try)
    result["text"] += said_in_text(outcome)
    mail = await asyncio.to_thread(
        lambda: db.table("documents").select("access_tags").eq("document_id", document_id).limit(1).execute()
    )
    group = tenant.document_group(mail.data[0]) if mail.data else None
    # The document page reads the newest of these: which attachments were read, and why others were not.
    await asyncio.to_thread(
        lambda: db.table("audit_log").insert({
            "action": "email_attachments_read", "entity_type": "document", "entity_id": document_id,
            "performed_by": "extraction_pipeline",
            # A showcase document's id carries no DEMO- prefix, so `scope_audit` needs the marker.
            "details": {"attachments": outcome, **tenant.tenant_tag(group)},
        }).execute()
    )
    log.info("activity.email_attachments", document_id=document_id, filed=len(runs), listed=len(outcome))
    return runs


@activity.defn
async def run_ocr(
    document_id: str,
    vault_path: str,
    mime_type: str,
    job_id: str,
    document_type: str = "unknown",
    ocr_reviewed_by: str | None = None,
) -> dict[str, Any]:
    """
    Downloads the document from Storage and runs the OCR pipeline.
    - ocr_reviewed_by   → a person released this scan from the OCR gate; the gate is overridden and logged
    - pid_drawing       → skips OCR; extracts topology via vision model (fixture fallback); routes all elements to quarantine
    - every page read, every span >= 0.7, mean >= 0.5 → advances stage to ner_running
    - otherwise → sets stage to review_required, publishes to kairos:events:review_required
    """
    import json
    import os

    from api.services.ocr import OCRService
    from api.services.tenant import PIPELINE_SUBMITTER

    db = _get_db()

    # ── PID drawing fast path: topology extraction, no OCR ──────────────────
    if document_type == "pid_drawing":
        from api.services import tenant
        from api.services.graph import GraphService
        from api.services.pid import PIDService, sheet_count

        # A NULL asset means real, so a showcase drawing's review rows carry the showcase asset; they
        # showed in real review queues and fed real statistics when disputed.
        vault_row = await asyncio.to_thread(
            lambda: db.table("documents").select("authority_level, ingested_at, access_tags")
            .eq("document_id", document_id).limit(1).execute()
        )
        doc_row = vault_row.data[0]  # store_in_vault has already refused a document with no row
        row_asset = tenant.DEMO_GENERAL_ASSET if tenant.is_demo_document(doc_row) else None
        # The drawing carries the level its uploader was allowed, like any other document. A fixed 3 here
        # let any upload typed as a P&ID stand as OEM-grade evidence.
        authority_level = doc_row["authority_level"]

        # Path B (Layer 3): extract real topology from the drawing with a cloud vision
        # model — vision-understanding, not OCR (OCR would destroy the connections).
        # Falls back to the demo fixture if the model is unreachable/unparseable so the
        # pipeline always completes; every element is human-verified downstream regardless.
        # Path A (custom YOLOv9+LayoutLMv3 on GPU) is the future upgrade — see ARCHITECTURE.md.
        # The manifest is stored before anything else and reused by a retry: a second reading of the same
        # drawing can number its elements differently, and the review queue and graph would hold both.
        manifest_key = f"PID_TOPOLOGY_MANIFEST:{document_id}"
        stored = await asyncio.to_thread(
            lambda: db.table("quarantine_items").select("session_context").eq("content", manifest_key).limit(1).execute()
        )
        if stored.data:
            topology = stored.data[0]["session_context"]["topology"]
            topology_source = stored.data[0]["session_context"]["topology_source"]
        else:
            fixture_path = os.path.join(os.path.dirname(__file__), "..", "fixtures", "pid_topology_mock.json")
            file_bytes = await asyncio.to_thread(
                lambda: db.vault.download(vault_path)
            )
            # The upload route refuses these at once, but only where the PDF library is installed.
            sheets = await asyncio.to_thread(sheet_count, file_bytes, mime_type)
            if sheets is not None and sheets != 1:
                raise ApplicationError(f"P&ID has {sheets} sheets", type="SheetCount", non_retryable=True)
            topology = await PIDService().extract_topology(file_bytes, mime_type)
            topology_source = "vision_model"
            if topology is None:
                # Once stored, the stand-in stays with the drawing, so one bad moment of the model must not
                # decide it: the first tries fail the step and Temporal runs it again.
                if activity.in_activity() and activity.info().attempt < _DRAWING_READ_ATTEMPTS:
                    raise ApplicationError(f"drawing {document_id} could not be read", type="DrawingUnread")
                log.warning("pid.vlm_unavailable_using_fixture", document_id=document_id)
                with open(fixture_path) as f:
                    topology = json.load(f)
                topology_source = "demo_fixture"
            # One manifest item with the full topology JSON — serves GET /topology
            await asyncio.to_thread(
                lambda: db.table("quarantine_items").insert({
                    "asset_id": row_asset,
                    "content": manifest_key,
                    "input_type": "deviation_flag",
                    "submitted_by": PIPELINE_SUBMITTER,
                    "session_context": {
                        "source_document_id": document_id,
                        "element_type": "topology_manifest",
                        "topology": topology,
                        "topology_source": topology_source,
                    },
                }).execute()
            )

        graph = GraphService(_get_neo4j_driver())
        # Part of each edge's id, so it must be the same on a retry: the clock gave every attempt its own edges.
        valid_from = datetime.fromisoformat(doc_row["ingested_at"].replace("Z", "+00:00"))

        # Merge Document node with pid_topology type so edges can point to it
        await graph.merge_document_node(document_id, {"document_type": "pid_topology", "authority_level": authority_level})

        # Flatten all topology elements into one iterable
        all_elements = (
            [{"element_group": "equipment_nodes", **e} for e in topology.get("equipment_nodes", [])]
            + [{"element_group": "isolation_valves", **v} for v in topology.get("isolation_valves", [])]
            + [{"element_group": "instrumentation_loops", **loop} for loop in topology.get("instrumentation_loops", [])]
            + [{"element_group": "isolation_boundaries", **b} for b in topology.get("isolation_boundaries", [])]
        )

        element_count = 0
        for elem in all_elements:
            elem_id = elem["id"]
            elem_group = elem["element_group"]
            # The model's element ids ("TOPO-EQ-001") repeat across drawings, so the graph node id is
            # scoped to this document. DSQL rows and the manifest keep the raw id.
            node_id = graph.topology_node_id(document_id, elem_id)

            # Merge Concept node so the KNOWLEDGE_EDGE MATCH succeeds
            await graph.merge_concept_node(node_id, {
                "label": elem.get("tag") or elem.get("loop_id") or elem.get("boundary_id") or elem_id,
                "element_type": elem_group,
                "source_document_id": document_id,
            })

            # Unverified edge: Document -[CONTAINS_TOPOLOGY_ELEMENT]-> Concept. A failure raises and the
            # activity retries: swallowed, an engineer could confirm a valve the graph never received.
            await graph.create_knowledge_edge(
                source_id=document_id,
                source_label="Document",
                target_id=node_id,
                target_label="Concept",
                relationship_type="CONTAINS_TOPOLOGY_ELEMENT",
                valid_from=valid_from,
                authority_level=authority_level,
                document_id=document_id,
                confidence=0.85,
                verification_status="unverified",
            )

            # Each element → quarantine for human element-by-element engineer verification
            ctx = {k: v for k, v in elem.items() if k != "element_group"}
            ctx["source_document_id"] = document_id
            ctx["element_group"] = elem_group
            if tenant.document_group(doc_row) == "public":
                element_count += 1  # nobody changes a public record, so there is nothing to verify
                continue
            await _quarantine_once(db, {
                "asset_id": row_asset,
                "content": f"PID element: {elem_id} ({elem_group})",
                "input_type": "deviation_flag",
                "submitted_by": PIPELINE_SUBMITTER,
                "session_context": ctx,
            }, "source_document_id", document_id)
            element_count += 1

        await asyncio.to_thread(
            lambda: db.table("extraction_jobs").update({
                "pipeline_stage": "pid_topology_queued",
                "progress_pct": 80,
                "entity_count": element_count,
            }).eq("job_id", job_id).execute()
        )

        log.info("activity.pid_topology_extracted", document_id=document_id, elements=element_count)
        return {
            "pid_drawing": True,
            "text": "",
            "overall_confidence": 1.0,
            "requires_review": False,
            "element_count": element_count,
            "topology_source": topology_source,
        }
    # ── End PID fast path ───────────────────────────────────────────────────

    # Download bytes from vault (activities re-download independently — vault is truth)
    file_bytes = await asyncio.to_thread(
        lambda: db.vault.download(vault_path)
    )

    # Run extraction
    ocr = OCRService()
    result = await ocr.extract_text(file_bytes, mime_type=mime_type)
    # As Temporal stores it: JSON with every non-ASCII character escaped, so Hindi text is six times its length.
    # Before the attachments are filed: a run that ends here never starts theirs.
    if len(json.dumps(result.get("text", ""))) > _MAX_TEXT_BYTES - (_ATTACHMENT_LIST_BYTES if result.get("attachments") else 0):
        raise ApplicationError(f"{document_id} holds too much text for one run", type="TooLong", non_retryable=True)
    attachment_runs = await _file_email_attachments(db, document_id, result) if result.get("attachments") else []

    overall_confidence = result.get("overall_confidence", 0.0)
    low_confidence_spans = result.get("low_confidence_spans", 0)
    min_span_confidence = result.get("min_span_confidence", 1.0)
    from api.services.ocr import ocr_review_reason

    review_reason = ocr_review_reason(result)
    if review_reason and review_reason != "page_unread" and ocr_reviewed_by:
        # POST /documents/{id}/ocr-review/release: a person looked at the scan and accepted it. Human
        # authority overrides the gate; the override is logged and audited, never silent.
        log.warning("activity.ocr_gate_released", document_id=document_id, reason=review_reason,
                    reviewed_by=ocr_reviewed_by, overall_confidence=overall_confidence,
                    low_confidence_spans=low_confidence_spans)
        review_reason = None
    requires_review = review_reason is not None

    if review_reason:
        # Route to human review — the pipeline stops here. Any span the model doubts holds the document
        # whatever its average, and so does a page that could not be read at all.
        error = {
            "page_unread": (
                f"Page {result.get('page_unread')} of {result.get('page_count')} could not be read. "
                "Release the document to read it again, or reject it and upload a clearer copy."
            ),
            "low_ocr_confidence": result.get("error") or "OCR confidence below threshold (< 0.5)",
            "low_confidence_spans": (
                f"OCR span-confidence gate: {low_confidence_spans} span(s) below 0.7 "
                f"(min={min_span_confidence:.3f}, overall={overall_confidence:.3f})"
            ),
        }[review_reason]
        await asyncio.to_thread(
            lambda: db.table("extraction_jobs").update({
                "pipeline_stage": "review_required",
                "progress_pct": 20,
                "ocr_confidence": overall_confidence,
                "review_pending": 1,
                "error": error,
            }).eq("job_id", job_id).execute()
        )
        await _announce_review({
            "document_id": document_id,
            "job_id": job_id,
            "reason": review_reason,
            "ocr_confidence": str(overall_confidence),
            "low_confidence_spans": str(low_confidence_spans),
            "min_span_confidence": str(min_span_confidence),
            "extraction_method": result.get("extraction_method", "unknown"),
            "timestamp": datetime.now(UTC).isoformat(),
        })
        log.warning(
            "activity.ocr_review_required",
            document_id=document_id,
            reason=review_reason,
            overall_confidence=overall_confidence,
            low_confidence_spans=low_confidence_spans,
            min_span_confidence=min_span_confidence,
            page_unread=result.get("page_unread"),
        )

    else:
        # Advance to NER stage
        await asyncio.to_thread(
            lambda: db.table("extraction_jobs").update({
                "pipeline_stage": "ner_running",
                "progress_pct": 30,
                "ocr_confidence": overall_confidence,
            }).eq("job_id", job_id).execute()
        )
        log.info(
            "activity.ocr_complete",
            document_id=document_id,
            confidence=overall_confidence,
            method=result.get("extraction_method"),
            block_count=result.get("block_count", 0),
        )

    return {
        "text": result.get("text", ""),
        "overall_confidence": overall_confidence,
        "requires_review": requires_review,
        "low_confidence_spans": low_confidence_spans,
        "min_span_confidence": min_span_confidence,
        "block_count": result.get("block_count", 0),
        "extraction_method": result.get("extraction_method", "unknown"),
        "attachment_runs": attachment_runs,
    }


async def _register(db, group: str | None) -> tuple[dict[str, str], dict[str, str | None]]:
    """The equipment a document of `group` may name: (name -> asset id, asset id -> site).

    Confirmed aliases only: an unconfirmed one is this pipeline's own guess, and resolving later documents
    through it would turn one wrong guess into a standing link (the API side filters the same way). A
    showcase or public alias must not capture the same tag in another group's document.
    """
    from api.dsql import every_row
    from api.services.tenant import asset_group

    aliases, assets = await asyncio.gather(
        asyncio.to_thread(every_row, db.table("asset_alias_map").select("alias, canonical_asset_id")
                          .eq("confirmed", True).order("alias")),
        asyncio.to_thread(every_row, db.table("assets").select("asset_id, site_id").order("asset_id")),
    )
    names: dict[str, str] = {}
    for name, asset in [(r["alias"], r["canonical_asset_id"]) for r in aliases] + [(r["asset_id"],) * 2 for r in assets]:
        if name == asset or asset_group(asset) in (None, group):
            names.setdefault(name, asset)
            names.setdefault(name.upper().replace(" ", ""), asset)
    return names, {r["asset_id"]: r.get("site_id") for r in assets}


# =============================================================================
# Activity 3: run_ner
# =============================================================================

@activity.defn
async def run_ner(document_id: str, text: str, job_id: str) -> dict[str, Any]:
    """Step 3: NER entity extraction — NVIDIA NIM, degrades gracefully when model absent."""
    from api.services.ner import NERService

    db = _get_db()
    ner = NERService()
    result = await ner.extract_entities(text)
    names, _ = await _register(db, await _group_of(document_id, {}))
    entities = result.get("entities", [])
    entities += ner.registered_tags(text, names, entities)

    await asyncio.to_thread(
        lambda: db.table("extraction_jobs").update({
            "pipeline_stage": "graph_linking",
            "progress_pct": 50,
            "entity_count": len(entities),
        }).eq("job_id", job_id).execute()
    )
    log.info("activity.ner_complete", document_id=document_id, entity_count=len(entities))
    return {
        "entities": entities,
        "requires_annotation": result.get("requires_annotation", False),
    }


# =============================================================================
# Activity 4: link_to_graph
# =============================================================================

@activity.defn
async def link_to_graph(
    document_id: str,
    entities: list[dict[str, Any]],
    asset_id: str | None,
    authority_level: int,
    job_id: str,
) -> dict[str, Any]:
    """
    Step 4: Resolve ASSET_TAG entities to canonical assets and write KNOWLEDGE_EDGE rows.
    Confidence >= 0.7 + resolved → unverified graph edge.
    Confidence < 0.7 or unresolved → quarantine_items (never auto-promotes to canonical graph).
    """
    from api.services.conflicts import file_conflict
    from api.services.graph import GraphService
    from api.services.ner import NERService
    from api.services.tenant import PIPELINE_SUBMITTER

    db = _get_db()
    graph = GraphService(_get_neo4j_driver())
    ner = NERService()

    doc_meta = await asyncio.to_thread(
        lambda: db.table("documents")
        .select("document_type, occurred_at, ingested_at, access_tags")
        .eq("document_id", document_id)
        .execute()
    )
    doc_row = doc_meta.data[0] if doc_meta.data else {}
    from api.config import Settings
    from api.services import tenant

    group = tenant.asset_group(asset_id) or tenant.document_group(doc_row)
    alias_map, sites = await _register(db, group)
    doc_site = sites.get(asset_id) or (doc_row.get("access_tags") or {}).get("site_id")

    def may_link(cid: str | None) -> bool:
        """Only equipment of the document's own plant. Two plants both have a P-101, and a site that is not
        known on either side proves nothing; the asset the document was filed for always links."""
        if not cid or cid == asset_id:
            return True
        elsewhere = doc_site and sites.get(cid) and sites[cid] != doc_site
        return tenant.link_allowed(group, cid) and not elsewhere

    doc_type = doc_row.get("document_type", "unknown")
    await graph.merge_document_node(document_id, {"authority_level": authority_level, "document_type": doc_type})

    # Circuit breaker pre-flight: check Z-score per asset_class before any graph writes
    from api.services.circuit_breaker import CircuitBreakerService
    cb = CircuitBreakerService(db)

    candidate_ids = list({
        cid for cid in (
            ner.resolve_asset_tag(e.get("text", ""), alias_map)
            for e in entities
            if e.get("entity_type") == "ASSET_TAG" and e.get("confidence", 0.0) >= 0.7
        ) if cid and may_link(cid)
    })

    # An unresolved tag links the document to the asset it was uploaded for, so that class counts too.
    if asset_id and asset_id not in candidate_ids and any(
        e.get("entity_type") == "ASSET_TAG" and e.get("confidence", 0.0) >= 0.7
        and not ner.resolve_asset_tag(e.get("text", ""), alias_map)
        for e in entities
    ):
        candidate_ids.append(asset_id)

    asset_class_map: dict[str, str] = {}
    if candidate_ids:
        asset_rows = await asyncio.to_thread(
            lambda: db.table("assets").select("asset_id, equipment_class").in_("asset_id", candidate_ids).execute()
        )
        asset_class_map = {
            r["asset_id"]: (r.get("equipment_class") or "unknown")
            for r in (asset_rows.data or [])
        }

    checked_classes: dict[str, dict] = {}
    for cid in candidate_ids:
        ac = asset_class_map.get(cid, "unknown")
        if ac not in checked_classes:
            checked_classes[ac] = await cb.check(ac)

    halted_classes = [ac for ac, r in checked_classes.items() if r["halted"]]
    if halted_classes:
        await _announce_review({
            "document_id": document_id,
            "reason": "circuit_breaker_halted",
            "halted_classes": ",".join(halted_classes),
            "job_id": job_id,
        })
        log.warning(
            "activity.link_to_graph.circuit_breaker_halted",
            document_id=document_id,
            halted_classes=halted_classes,
        )
        return {
            "edges_created": 0,
            "quarantine_count": 0,
            "circuit_breaker_halted": True,
            "halted_classes": halted_classes,
        }

    now = datetime.now(UTC)

    # ------------------------------------------------------------------------------------
    # Canonical valid_from, and ingest lag as an observation only.
    #
    # `valid_from` is when the fact *became true*, which is the source document's own date.
    # A 2019 maintenance report ingested in 2026 is valid from 2019 — that is history, not
    # skew, and Layer 4's time-travel queries depend on it.
    #
    # This block used to treat `occurred_at` vs `ingested_at` as clock drift and, beyond a
    # 60-minute tolerance, **overwrite `valid_from` with `ingested_at`** — silently rewriting
    # the true date of every historical document to its upload time. It never fired only
    # because `occurred_at` is NULL across the current corpus (measured 2026-08-17: 0 of 24);
    # it would have corrupted the validity windows the moment real source dates arrived.
    #
    # Real drift is the *same* event reported by two source systems at two different times —
    # `services/timestamp_alignment.py`, surfaced at `GET /governance/timestamp-drift`. The
    # gap measured here is **ingest lag**: worth recording, never a reason to move `valid_from`.
    # ------------------------------------------------------------------------------------
    _ingested_str = doc_row.get("ingested_at")
    _occurred_str = doc_row.get("occurred_at")
    _ingested_dt = (
        datetime.fromisoformat(_ingested_str.replace("Z", "+00:00"))
        if _ingested_str else now
    )
    canonical_valid_from = _ingested_dt
    settings = Settings()

    if _occurred_str:
        try:
            _source_dt = datetime.fromisoformat(_occurred_str.replace("Z", "+00:00"))
        except ValueError:
            _source_dt = None
            log.warning("activity.occurred_at_unparseable", document_id=document_id, value=_occurred_str)

        if _source_dt is not None:
            # A future-dated source timestamp is the one genuinely unsafe case: the authority
            # pre-filter is `r.valid_from <= $as_of`, so a year-3000 date would hide the edge
            # from every present-day query. Fall back to ingest time and say so.
            if _source_dt > now:
                log.warning(
                    "activity.occurred_at_in_future",
                    document_id=document_id,
                    source_ts=_occurred_str,
                )
            else:
                canonical_valid_from = _source_dt

                _lag = (_ingested_dt - _source_dt).total_seconds() / 60
                _tol = settings.TIMESTAMP_DRIFT_TOLERANCE_MINUTES
                if abs(_lag) > _tol:
                    await _audit_once(db, {
                        "action": "ingest_lag_recorded",
                        "entity_type": "document",
                        "entity_id": document_id,
                        "performed_by": PIPELINE_SUBMITTER,
                        "details": {
                            "source_ts": _occurred_str,
                            "ingested_ts": _ingested_str,
                            "lag_minutes": round(_lag, 2),
                            "note": "observation only — valid_from uses the source timestamp",
                            # A showcase document's id carries no DEMO- prefix, so `scope_audit` needs the marker.
                            **tenant.tenant_tag(group),
                        },
                    })
                    log.info(
                        "activity.ingest_lag_recorded",
                        document_id=document_id,
                        lag_minutes=round(_lag, 2),
                        source_ts=_occurred_str,
                    )

    # ------------------------------------------------------------------------------------
    # Cross-system timestamp alignment — ON THE INGESTION PATH (Layer 4).
    #
    # The design places this check "before committing any validity window to the graph", but it
    # only ever ran on Layer-8 compound events. The stated blocker was that documents have no
    # correlation concept: `compound_event_id` is events-only.
    #
    # They do have one. A document and an operational event that describe the **same asset**
    # inside the correlation window, reported by **different source systems**, are the same
    # physical action seen twice — which is exactly what drift means here. So the document is
    # correlated against sibling events rather than against other documents, and the existing
    # pure `analyse()` does the comparison unchanged.
    #
    # Report-only: `TIMESTAMP_DRIFT_ENFORCE` ships off, and `valid_from` is NOT moved. Silently
    # rewriting a document's date to a historian clock would corrupt exactly the time-travel
    # this is meant to protect.
    # ------------------------------------------------------------------------------------
    if _occurred_str and asset_id:
        try:
            from api.services.timestamp_alignment import TimestampAlignmentService

            _window = settings.LATE_ARRIVAL_WINDOW_MINUTES
            _lo = (canonical_valid_from - timedelta(minutes=_window)).isoformat()
            _hi = (canonical_valid_from + timedelta(minutes=_window)).isoformat()
            _siblings = await asyncio.to_thread(
                lambda: db.table("operational_events")
                .select("event_id, source_system, occurred_at")
                .eq("asset_id", asset_id)
                .gte("occurred_at", _lo)
                .lte("occurred_at", _hi)
                .limit(20)
                .execute()
            )
            _rows = list(_siblings.data or [])
            if _rows:
                _doc_source = doc_row.get("source_system") or "unknown"
                _alignment = TimestampAlignmentService.analyse(
                    [{"source_system": _doc_source, "occurred_at": _occurred_str,
                      "event_id": document_id}] + _rows,
                    tolerance_minutes=settings.TIMESTAMP_DRIFT_TOLERANCE_MINUTES,
                )
                if _alignment.get("drift_detected"):
                    await _audit_once(db, {
                        "action": "timestamp_drift_detected",
                        "entity_type": "document",
                        "entity_id": document_id,
                        "performed_by": PIPELINE_SUBMITTER,
                        "details": {
                            **_alignment,
                            "correlated_events": [r["event_id"] for r in _rows],
                            "note": (
                                "cross-system drift on the ingestion path — reported only; "
                                "valid_from still uses this document's own source timestamp"
                            ),
                            **tenant.tenant_tag(group),
                        },
                    })
                    log.warning(
                        "activity.ingest_timestamp_drift",
                        document_id=document_id,
                        drift_minutes=_alignment.get("drift_minutes"),
                        sources=_alignment.get("sources"),
                    )
        except Exception as exc:  # noqa: BLE001 — alignment is advisory, never blocks ingestion
            log.warning("activity.ingest_alignment_failed", document_id=document_id, error=str(exc))

    edges_created = 0
    failed_links = 0
    quarantine_count = 0
    people_linked = 0
    orgs_linked = 0

    # ---------------------------------------------------------------------
    # Layer 4 — materialise PERSON / ORGANIZATION as first-class graph nodes.
    #
    # The design names six node types (Asset, Event, Document, Concept, Person, Organisation);
    # only three were ever written. NER already extracted people and organisations and the schema
    # already declared uniqueness constraints for both — the entities were simply dropped on the
    # floor here, because the loop below skips every entity that is not an ASSET_TAG. So
    # "which people have touched this equipment" could not be answered from the graph at all.
    #
    # Same confidence bar as asset tags (0.7): below it the mention is a candidate, not a fact,
    # and Layer 6's rule is that low-confidence extractions go to quarantine and never to the
    # graph. Edges are `unverified` like every other extracted edge — a human promotes them.
    # ---------------------------------------------------------------------
    for entity in entities:
        etype = (entity.get("entity_type") or "").upper()
        if etype not in ("PERSON", "ORGANIZATION"):
            continue
        text = (entity.get("text") or "").strip()
        confidence = entity.get("confidence", 0.0)
        if not text or confidence < 0.7:
            continue
        try:
            await graph.link_mention(
                document_id, etype, text, source="ner_extraction", valid_from=canonical_valid_from,
                authority_level=authority_level, confidence=confidence,
            )
            if etype == "PERSON":
                people_linked += 1
            else:
                orgs_linked += 1
            edges_created += 1
        except Exception as exc:
            failed_links += 1
            log.warning(
                "link.entity_node_failed",
                entity_type=etype, text=text, document_id=document_id, error=str(exc),
            )

    if people_linked or orgs_linked:
        log.info(
            "link.entity_nodes_materialised",
            document_id=document_id, people=people_linked, organisations=orgs_linked,
        )

    for entity in entities:
        if entity.get("entity_type") != "ASSET_TAG":
            continue

        confidence = entity.get("confidence", 0.0)
        raw_tag = entity.get("text", "")

        # Low confidence → quarantine regardless of resolution; never touch the graph
        if confidence < 0.7:
            if group == "public":
                continue  # nobody changes a public record, so there is nothing to review
            if await _quarantine_once(db, {
                "asset_id": asset_id,
                "content": f"Low-confidence entity: '{raw_tag}' (confidence={confidence:.2f})",
                "input_type": "deviation_flag",
                "submitted_by": PIPELINE_SUBMITTER,
                "session_context": {"document_id": document_id, "entity": entity},
            }, "document_id", document_id):
                quarantine_count += 1
            continue

        canonical_id = ner.resolve_asset_tag(raw_tag, alias_map)
        if not may_link(canonical_id):
            # The extractor sometimes names an asset the page does not (its own prompt example, EQ-101, turned up
            # in 290 short showcase documents). A document never links to another plant's asset: no edge, and no
            # review item for a tag that is not in the document.
            log.info("link.cross_plant_skipped", document_id=document_id, tag=raw_tag, asset_id=canonical_id)
            continue

        if canonical_id:
            # Resolved: write unverified edge — human must verify before it becomes canonical
            try:
                result = await graph.create_knowledge_edge(
                    source_id=canonical_id,
                    source_label="Asset",
                    target_id=document_id,
                    target_label="Document",
                    relationship_type="DOCUMENTED_BY",
                    valid_from=canonical_valid_from,
                    authority_level=authority_level,
                    document_id=document_id,
                    confidence=confidence,
                    verification_status="unverified",
                )
                edges_created += result["written"]
                if not result["written"]:  # trying again would not help
                    log.warning("link.asset_not_in_graph", asset_id=canonical_id, document_id=document_id)

                conflict = result.get("conflict")
                if conflict:
                    await file_conflict(db, conflict, canonical_id, now, edge_id=result["edge_id"])
                    log.info("link.conflict_detected", asset_id=canonical_id, track=conflict["track"],
                             parameter=conflict["parameter"])
            except Exception as exc:
                failed_links += 1
                log.warning("link.edge_create_failed", asset_id=canonical_id, document_id=document_id, error=str(exc))
        else:
            # Unresolved: register as unconfirmed alias candidate (if we have a parent asset) + quarantine.
            # Still create a graph edge from the explicitly-passed asset_id so the document
            # appears in that asset's knowledge even when NER can't confirm the specific tag.
            #
            # Dates, record/document numbers and family references are tag-shaped but name no
            # equipment, so they are neither alias candidates nor review work — proposing
            # "JAN-2025 → EQ-101" buried the queue. The fallback edge below still links the document.
            reference = ner.is_reference_identifier(raw_tag)
            if reference:
                log.info("link.reference_identifier_skipped", document_id=document_id, tag=raw_tag)
            # A showcase document or a public record proposes none: an alias is unique across all plants, so
            # its guess would hold a tag the real plant may need.
            if asset_id and not reference and not group:
                try:
                    normalized = raw_tag.strip().upper().replace(" ", "")
                    await asyncio.to_thread(
                        lambda na=normalized: db.table("asset_alias_map").upsert({
                            "canonical_asset_id": asset_id,
                            "alias": na,
                            "alias_source": f"ner_extraction:{document_id}",
                            "confidence": confidence,
                            "confirmed": False,
                        }, on_conflict="alias", ignore_duplicates=True).execute()
                    )
                except Exception as exc:
                    log.warning("link.alias_insert_failed", alias=raw_tag, error=str(exc))

            if asset_id:
                try:
                    result = await graph.create_knowledge_edge(
                        source_id=asset_id,
                        source_label="Asset",
                        target_id=document_id,
                        target_label="Document",
                        relationship_type="DOCUMENTED_BY",
                        valid_from=canonical_valid_from,
                        authority_level=authority_level,
                        document_id=document_id,
                        confidence=confidence,
                        verification_status="unverified",
                    )
                    edges_created += result["written"]
                    log.info("link.fallback_edge", asset_id=asset_id, document_id=document_id, unresolved_tag=raw_tag, written=result["written"])
                except Exception as exc:
                    failed_links += 1
                    log.warning("link.fallback_edge_failed", asset_id=asset_id, document_id=document_id, error=str(exc))

            if reference or group == "public":
                continue
            # One review item per unresolved tag per asset. Chunked extraction and several documents
            # naming the same part number used to queue "FSL-2240B" three times over.
            content = f"Unresolved asset tag: '{raw_tag}'"
            already_queued = await asyncio.to_thread(
                lambda c=content: db.table("quarantine_items")
                .select("item_id")
                .eq("content", c)
                .eq("review_status", "pending")
                .limit(1)
                .execute()
            )
            if already_queued.data:
                log.info("link.unresolved_tag_already_queued", document_id=document_id, tag=raw_tag)
                continue
            await asyncio.to_thread(
                lambda e=entity, rt=raw_tag: db.table("quarantine_items").insert({
                    "asset_id": asset_id,
                    "content": f"Unresolved asset tag: '{rt}'",
                    "input_type": "deviation_flag",
                    "submitted_by": PIPELINE_SUBMITTER,
                    "session_context": {"document_id": document_id, "entity": e},
                }).execute()
            )
            quarantine_count += 1

    # Persist edge count so GET /documents/{id}/status can report it
    await asyncio.to_thread(
        lambda: db.table("extraction_jobs").update({
            "graph_edges": edges_created,
        }).eq("job_id", job_id).execute()
    )

    if failed_links:
        # Everything that could be written is. Failing the step runs it again, and each write finds what an
        # earlier attempt left; before, the document finished as complete with links missing.
        raise RuntimeError(f"{failed_links} graph link(s) failed for {document_id}")

    log.info(
        "activity.link_to_graph_complete",
        document_id=document_id,
        edges=edges_created,
        quarantined=quarantine_count,
    )
    return {"edges_created": edges_created, "quarantine_count": quarantine_count}


# =============================================================================
# Activity 5: index_vectors
# =============================================================================

@activity.defn
async def index_vectors(
    document_id: str,
    text: str,
    metadata: dict[str, Any],
    job_id: str,
) -> dict[str, Any]:
    """
    Step 5: Chunk text and index embeddings into Qdrant kairos_documents collection.
    Embedding via Jina AI (primary) with Ollama nomic-embed-text as fallback.
    """
    from api.config import Settings
    from api.services import tenant
    from api.services.llm import LLMService
    from api.services.vector_store import VectorStoreService

    if not text.split():
        return {"chunks_indexed": 0}
    settings = Settings()
    collection = tenant.store_for(settings.QDRANT_COLLECTION_DOCUMENTS, await _group_of(document_id, metadata))
    # A failed embedding raises, so Temporal retries the activity.
    chunks_indexed = await VectorStoreService(_get_qdrant_client(), settings).index_document(
        collection, document_id, text, LLMService(settings).embed,
        asset_id=metadata.get("asset_id"), authority_level=metadata.get("authority_level", 5),
    )

    log.info("activity.index_vectors_complete", document_id=document_id, chunks=chunks_indexed)
    return {"chunks_indexed": chunks_indexed}


# =============================================================================
# Activity 6: index_text
# =============================================================================

@activity.defn
async def index_text(
    document_id: str,
    text: str,
    metadata: dict[str, Any],
    job_id: str,
) -> dict[str, Any]:
    """
    Step 6: Index full document content into Elasticsearch kairos_documents index.
    Always succeeds — ES is always available in the stack. Used for exact/keyword search.
    """
    from api.config import Settings
    from api.services.search_engine import SearchEngineService

    await SearchEngineService(_get_es_client(), Settings()).index_document(
        document_id, text,
        group=await _group_of(document_id, metadata),
        asset_id=metadata.get("asset_id"),
        title=metadata.get("title", document_id),
        document_type=metadata.get("document_type", "unknown"),
        authority_level=metadata.get("authority_level", 5),
    )

    log.info("activity.index_text_complete", document_id=document_id)
    return {"indexed": True}


async def _reapply_supersession(document_id: str) -> None:
    """Close what this run just wrote if the document was superseded while it was being read.

    Superseding closes the graph edges and flags both indexes at that moment; a pipeline still running
    then wrote them back as current. This is the last step of every run, after all its writes, so
    whichever of the two finishes second closes them.
    """
    from elasticsearch import NotFoundError

    from api.config import Settings
    from api.services import tenant
    from api.services.graph import GraphService
    from api.services.vector_store import VectorStoreService

    row = await asyncio.to_thread(
        lambda: _get_db().table("documents").select("status, access_tags").eq("document_id", document_id).limit(1).execute()
    )
    if not row.data or row.data[0].get("status") != "superseded":
        return
    settings = Settings()
    group = tenant.document_group(row.data[0])
    await GraphService(_get_neo4j_driver()).close_validity_windows_for_document(document_id, datetime.now(UTC))
    try:
        await _get_es_client().update(
            index=tenant.store_for(settings.ELASTICSEARCH_INDEX_DOCUMENTS, group),
            id=document_id, body={"doc": {"status": "superseded"}},
        )
    except NotFoundError:
        pass  # a drawing, or a run that stopped before indexing
    await VectorStoreService(_get_qdrant_client(), settings).mark_superseded(
        tenant.store_for(settings.QDRANT_COLLECTION_DOCUMENTS, group), document_id
    )
    log.warning("activity.superseded_during_ingest", document_id=document_id)


@activity.defn
async def mark_complete(job_id: str, document_id: str) -> None:
    """Sets pipeline_stage to 'complete' and progress to 100 in extraction_jobs."""
    await _reapply_supersession(document_id)
    db = _get_db()
    await asyncio.to_thread(
        lambda: db.table("extraction_jobs").update({
            "pipeline_stage": "complete",
            "progress_pct": 100,
            "completed_at": datetime.now(UTC).isoformat(),
        }).eq("job_id", job_id).execute()
    )
    log.info("activity.pipeline_complete", document_id=document_id, job_id=job_id)


@activity.defn
async def mark_failed(job_id: str, document_id: str, error: str) -> None:
    """Sets pipeline_stage to 'failed' with a reason a person can act on. Uploading the same file again
    re-runs it (POST /documents/ingest). Without this a run that gave up showed as in progress for good."""
    await asyncio.to_thread(
        lambda: _get_db().table("extraction_jobs").update({
            "pipeline_stage": "failed", "error": error,
        }).eq("job_id", job_id).execute()
    )
    log.error("activity.pipeline_failed", document_id=document_id, job_id=job_id, error=error)
    await _reapply_supersession(document_id)


# =============================================================================
# Workflow — orchestrates all activities with early-exit on review_required
# =============================================================================

_STEP = {
    "store_in_vault": "checking the stored file",
    "run_ocr": "reading the document",
    "run_ner": "extracting entities",
    "link_to_graph": "linking it to the knowledge graph",
    "index_vectors": "indexing it for search",
    "index_text": "indexing it for search",
    "mark_complete": "finishing",
}


def _failure_reason(exc: ActivityError) -> str:
    if getattr(exc.cause, "type", None) == "BadFile":
        return "The stored file is missing from the vault or does not match its recorded fingerprint. Nothing was extracted."
    if getattr(exc.cause, "type", None) == "SheetCount":
        return "A P&ID is read one sheet at a time and this file has more than one. Split it and upload each sheet."
    if getattr(exc.cause, "type", None) == "TooLong":
        return "This file holds more text than one document can carry, about 1.9 million characters (fewer in Hindi and other scripts). Split it and upload each part."
    return (
        f"Extraction stopped while {_STEP.get(exc.activity_type, 'processing the document')}. "
        "The file is safe in the vault. Upload the same file again to retry."
    )


# How a job held by the circuit breaker reads. `workers/release_held.py` finds such jobs by the first words and
# looks for the class names in it, since a job row has no column for them.
HELD_PREFIX = "Indexed for search, but not linked to its assets: linking is paused for "


def held_error(classes: list[str]) -> str:
    return (
        f"{HELD_PREFIX}{', '.join(classes)} after unusual extraction results. "
        "It is linked by itself once linking resumes."
    )


@workflow.defn
class DocumentIngestionWorkflow:
    """
    Durable ingestion workflow. Crash-resilient: if the activity worker dies at
    any step, Temporal resumes from the last completed activity on restart.

    Workflow params: {document_id, vault_path, mime_type, asset_id,
                      document_type, authority_level, job_id}
    """

    @workflow.run
    async def run(self, params: dict[str, Any]) -> dict[str, Any]:
        try:
            return await self._run(params)
        except ActivityError as exc:
            if not is_cancelled_exception(exc):
                await self._mark_failed(params, _failure_reason(exc))
            raise

    async def _mark_failed(self, params: dict[str, Any], error: str) -> None:
        await workflow.execute_activity(
            mark_failed,
            args=[params["job_id"], params["document_id"], error],
            start_to_close_timeout=timedelta(minutes=1),
            retry_policy=DEFAULT_RETRY,
        )

    async def _run(self, params: dict[str, Any]) -> dict[str, Any]:
        document_id = params["document_id"]
        vault_path = params.get("vault_path")
        if not vault_path:
            workflow.logger.error(f"document_pipeline.missing_vault_path document_id={document_id}")
            return {"status": "failed", "reason": "missing vault_path"}
        mime_type = params.get("mime_type", "application/pdf")
        asset_id = params.get("asset_id")
        authority_level = params.get("authority_level", 4)
        document_type = params.get("document_type", "unknown")
        job_id = params["job_id"]

        workflow.logger.info("document_pipeline.started document_id=%s", document_id)

        # ── Step 1: Verify vault integrity ──────────────────────────────────
        vault_result = await workflow.execute_activity(
            store_in_vault,
            args=[document_id, vault_path, mime_type, job_id],
            start_to_close_timeout=timedelta(minutes=5),
            retry_policy=DEFAULT_RETRY,
        )

        # ── Step 2: OCR ─────────────────────────────────────────────────────
        ocr_result = await workflow.execute_activity(
            run_ocr,
            args=[document_id, vault_path, mime_type, job_id, document_type, params.get("ocr_reviewed_by")],
            start_to_close_timeout=timedelta(minutes=10),
            retry_policy=DEFAULT_RETRY,
        )

        # An email's attachments, each a document of its own with its own run. Not waited for: one that
        # fails says so on its own page. A run recorded before this existed has no such key, so it replays the same.
        for run in ocr_result.get("attachment_runs") or []:
            try:
                await workflow.start_child_workflow(
                    DocumentIngestionWorkflow.run,
                    args=[run],
                    id=f"ingest-{run['document_id']}",
                    parent_close_policy=workflow.ParentClosePolicy.ABANDON,
                )
            except WorkflowAlreadyStartedError:
                workflow.logger.info("document_pipeline.attachment_already_running document_id=%s", run["document_id"])

        # PID drawings: topology loaded into quarantine; skip NER/linking/indexing
        if ocr_result.get("pid_drawing"):
            await workflow.execute_activity(
                mark_complete,
                args=[job_id, document_id],
                start_to_close_timeout=timedelta(minutes=1),
                retry_policy=DEFAULT_RETRY,
            )
            workflow.logger.info(
                "document_pipeline.pid_topology_complete document_id=%s elements=%s",
                document_id,
                ocr_result.get("element_count", 0),
            )
            return {
                "document_id": document_id,
                "status": "pid_topology_queued",
                "element_count": ocr_result.get("element_count", 0),
            }

        # Early exit: low-confidence OCR routes to human review
        if ocr_result.get("requires_review"):
            workflow.logger.warning(
                "document_pipeline.routed_to_review document_id=%s confidence=%s",
                document_id,
                ocr_result["overall_confidence"],
            )
            return {
                "document_id": document_id,
                "status": "review_required",
                "ocr_confidence": ocr_result["overall_confidence"],
                "reason": "ocr_confidence_below_threshold",
            }

        # ── Step 3: NER ─────────────────────────────────────────────────────
        ner_result = await workflow.execute_activity(
            run_ner,
            args=[document_id, ocr_result["text"], job_id],
            start_to_close_timeout=timedelta(minutes=5),
            retry_policy=DEFAULT_RETRY,
        )

        # ── Step 4: Graph linking ────────────────────────────────────────────
        graph_result = await workflow.execute_activity(
            link_to_graph,
            args=[document_id, ner_result["entities"], asset_id, authority_level, job_id],
            start_to_close_timeout=timedelta(minutes=5),
            retry_policy=DEFAULT_RETRY,
        )

        # ── Steps 5 & 6: Vector + text indexing in parallel ─────────────────
        indexing_metadata = {
            "asset_id": asset_id,
            "authority_level": authority_level,
            "document_type": document_type,
        }
        vector_result, text_result = await asyncio.gather(
            workflow.execute_activity(
                index_vectors,
                args=[document_id, ocr_result["text"], indexing_metadata, job_id],
                start_to_close_timeout=timedelta(minutes=5),
                retry_policy=DEFAULT_RETRY,
            ),
            workflow.execute_activity(
                index_text,
                args=[document_id, ocr_result["text"], indexing_metadata, job_id],
                start_to_close_timeout=timedelta(minutes=2),
                retry_policy=DEFAULT_RETRY,
            ),
        )

        if graph_result.get("circuit_breaker_halted"):
            # Searchable, but no asset links were written. `complete` here hid that for good.
            await self._mark_failed(params, held_error(graph_result["halted_classes"]))
            return {"document_id": document_id, "status": "failed", "reason": "circuit_breaker_halted"}

        # ── Step 7: Mark complete in DSQL ───────────────────────────────
        await workflow.execute_activity(
            mark_complete,
            args=[job_id, document_id],
            start_to_close_timeout=timedelta(minutes=1),
            retry_policy=DEFAULT_RETRY,
        )

        workflow.logger.info("document_pipeline.complete document_id=%s", document_id)
        return {
            "document_id": document_id,
            "sha256": vault_result["sha256"],
            "ocr_confidence": ocr_result["overall_confidence"],
            "extraction_method": ocr_result.get("extraction_method"),
            "entities_found": len(ner_result["entities"]),
            "graph_edges": graph_result["edges_created"],
            "vector_chunks": vector_result["chunks_indexed"],
            "status": "complete",
        }
