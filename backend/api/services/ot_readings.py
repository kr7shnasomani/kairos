"""
Sensor readings from the plant's historian, through the Go connector (Layer 5).

One reader for the repair check (`workers/attribution.py`) and the failure analysis (`routers/search.py`).
Nothing read here is stored. Without a historian the connector answers with made-up readings marked `mock`:
they are shown as simulated and never reach the model.
"""

import asyncio
import os
import re
import statistics
from datetime import datetime, timedelta
from typing import Any, NamedTuple

import structlog

from api.services.http import shared_client
from api.services.ot_coverage import OtCoverageService

log = structlog.get_logger(__name__)

_GO_URL = os.getenv("GO_CONNECTOR_URL") or "http://kairos-backend-go:8090"

MAX_TAGS = 4
MIN_READINGS = 5         # fewer cannot say what is normal
READ_TIMEOUT_S = 5.0
BUDGET_S = 10.0          # drawings and readings together; the investigation takes longer and does not wait for more


class Readings(NamedTuple):
    values: list[float]
    times: list[str]
    mock: bool


async def read(asset_id: str, tag: str, start: datetime, end: datetime, timeout: float = 15) -> Readings:
    """A sensor's readings between two times, at most 50: the earliest, or the latest when `start` is after `end`."""
    resp = await shared_client().get(
        f"{_GO_URL}/ot/query",
        params={"asset_id": asset_id, "tag": tag, "from": start.isoformat(), "to": end.isoformat()},
        headers={"X-Connector-Secret": os.getenv("CONNECTOR_SHARED_SECRET", "")},
        timeout=timeout,
    )
    resp.raise_for_status()
    body = resp.json()
    # A historian answers a sensor fault with a word or an object in place of the number, or marks the number itself as doubtful.
    points = [p for p in body.get("data") or [] if isinstance(p.get("value"), int | float) and p.get("quality", "Good") == "Good"]
    return Readings([float(p["value"]) for p in points], [str(p.get("timestamp") or "") for p in points], bool(body.get("mock")))


def _summary(r: Readings) -> dict[str, Any] | None:
    if not r.values:
        return None
    times = [] if r.mock else sorted(t for t in r.times if t)  # a made-up reading's time means nothing
    return {
        "count": len(r.values), "mean": round(statistics.mean(r.values), 3),
        "min": round(min(r.values), 3), "max": round(max(r.values), 3),
        "first": times[0] if times else None, "last": times[-1] if times else None,
    }


def _shift(before: dict | None, normal: dict | None) -> str | None:
    """Where the average before the failure sits against the range of the normal period."""
    if not before or not normal or min(before["count"], normal["count"]) < MIN_READINGS:
        return None
    return "above" if before["mean"] > normal["max"] else "below" if before["mean"] < normal["min"] else "within"


async def operating_conditions(db, asset_id: str, incident: datetime) -> dict[str, Any]:
    """What the asset's verified sensors read before a failure, against an earlier normal period. Never raises.

    `status`: `read`, `simulated` (made-up readings), `no_coverage` (no verified drawing names a sensor),
    `unavailable` (no answer in time).
    The window ends at the incident time given. The page sends a date, which is its midnight, so the readings
    are all from before the failure and never from after it.
    shortcut: an asset already failing in the normal period has no normal level; see `_check_telemetry_baseline`.
    """
    before = (incident - timedelta(days=7), incident)
    normal = (incident - timedelta(days=30), incident - timedelta(days=15))
    out: dict[str, Any] = {
        "status": "unavailable", "tags": [], "tags_not_read": 0, "source_documents": [], "unverified_topology_present": False,
        "before": {"from": before[0].isoformat(), "to": before[1].isoformat()},
        "normal": {"from": normal[0].isoformat(), "to": normal[1].isoformat()},
    }
    try:
        async with asyncio.timeout(BUDGET_S):
            coverage = await OtCoverageService(db).asset_coverage(asset_id)
            out["unverified_topology_present"] = coverage["unverified_topology_present"]
            if not coverage["sensor_tags"]:
                return out | {"status": "no_coverage"}
            # A drawing names every sensor on it, and not which equipment each one is on. Those that share the
            # asset's number (PT-101 on P-101) are most likely its own, so they are read first.
            numbers = set(re.findall(r"\d+", asset_id))
            tags = sorted(coverage["sensor_tags"], key=lambda t: numbers.isdisjoint(re.findall(r"\d+", t)))[:MAX_TAGS]
            out |= {"source_documents": coverage["sensor_documents"], "tags_not_read": len(coverage["sensor_tags"]) - len(tags)}
            # The latest readings before the failure say most, so that window is asked for backwards.
            answers = await asyncio.gather(
                *(read(asset_id, tag, *window, timeout=READ_TIMEOUT_S) for tag in tags for window in (before[::-1], normal)),
                return_exceptions=True,
            )
    except Exception as exc:  # noqa: BLE001 (a dead connector or a slow table must not fail the analysis)
        log.warning("ot_readings.unavailable", asset_id=asset_id, error=repr(exc)[:200])
        return out

    good = [a for a in answers if isinstance(a, Readings)]
    if len(good) < len(answers):
        log.warning("ot_readings.partly_unavailable", asset_id=asset_id, failed=len(answers) - len(good))
    if not good:
        return out
    simulated = any(a.mock for a in good)
    for i, tag in enumerate(tags):
        pair = answers[2 * i:2 * i + 2]
        b, n = (_summary(a) if isinstance(a, Readings) else None for a in pair)
        out["tags"].append({
            "tag": tag, "before": b, "normal": n, "shift": None if simulated else _shift(b, n),
            # A question that got no answer is not a sensor with no readings.
            "unanswered": [period for period, a in zip(("before", "normal"), pair, strict=True) if not isinstance(a, Readings)],
        })
    return out | {"status": "simulated" if simulated else "read"}


def as_notes(conditions: dict[str, Any]) -> list[str]:
    """One plain line per sensor for the model. Only real readings: a made-up one would shape a hypothesis."""
    if conditions["status"] != "read":
        return []

    def said(s: dict) -> str:
        return f"average {s['mean']} (lowest {s['min']}, highest {s['max']}, {s['count']} readings, {str(s['first'])[:16]} to {str(s['last'])[:16]})"

    return [
        f"Sensor {t['tag']}, on this asset's drawing and possibly on other equipment there, before the failure: {said(t['before'])}."
        + (f" In an earlier normal period: {said(t['normal'])}." if t["normal"]
           else " Its earlier normal period could not be read." if "normal" in t["unanswered"]
           else " No earlier normal period to compare with.")
        + (f" The average before the failure is {t['shift']} the normal range." if t["shift"] else "")
        for t in conditions["tags"] if t["before"]
    ]
