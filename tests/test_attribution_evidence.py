"""Outcome attribution evidence selection (workers/attribution.py, Layer 10).

Pure logic: `_attribute` and `_classify_attestation` take plain dicts/strings, no clients.
The regression that matters is `test_brownfield_asset_can_now_be_attributed` — before the fix,
`genuine_failure` was unreachable on every uninstrumented asset.
"""

import pytest
from workers import attribution
from workers.attribution import _attribute, _classify_attestation, previous_work_order

_SAME_FAMILY = {"matched": True}
_DIFF_FAMILY = {"matched": False}
_EXECUTED = {"compliant": True}
_NOT_EXECUTED = {"compliant": False}
_NO_ATTESTATION = {"checked": False}

_TELEMETRY_FAILED = {"evidence_role": "primary", "conclusive": True, "failed": True}
_TELEMETRY_RECOVERED = {"evidence_role": "primary", "conclusive": True, "failed": False}
_UNINSTRUMENTED = {"evidence_role": "supporting", "conclusive": False, "failed": False}
_UNAVAILABLE = {"evidence_role": "unavailable", "conclusive": False, "failed": False}

_ATTESTED_GOOD = {"conclusive": True, "repair_verified": True}
_ATTESTED_BAD = {"conclusive": True, "repair_verified": False}
_ATTESTATION_MISSING = {"conclusive": False, "repair_verified": False}


# ── Instrumented path (unchanged behaviour) ──────────────────────────────────

def test_instrumented_all_three_confirm():
    out = _attribute(_TELEMETRY_FAILED, _NO_ATTESTATION, _SAME_FAMILY, _EXECUTED)
    assert out["genuine_failure"] is True
    assert out["primary_evidence"] == "telemetry_baseline"


def test_instrumented_telemetry_recovered_is_not_a_failure():
    assert _attribute(_TELEMETRY_RECOVERED, _NO_ATTESTATION, _SAME_FAMILY, _EXECUTED)["genuine_failure"] is False


def test_different_failure_family_is_counterfactual():
    """Original was a seal failure, new is electrical — never penalise the seal recommendation."""
    assert _attribute(_TELEMETRY_FAILED, _NO_ATTESTATION, _DIFF_FAMILY, _EXECUTED)["genuine_failure"] is False


def test_execution_deviation_is_not_a_recommendation_failure():
    """Recommended a replacement, the work order records a repack — that is an execution story."""
    assert _attribute(_TELEMETRY_FAILED, _NO_ATTESTATION, _SAME_FAMILY, _NOT_EXECUTED)["genuine_failure"] is False


# ── Brownfield path — the regression ─────────────────────────────────────────

def test_brownfield_asset_can_now_be_attributed():
    """
    REGRESSION. Uninstrumented asset, repair verified good at closeout, same failure family
    recurred, action executed as recommended → the recommendation is what failed.

    Before the fix this was unreachable: the uninstrumented branch returned `failed: False`
    into an unconditional AND, so `genuine_failure` was False no matter what the human recorded.
    """
    out = _attribute(_UNINSTRUMENTED, _ATTESTED_GOOD, _SAME_FAMILY, _EXECUTED)
    assert out["genuine_failure"] is True
    assert out["primary_evidence"] == "work_order_closeout_attestation"


def test_brownfield_without_attestation_concludes_nothing():
    """Absence of evidence is not evidence — a silent technician must not trigger a downgrade."""
    out = _attribute(_UNINSTRUMENTED, _ATTESTATION_MISSING, _SAME_FAMILY, _EXECUTED)
    assert out["genuine_failure"] is False
    assert out["conclusive"] is False


def test_brownfield_negative_attestation_is_a_repair_story():
    """Recorded as still faulty at closeout → the repair never restored it; not the recommendation."""
    assert _attribute(_UNINSTRUMENTED, _ATTESTED_BAD, _SAME_FAMILY, _EXECUTED)["genuine_failure"] is False


def test_unavailable_evidence_never_concludes():
    """Coverage lookup or historian down — decide nothing rather than defaulting to 'fine'."""
    out = _attribute(_UNAVAILABLE, _NO_ATTESTATION, _SAME_FAMILY, _EXECUTED)
    assert out["genuine_failure"] is False
    assert out["primary_evidence"] == "none"


# ── Attestation phrase classification ────────────────────────────────────────

def test_positive_attestation_needs_run_and_normal_result():
    out = _classify_attestation("Ran equipment 30 minutes at design load, no abnormal noise or vibration observed.")
    assert out["repair_verified"] is True and out["conclusive"] is True


def test_action_alone_is_not_a_verification():
    """'replaced the seal' is the action check's job — it says nothing about post-repair state."""
    out = _classify_attestation("Replaced mechanical seal FSL-2240A.")
    assert out["repair_verified"] is False
    assert out["conclusive"] is False, "must not be read as a negative attestation either"


def test_negative_wording_wins_over_positive():
    """'ran ... still vibrating' must never classify as a good repair on the run phrase alone."""
    out = _classify_attestation("Ran unit at design load, still excessive vibration on the drive end.")
    assert out["repair_verified"] is False
    assert out["conclusive"] is True and out["reason"] == "attestation_negative"


def test_empty_notes_are_inconclusive():
    assert _classify_attestation("")["reason"] == "no_close_notes"
    assert _classify_attestation("   ")["conclusive"] is False


# ── Which work order is judged ───────────────────────────────────────────────

def _wo(event_id, number, code="SEAL-LEAK", notes=None):
    return {"event_id": event_id, "payload": {"work_order_id": number, "failure_code": code, "close_notes": notes}}


