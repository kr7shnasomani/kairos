"""
Scheduled SLA escalation (Celery beat, every 15 minutes).

Escalation used to run inside GET /governance/conflicts, /quarantine and /sla-report, so a page
view wrote `escalated_at` and audit rows, including for the read-only demo role whose writes are
otherwise fenced to showcase rows. Those GETs are now pure reads and this task does the writing.
"""

import structlog

from workers.celery_app import celery_app

log = structlog.get_logger(__name__)


@celery_app.task(
    name="workers.sla_escalation.escalate_overdue",
    queue="ingestion",
    acks_late=True,
    time_limit=120,
    soft_time_limit=90,
)
def escalate_overdue() -> dict:
    from api.services.http import run_with_client
    return run_with_client(_escalate())


async def _escalate() -> dict:
    import redis.asyncio as aioredis

    from api.cloud import connect
    from api.config import Settings
    from api.services.push import alert_overdue
    from api.services.sla_service import SLAService

    db = connect()
    result = await SLAService.check_and_escalate(db)
    if assets := result.pop("asset_ids"):
        settings = Settings()
        redis = aioredis.from_url(settings.REDIS_URL)
        try:
            result["alerts_sent"] = await alert_overdue(redis, settings, db, assets)
        finally:
            await redis.aclose()
    log.info("sla_escalation.ran", **result)
    return result
