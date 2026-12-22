"""
Attribution worker — Layer 10: Telemetry-Grounded Outcome Attribution.
Evaluates maintenance outcomes against three parallel checks before any
confidence adjustment is made in the knowledge graph.
All three checks must confirm a genuine failure before any action is taken.
"""

import os
import statistics
from datetime import datetime, timedelta
from typing import Any

import httpx
import structlog

from api.cloud import connect
from api.services import tenant
from api.utils.failure_families import FAILURE_FAMILIES as _FAILURE_FAMILIES
from workers.celery_app import celery_app

log = structlog.get_logger(__name__)

_GO_URL = os.getenv("GO_CONNECTOR_URL", "http://kairos-backend-go:8090")


def _db():
    return connect()


def previous_work_order(rows: list[dict[str, Any]]) -> str | None:
    """The event of the work order before this one, from an asset's earlier work order events, newest first.
    A work order can be reported again at closeout, so its report that carries close notes is preferred."""
    if not rows:
        return None

    def body(row: dict[str, Any]) -> dict[str, Any]:
        return row.get("payload") or {}

    number = body(rows[0]).get("work_order_id")
    reports = [r for r in rows if body(r).get("work_order_id") == number]
    return str(next((r for r in reports if (body(r).get("close_notes") or "").strip()), reports[0])["event_id"])


@celery_app.task(queue="attribution", name="workers.attribution.evaluate_outcome")
def evaluate_outcome(event_id: str, asset_id: str, prior_event_id: str) -> dict[str, Any]:
    """
    Triggered when a second work order for the same asset arrives within 30 days.
    All three checks must confirm genuine failure before flagging for review.

    `event_id` is the new failure; `prior_event_id` is the maintenance being judged. What was done, how
    the closeout read and how the sensors behaved after it are all questions about the earlier job.
    """
    log.info("attribution.started", event_id=event_id, asset_id=asset_id, prior_event_id=prior_event_id)

    telemetry_check = _check_telemetry_baseline(asset_id, prior_event_id, event_id)
    failure_check = _check_failure_code_match(event_id, prior_event_id)
    execution_check = _check_execution_compliance(prior_event_id)

    # Fetched only when telemetry is demoted — no wasted query on an instrumented asset.
    attestation_check: dict[str, Any] = {"checked": False}
    if telemetry_check.get("evidence_role") == "supporting":
        attestation_check = _check_closeout_attestation(prior_event_id)

    decision = _attribute(telemetry_check, attestation_check, failure_check, execution_check)
    genuine_failure = decision["genuine_failure"]

    result = {
        "event_id": event_id,
        "prior_event_id": prior_event_id,
        "asset_id": asset_id,
        "telemetry_check": telemetry_check,
        "attestation_check": attestation_check,
        "failure_check": failure_check,
        "execution_check": execution_check,
        **decision,
        "action": (
            "flagged_for_review" if genuine_failure
            else "no_action" if decision["conclusive"]
            else "not_enough_evidence"
        ),
    }

    if genuine_failure:
        log.warning("attribution.genuine_recommendation_failure",
                    event_id=event_id, asset_id=asset_id)
        # Downgrades are human-gated: write to audit_log for engineering review
        try:
            _db().table("audit_log").insert({
                "action": "attribution_flag",
                "entity_type": "work_order",
                "entity_id": event_id,
                "performed_by": "attribution_worker",
                "details": {**result, **tenant.audit_marker(asset_id)},
            }).execute()
        except Exception as exc:
            log.error("attribution.audit_log_failed", error=str(exc))

    log.info("attribution.complete", event_id=event_id, asset_id=asset_id,
             genuine_failure=genuine_failure, action=result["action"])
    return result


def _report_time(row: dict[str, Any]) -> datetime:
    return datetime.fromisoformat(row["occurred_at"].replace("Z", "+00:00"))


def _repair_times(asset_id: str, prior_event_id: str, event_id: str) -> tuple[datetime, datetime, datetime]:
    """When the judged work order was opened, when its repair was reported, and when the asset failed again."""
    db = _db()
    rows = (
        db.table("operational_events").select("event_id, occurred_at, payload")
        .in_("event_id", [prior_event_id, event_id]).execute()
    ).data
    by_event = {str(r["event_id"]): r for r in rows}
    repair = by_event[prior_event_id]
    first = (
        db.table("operational_events").select("occurred_at")
        .eq("asset_id", asset_id).eq("event_type", "work_order_created")
        .eq("payload->>work_order_id", repair["payload"]["work_order_id"]).order("occurred_at").limit(1).execute()
    ).data[0]
    return _report_time(first), _report_time(repair), _report_time(by_event[event_id])


def _readings(asset_id: str, tag: str, start: datetime, end: datetime) -> tuple[list[float], bool]:
    """The sensor's values between two times (the connector returns the earliest 50), and whether they are made up."""
    resp = httpx.get(f"{_GO_URL}/ot/query",
                     params={"asset_id": asset_id, "tag": tag, "from": start.isoformat(), "to": end.isoformat()},
                     headers={"X-Connector-Secret": os.getenv("CONNECTOR_SHARED_SECRET", "")},
                     timeout=15)
    resp.raise_for_status()
    body = resp.json()
    # A historian answers a sensor fault with a word or an object in place of the number.
    values = [float(p["value"]) for p in body.get("data") or [] if isinstance(p.get("value"), int | float)]
    return values, bool(body.get("mock"))