def test_the_previous_work_order_is_the_latest_one_and_its_closeout_report():
    assert previous_work_order([]) is None
    assert previous_work_order([_wo("E3", "WO-2"), _wo("E1", "WO-1", notes="Replaced seal")]) == "E3"
    # Reported again at closeout: the report with the notes, whichever came first.
    assert previous_work_order([_wo("E3", "WO-2"), _wo("E2", "WO-2", notes="Replaced seal"), _wo("E1", "WO-1")]) == "E2"


def test_the_closeout_of_an_older_work_order_is_not_a_new_failure():
    """WO-1 opens, WO-2 opens and closes, WO-1 closes: WO-2's repair was blamed for a failure that came first."""
    import asyncio

    from api.models.event import WorkOrderEvent
    from api.routers.events import _repair_before

    class Db:
        """Applies the filters on the work order number and the event id; the rest pass."""

        def __init__(self, rows):
            self.stored = rows

        def table(self, _name):
            self.rows = self.stored
            return self

        def filter(self, column, op, value):
            if "->>" in column:
                self.rows = [r for r in self.rows if (r["payload"]["work_order_id"] == value) == (op == "eq")]
            elif column == "event_id":
                self.rows = [r for r in self.rows if (r["event_id"] == value) == (op == "eq")]
            return self

        def eq(self, column, value):
            return self.filter(column, "eq", value)

        def neq(self, column, value):
            return self.filter(column, "neq", value)

        def __getattr__(self, _name):
            return lambda *_a, **_k: self

        def execute(self):
            return type("R", (), {"data": self.rows})()

    def judged(rows, number):
        report = WorkOrderEvent(event_id="E4", source_system="SAP_PM", site_id="S", work_order_id=number,
                                asset_id="P-1", failure_code="SEAL-LEAK", description="d")
        return asyncio.run(_repair_before(Db(rows), report))

    stored = [_wo("E3", "WO-2", notes="Replaced seal"), _wo("E2", "WO-2"), _wo("E1", "WO-1")]
    assert judged(stored, "WO-1") is None
    assert judged(stored, "WO-3") == "E3"
    assert judged([_wo("E4", "WO-3"), *stored], "WO-3") == "E3"  # its own row, stored just before, is no earlier report


def _evaluate(monkeypatch, *rows):
    class Q:
        def __init__(self, found):
            self.found, self.one = found, False

        def eq(self, _c, value):
            return Q([r for r in self.found if r["event_id"] == value])

        def in_(self, _c, values):
            return Q([r for r in self.found if r["event_id"] in values])

        def single(self):
            self.one = True
            return self

        def __getattr__(self, _name):
            return lambda *_a, **_k: self

        def execute(self):
            return type("R", (), {"data": self.found[0] if self.one else self.found})()

    asked = []
    monkeypatch.setattr(attribution, "_db", lambda: type("DB", (), {"table": lambda self, _n: Q(list(rows))})())
    monkeypatch.setattr(attribution, "_check_telemetry_baseline", lambda _a, repair, again: asked.append((repair, again)) or _UNINSTRUMENTED)
    out = attribution.evaluate_outcome("NEW", "P-1", "OLD")
    assert asked == [("OLD", "NEW")]
    return out


def test_the_earlier_repair_is_judged_not_the_new_work_order(monkeypatch):
    """The new work order has only just been opened. Its closeout was read, so nothing was ever found."""
    verified = "Replaced seal. Ran at design load, no abnormal vibration."
    assert _evaluate(monkeypatch, _wo("NEW", "WO-2"), _wo("OLD", "WO-1", notes=verified))["action"] == "flagged_for_review"
    assert _evaluate(monkeypatch, _wo("NEW", "WO-2", "MOTOR-TRIP"), _wo("OLD", "WO-1", notes=verified))["action"] == "no_action"


def test_a_repair_with_no_closeout_notes_is_not_judged(monkeypatch):
    assert _evaluate(monkeypatch, _wo("NEW", "WO-2"), _wo("OLD", "WO-1"))["action"] == "not_enough_evidence"


NORMAL, HIGH = [2.0, 2.1, 1.9, 2.0, 2.1, 1.9], [6.0, 6.1, 5.9, 6.0, 6.1, 5.9]


@pytest.mark.parametrize("before, after, failed", [
    (NORMAL, HIGH, True),    # never recovered: its own readings after the repair looked steady, so it passed as fine
    (NORMAL, NORMAL, False),
    (NORMAL, [None, "Bad", *HIGH], True),  # a sensor fault comes back as a word
    (NORMAL, HIGH[:2], None),              # too few readings to say
])
def test_the_readings_after_a_repair_are_compared_with_those_from_before_the_failure(monkeypatch, before, after, failed):
    from datetime import UTC, datetime
    from types import SimpleNamespace

    opened, repaired, again = (datetime(2026, 11, day, tzinfo=UTC) for day in (5, 8, 20))
    windows = []

    async def coverage(_self, _asset):
        return {"has_direct_sensors": True, "sensor_tags": ["VT-1"]}

    async def query(_url, params, **_k):
        windows.append((params["from"][:10], params["to"][:10]))
        values = before if len(windows) == 1 else after
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"data": [{"value": v} for v in values], "mock": False})

    monkeypatch.setattr("api.services.ot_coverage.OtCoverageService.asset_coverage", coverage)
    monkeypatch.setattr(attribution, "_db", lambda: None)
    monkeypatch.setattr(attribution, "_repair_times", lambda *_a: (opened, repaired, again))
    monkeypatch.setattr("api.services.ot_readings.shared_client", lambda: SimpleNamespace(get=query))
    out = attribution._check_telemetry_baseline("P-1", "OLD", "NEW")
    assert windows == [("2026-10-06", "2026-10-21"), ("2026-11-08", "2026-11-20")]
    assert (out["conclusive"], out["failed"]) == (failed is not None, bool(failed))
