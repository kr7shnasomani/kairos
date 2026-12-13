"""
Scheduled showcase date shift (Celery beat, every 6 hours, only with `SHOWCASE_AUTO_REDATE=true`).

It ran as a loop inside the API, which a host that freezes the process between requests (AWS Lambda)
never finishes. The same code as `scripts/redate_showcase.py`, so what runs here is what its dry run
showed; a run on a day already shifted moves nothing.
"""

import structlog

from workers.celery_app import celery_app

log = structlog.get_logger(__name__)


@celery_app.task(name="workers.showcase_redate.shift_dates", time_limit=900, soft_time_limit=840)
def shift_dates() -> dict:
    from api.config import Settings

    settings = Settings()
    if not settings.SHOWCASE_AUTO_REDATE:
        return {"status": "off"}

    from scripts.redate_showcase import run

    summary = run(settings, apply=True)
    log.info("showcase.redate", days=summary["days"], applied=summary["applied"], rows=sum(summary["rows"].values()))
    return summary