def _check_telemetry_baseline(asset_id: str, prior_event_id: str, event_id: str) -> dict[str, Any]:
    """
    Post-maintenance telemetry check, gated on real instrumentation coverage.

    Coverage comes from engineer-verified P&ID topology (`OtCoverageService`), not from the
    historian's own assertion. When the affected component is not directly instrumented, telemetry
    is demoted to *supporting* evidence and the work-order closeout attestation becomes primary —
    the brownfield constraint in architecture Layer 10.

    When it is instrumented: checks whether the mean after the repair is more than 2σ from the mean 15 to 30
    days before the work order was opened, when the asset still ran normally.
    shortcut: an asset that was already failing back then has no normal level to compare with; read further
    back once a plant connects a historian and shows how long that lasts.
    """
    try:
        from api.services.http import run_with_client
        from api.services.ot_coverage import OtCoverageService

        cov = run_with_client(OtCoverageService(_db()).asset_coverage(asset_id))
    except Exception as exc:
        log.warning("attribution.coverage_unavailable", error=str(exc))
        return {"evidence_role": "unavailable", "conclusive": False, "failed": False, "reason": "coverage_unavailable"}

    # Brownfield downgrade (architecture Layer 10). Without a directly instrumented component,
    # telemetry can only confirm the equipment is running — never that the specific failure mode
    # was resolved. It is therefore demoted from primary evidence to supporting, and the
    # human-verified work-order closeout becomes the primary check.
    #
    # This used to be unreachable: the coverage endpoint returned a hardcoded 75% for every
    # asset, so `coverage_percent == 0` never fired and telemetry was always treated as primary.
    if not cov.get("has_direct_sensors"):
        return {
            "evidence_role": "supporting",
            "conclusive": False,
            "failed": False,
            "reason": "not_directly_instrumented",
            "coverage_type": cov.get("coverage_type", "none"),
            "primary_evidence": "work_order_closeout_attestation",
        }

    tag = cov["sensor_tags"][0]

    try:
        opened, repaired, failed_again = _repair_times(asset_id, prior_event_id, event_id)
    except Exception as exc:
        log.warning("attribution.event_times_unavailable", error=str(exc))
        return {"evidence_role": "unavailable", "conclusive": False, "failed": False, "reason": "db_query_failed"}

    try:
        baseline, mock = _readings(asset_id, tag, opened - timedelta(days=30), opened - timedelta(days=15))
        post, _ = _readings(asset_id, tag, repaired, failed_again)
    except Exception as exc:
        log.warning("attribution.historian_unreachable", error=str(exc))
        return {"evidence_role": "unavailable", "conclusive": False, "failed": False, "reason": "historian_unreachable"}

    if mock:
        return {"evidence_role": "unavailable", "conclusive": False, "failed": False, "reason": "historian_mock"}

    if min(len(baseline), len(post)) < 5:
        return {"evidence_role": "primary", "conclusive": False, "failed": False, "reason": "insufficient_data",
                "point_count": len(baseline) + len(post)}

    baseline_mean = statistics.mean(baseline)
    baseline_std = statistics.stdev(baseline)
    post_mean = statistics.mean(post)

    threshold = 2 * baseline_std if baseline_std > 0 else 0.5
    failed = abs(post_mean - baseline_mean) > threshold

    return {
        "evidence_role": "primary",
        "conclusive": True,
        "failed": failed,
        "baseline_mean": round(baseline_mean, 4),
        "post_mean": round(post_mean, 4),
        "threshold_2sigma": round(threshold, 4),
        "tag": tag,
    }


_RUN_PHRASES = ("ran ", "run ", "running", "operated", "tested", "test run", "trial run",
                "commissioned", "load test", "design load", "full load", "monitored")
_NORMAL_PHRASES = ("no abnormal", "no unusual", "normal", "within spec", "within limits",
                   "within range", "satisfactory", "stable", "no leak", "no vibration",
                   "no noise", "acceptable")
_NEGATIVE_PHRASES = ("still ", "persists", "recurred", "excessive", "failed again",
                     "not resolved", "unresolved", "continues")


def _classify_attestation(notes: str) -> dict[str, Any]:
    """
    Pure phrase logic over closeout notes. No DB — testable service-free.

    ponytail: keyword heuristic with a known ceiling — it cannot read an attestation phrased
    outside these lists. Upgrade path is a structured `operational_verification` field at
    closeout, which the architecture already implies ("technicians are prompted to record");
    parse that instead once it exists.
    """
    text = (notes or "").lower()
    if not text.strip():
        return {"conclusive": False, "repair_verified": False, "reason": "no_close_notes"}

    negative = [p for p in _NEGATIVE_PHRASES if p in text]
    if negative:
        # Recorded as NOT right at closeout: the repair did not restore the asset, so a later
        # recurrence is a repair/execution story rather than a recommendation one.
        return {"conclusive": True, "repair_verified": False,
                "reason": "attestation_negative", "matched": negative}

    ran = [p for p in _RUN_PHRASES if p in text]
    normal = [p for p in _NORMAL_PHRASES if p in text]
    if ran and normal:
        return {"conclusive": True, "repair_verified": True,
                "reason": "attestation_positive", "matched": {"run": ran, "normal": normal}}

    return {"conclusive": False, "repair_verified": False,
            "reason": "no_operational_verification_recorded"}


