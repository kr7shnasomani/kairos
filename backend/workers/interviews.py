"""
Interview worker, Layer 6: starts the micro-interview when a work order is reported as finished.
A task rather than a call inside the ingest, so a sleeping Temporal can neither fail nor slow an event.
"""

import os

import structlog

from workers.celery_app import celery_app

log = structlog.get_logger(__name__)


@celery_app.task(
    name="workers.interviews.interview_finished_job",
    queue="elicitation",
    acks_late=True,
    time_limit=120,
    soft_time_limit=90,
    # About 25 minutes in all, as for a brief: long enough for Temporal to come back from a restart.
    autoretry_for=(Exception,),
    retry_backoff=30,
    retry_backoff_max=600,
    retry_jitter=True,
    max_retries=5,
)
def interview_finished_job(job: dict) -> str:
    """`job`: site_id, asset_id, work_order_id, failure_code. Everything else is read from the stored reports."""
    from api.services.http import run_with_client
    return run_with_client(_start(job))


async def _start(job: dict) -> str:
    from temporalio.client import Client
    from temporalio.exceptions import WorkflowAlreadyStartedError

    from api.cloud import connect
    from api.services.interviews import interview_reasons, session_waits, start_interview

    db = connect()
    # One interview for each job, answered or not: a closeout sent again must not ask twice.
    if await session_waits(db, job["work_order_id"], answered_on=job["asset_id"]):
        return "already_interviewed"
    reasons, technician = await interview_reasons(db, **job)
    if not reasons:
        return "nothing_unusual"
    temporal = await Client.connect(os.getenv("TEMPORAL_ADDRESS", "kairos-temporal:7233"))
    try:
        await start_interview(
            temporal,
            workflow_id=f"elicitation-closeout-{job['site_id']}-{job['work_order_id']}",
            work_order_id=job["work_order_id"], asset_id=job["asset_id"], failure_code=job["failure_code"],
            addressee=technician or f"site-{job['site_id']}",
        )
    except WorkflowAlreadyStartedError:
        return "already_interviewed"
    log.info("elicitation.started_at_closeout", work_order_id=job["work_order_id"], reasons=reasons)
    return "started"
