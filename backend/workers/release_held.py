"""
Links the documents the circuit breaker held, once their asset classes are clear again (Layers 0 and 7).
The halt lifts by itself, after a passing model gate run or when the correction rate falls back, so the
documents it stopped must not wait for somebody to upload them again.
"""

import os

import structlog

from workers.celery_app import celery_app

log = structlog.get_logger(__name__)

# Each release runs the whole extraction again, so a long hold is worked off a few documents at a time.
_PER_RUN = 20


@celery_app.task(name="workers.release_held.release_held_documents", queue="ingestion", time_limit=300, soft_time_limit=270)
def release_held_documents() -> int:
    from api.services.http import run_with_client
    return run_with_client(_release())


async def _release() -> int:
    from temporalio.client import Client

    from api.cloud import connect
    from api.routers.documents import _retry_failed_extraction
    from api.services.circuit_breaker import EVERY_CLASS, CircuitBreakerService
    from workflows.document_pipeline import HELD_PREFIX

    db = connect()
    held = (
        db.table("extraction_jobs").select("document_id, error").eq("pipeline_stage", "failed")
        .like("error", f"{HELD_PREFIX}*").order("created_at").limit(1000).execute()
    ).data or []
    if not held:
        return 0
    halted = {state["asset_class"] for state in await CircuitBreakerService(db).get_all_states() if state["halted"]}
    if EVERY_CLASS in halted:
        return 0
    clear = [job["document_id"] for job in held if not any(name in job["error"] for name in halted)]
    if not clear:
        return 0

    documents = (
        db.table("documents").select("*").in_("document_id", clear).eq("status", "active").limit(_PER_RUN).execute()
    ).data or []
    if not documents:
        return 0
    temporal = await Client.connect(os.getenv("TEMPORAL_ADDRESS", "kairos-temporal:7233"))
    released = 0
    for doc in documents:
        # Claims the job, so an upload of the same file at this moment does not start a second run.
        if await _retry_failed_extraction(db, temporal, doc):
            released += 1
    log.info("circuit_breaker.held_documents_released", released=released, still_held=len(held) - len(clear))
    return released