def _check_closeout_attestation(event_id: str) -> dict[str, Any]:
    """
    Human operational verification recorded at work-order closeout — the PRIMARY evidence on
    assets with no direct instrumentation (architecture Layer 10).
    """
    try:
        sb = _db()
        row = sb.table("operational_events").select("payload").eq("event_id", event_id).single().execute()
        payload = row.data.get("payload") or {}
    except Exception as exc:
        log.warning("attribution.attestation_query_failed", error=str(exc))
        return {"conclusive": False, "repair_verified": False, "reason": "db_query_failed"}
    return _classify_attestation(payload.get("close_notes") or "")


def _attribute(telemetry: dict[str, Any], attestation: dict[str, Any],
               failure: dict[str, Any], execution: dict[str, Any]) -> dict[str, Any]:
    """
    Decide whether a recurrence implicates the RECOMMENDATION. Pure — no DB, no network.

    THE BUG THIS FIXES: the old aggregation ANDed `telemetry["failed"]` unconditionally. Every
    uninstrumented asset returned `failed: False`, so `genuine_failure` was unreachable there and
    the declared `work_order_closeout_attestation` primary evidence was never a decision input.
    """
    role = telemetry.get("evidence_role", "unavailable")

    if role == "primary":
        # "telemetry didn't recover" — the architecture's own wording for this condition.
        implicated = telemetry.get("failed", False)
        conclusive = telemetry.get("conclusive", False)
        source = "telemetry_baseline"
    elif role == "supporting":
        # Verified working at closeout, same failure back anyway → the repair was sound, so the
        # recommendation is what failed. A negative or missing attestation cannot implicate it.
        implicated = attestation.get("repair_verified", False)
        conclusive = attestation.get("conclusive", False) and implicated
        source = "work_order_closeout_attestation"
    else:
        implicated, conclusive, source = False, False, "none"

    # A `reason` means that check could not be made (no close notes, a failed read): not a "no".
    if implicated and (execution.get("reason") or failure.get("reason")):
        conclusive = False

    return {
        "primary_evidence": source,
        "conclusive": conclusive,
        "genuine_failure": bool(
            conclusive and implicated
            and failure.get("matched", False)
            and execution.get("compliant", False)
        ),
    }


def _check_failure_code_match(event_id: str, prior_event_id: str) -> dict[str, Any]:
    """
    Compares failure code families of the current WO and the prior WO for this asset.
    Same family = genuine recurrence pattern.
    """
    try:
        rows = (
            _db().table("operational_events").select("event_id, payload")
            .in_("event_id", [event_id, prior_event_id]).execute()
        ).data or []
    except Exception as exc:
        log.warning("attribution.failure_code_query_failed", error=str(exc))
        return {"matched": False, "reason": "db_query_failed"}

    by_event = {str(r["event_id"]): ((r.get("payload") or {}).get("failure_code") or "").upper() for r in rows}
    codes = [c for c in (by_event.get(event_id), by_event.get(prior_event_id)) if c]

    if len(codes) < 2:
        return {"matched": False, "reason": "insufficient_work_orders", "codes_found": len(codes)}

    # Map to family; unknown codes get their own family (no match)
    families = [_FAILURE_FAMILIES.get(c, c) for c in codes]
    matched = families[0] == families[1]

    return {
        "matched": matched,
        "current_code": codes[0],
        "prior_code": codes[1],
        "current_family": families[0],
        "prior_family": families[1],
    }


def _check_execution_compliance(event_id: str) -> dict[str, Any]:
    """
    Checks if the recommended action was documented in the work order close notes.
    compliant=True means the action WAS performed (not a deviation).
    """
    _ACTION_KEYWORDS = {
        "replaced", "repaired", "inspected", "calibrated", "lubricated",
        "aligned", "balanced", "cleaned", "adjusted", "tightened", "sealed",
    }

    try:
        sb = _db()
        row = sb.table("operational_events").select("payload").eq("event_id", event_id).single().execute()
        payload = row.data.get("payload") or {}
    except Exception as exc:
        log.warning("attribution.execution_query_failed", error=str(exc))
        return {"compliant": False, "reason": "db_query_failed"}

    close_notes = (payload.get("close_notes") or "").lower()
    if not close_notes:
        return {"compliant": False, "reason": "no_close_notes"}

    found = [kw for kw in _ACTION_KEYWORDS if kw in close_notes]
    return {
        "compliant": bool(found),
        "keywords_found": found,
        "close_notes_length": len(close_notes),
    }
