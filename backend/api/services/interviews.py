"""When a finished job earns a short interview, and starting one. Shared by `POST /elicitation/trigger` and
the automatic path at closeout (`workers/interviews.py`), so both ask under the same conditions.
"""

import asyncio
import math
import re
from collections import defaultdict
from datetime import UTC, datetime, timedelta

import structlog
from temporalio.common import WorkflowIDReusePolicy

from api.services import tenant

log = structlog.get_logger(__name__)

ELICITATION_QUEUE = "kairos-elicitation"
# A session still `pending` after this belongs to a workflow that died, so it no longer blocks a new one.
_STALE_AFTER = timedelta(minutes=20)
_RARE_BELOW = 3

# What a technician writes when the usual way did not work. Read only as a reason to ask, never as a fact.
_NOVEL = re.compile(
    r"\b(first time|never (?:seen|happened)|work-?around|improvis\w+|trial and error"
    r"|not (?:in|covered (?:in|by)) (?:the |any )?(?:manual|procedure|sop)|no (?:procedure|sop) (?:for|covers))\b",
    re.IGNORECASE,
)


def reads_as_novel(close_notes: str | None) -> bool:
    return bool(_NOVEL.search(close_notes or ""))


def _hours(reports: list[dict]) -> float | None:
    """From a work order's first report to the first one that closes it. None while it is open, or when the
    closeout is the only report there is."""
    times = sorted(
        (datetime.fromisoformat(r["occurred_at"].replace("Z", "+00:00")), bool(((r.get("payload") or {}).get("close_notes") or "").strip()))
        for r in reports
    )
    closed = next((at for at, closes in times if closes), None)
    if closed is None or closed == times[0][0]:
        return None
    return (closed - times[0][0]).total_seconds() / 3600


async def session_waits(db, work_order_id: str, *, answered_on: str | None = None) -> bool:
    """Whether the work order has an interview open; with `answered_on`, also whether it had one about that asset
    that was answered. Two plants can use the same number, and one's answers say nothing about the other's job.
    An open one blocks whatever its asset, because questions are found by work order number alone."""
    found = await asyncio.to_thread(
        lambda: db.table("elicitation_sessions").select("session_id, asset_id, status, created_at").eq("work_order_id", work_order_id).execute()
    )

    def blocks(s: dict) -> bool:
        if s.get("status") == "completed":
            return answered_on is not None and s.get("asset_id") == answered_on
        if s.get("status") != "pending" or not s.get("created_at"):
            return True
        return datetime.now(UTC) - datetime.fromisoformat(s["created_at"].replace("Z", "+00:00")) < _STALE_AFTER

    return any(blocks(s) for s in found.data or [])


async def interview_reasons(
    db, *, site_id: str | None, asset_id: str, work_order_id: str, failure_code: str, hours: float = 0.0, novel: bool = False,
) -> tuple[list[str], str | None]:
    """Why this job is worth asking about (empty: it is not), and the technician its reports name.

    A work order is reported when it opens and again when it closes, so jobs are counted, not reports.
    The showcase plant and real plants are compared only with themselves.
    """
    showcase = tenant.is_demo_id(asset_id)

    def reports(column: str, value: str) -> list[dict]:
        query = (
            db.table("operational_events").select("site_id, occurred_at, payload")
            .eq("event_type", "work_order_created").eq(f"payload->>{column}", value)
        )
        query = query.in_("site_id", list(tenant.DEMO_SITES)) if showcase else query.not_.in_("site_id", list(tenant.GUEST_SITES))
        # shortcut: the latest 1000 reports of one failure code, group in SQL if a plant ever passes that.
        return query.order("occurred_at", desc=True).limit(1000).execute().data or []

    own = [
        r for r in await asyncio.to_thread(reports, "work_order_id", work_order_id)
        if site_id is None or r["site_id"] == site_id
    ]
    technician = next((t for r in own if (t := (r.get("payload") or {}).get("assigned_technician_id"))), None)
    reasons: list[str] = []

    if failure_code.strip():  # a blank code names no kind of failure, so it is neither rare nor comparable
        others: dict[tuple, list[dict]] = defaultdict(list)
        for r in await asyncio.to_thread(reports, "failure_code", failure_code):
            number = (r.get("payload") or {}).get("work_order_id")
            if number != work_order_id or (site_id is not None and r["site_id"] != site_id):
                others[(r["site_id"], number)].append(r)
        if len(others) + 1 < _RARE_BELOW:
            reasons.append(f"rare_failure_code (count={len(others) + 1})")
        past = sorted(h for reported in others.values() if (h := _hours(reported)) is not None)
        hours = hours or _hours(own) or 0.0
        if past and hours > (p90 := past[math.ceil(0.9 * len(past)) - 1]):
            reasons.append(f"slow_resolution (hours={hours:.1f}, p90={p90:.1f})")

    if novel or any(reads_as_novel((r.get("payload") or {}).get("close_notes")) for r in own):
        reasons.append("novel_troubleshooting")
    return reasons, technician


async def start_interview(
    temporal, *, workflow_id: str, work_order_id: str, asset_id: str, failure_code: str, addressee: str,
) -> None:
    """Start the workflow that writes the questions. The same id never runs twice, unless its run failed.

    `triggered_by` on the session is whom the questions are for: a user id, or `site-<id>` like a brief.
    """
    await temporal.start_workflow(
        "MicroInterviewWorkflow",
        {"work_order_id": work_order_id, "asset_id": asset_id, "failure_code": failure_code, "triggered_by": addressee},
        id=workflow_id,
        task_queue=ELICITATION_QUEUE,
        id_reuse_policy=WorkflowIDReusePolicy.ALLOW_DUPLICATE_FAILED_ONLY,
    )
