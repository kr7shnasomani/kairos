"""Service-free: what the sensors read before a failure, and what of it the failure analysis may use."""

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from api.services import ot_readings
from api.services.ot_readings import as_notes, operating_conditions
from api.services.rca_agent import RcaAgent

FAILED = datetime(2026, 11, 20, tzinfo=UTC)
NORMAL, HIGH = [2.0, 2.1, 1.9, 2.0, 2.1], [6.0, 6.1, 5.9, 6.0, "Bad", 6.1]


def _plant(monkeypatch, tags=("VT-1",), mock=False, broken=(), before=HIGH):
    """A plant whose connector answers for `tags`, and fails for `broken`. Returns the windows it was asked for."""
    asked = []

    async def coverage(_self, _asset):
        return {"sensor_tags": list(tags), "source_documents": ["DOC-PID", "DOC-OTHER"], "sensor_documents": ["DOC-PID"], "unverified_topology_present": False}

    async def get(_url, params, **_k):
        if params["tag"] in broken:
            raise ConnectionError("connector down")
        asked.append((params["from"][:10], params["to"][:10]))
        backwards = params["from"] > params["to"]
        data = [{"value": v, "timestamp": f"2026-11-{19 - i if backwards else i + 1:02d}T00:00:00Z"} for i, v in enumerate(before if backwards else NORMAL)]
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"data": data, "mock": mock})

    monkeypatch.setattr("api.services.ot_coverage.OtCoverageService.asset_coverage", coverage)
    monkeypatch.setattr(ot_readings, "shared_client", lambda: SimpleNamespace(get=get))
    return asked


async def test_the_week_before_the_failure_is_compared_with_an_earlier_normal_period(monkeypatch):
    asked = _plant(monkeypatch)
    out = await operating_conditions(None, "P-1", FAILED)
    assert out["source_documents"] == ["DOC-PID"]
    # Asked for backwards: the historian then answers with the readings nearest the failure.
    assert asked == [("2026-11-20", "2026-11-13"), ("2026-10-21", "2026-11-05")]
    (tag,) = out["tags"]
    assert (out["status"], tag["shift"], tag["before"]["count"]) == ("read", "above", 5)
    assert (tag["before"]["first"], tag["before"]["last"]) == ("2026-11-14T00:00:00Z", "2026-11-19T00:00:00Z")
    (note,) = as_notes(out)
    assert "Sensor VT-1, on this asset's drawing" in note and "average 6.02" in note and "above the normal range" in note


async def test_made_up_readings_are_marked_and_never_reach_the_model(monkeypatch):
    _plant(monkeypatch, mock=True)
    out = await operating_conditions(None, "P-1", FAILED)
    assert out["status"] == "simulated" and out["tags"][0]["before"]["mean"] == 6.02
    assert out["tags"][0]["shift"] is None
    assert as_notes(out) == []


@pytest.mark.parametrize("plant, status", [
    ({"tags": ()}, "no_coverage"),
    ({"broken": ("VT-1",)}, "unavailable"),
    ({"tags": ("VT-1", "VT-2"), "broken": ("VT-2",)}, "read"),   # one dead sensor does not hide the other
])
async def test_missing_readings_are_said_and_never_raise(monkeypatch, plant, status):
    _plant(monkeypatch, **plant)
    assert (await operating_conditions(None, "P-1", FAILED))["status"] == status


async def test_the_assets_own_sensors_are_read_first(monkeypatch):
    _plant(monkeypatch, tags=["FT-9", "LT-8", "TT-7", "PT-6", "PT-101"])
    out = await operating_conditions(None, "P-101", FAILED)
    assert [t["tag"] for t in out["tags"]] == ["PT-101", "FT-9", "LT-8", "TT-7"]


async def test_a_doubtful_reading_is_left_out(monkeypatch):
    async def get(*_a, **_k):
        data = [{"value": 2.0, "quality": "Good"}, {"value": 0.0, "quality": "Bad"}, {"value": 2.2}]
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"data": data})

    monkeypatch.setattr(ot_readings, "shared_client", lambda: SimpleNamespace(get=get))
    assert (await ot_readings.read("P-1", "VT-1", FAILED, FAILED)).values == [2.0, 2.2]


async def test_a_question_with_no_answer_is_not_a_sensor_with_no_readings(monkeypatch):
    _plant(monkeypatch, tags=("VT-1", "VT-2"), broken=("VT-2",))
    out = await operating_conditions(None, "P-1", FAILED)
    assert [t["unanswered"] for t in out["tags"]] == [[], ["before", "normal"]]


async def test_a_slow_connector_is_given_up_on(monkeypatch):
    async def stuck(_self, _asset):
        await ot_readings.asyncio.sleep(5)

    monkeypatch.setattr("api.services.ot_coverage.OtCoverageService.asset_coverage", stuck)
    monkeypatch.setattr(ot_readings, "BUDGET_S", 0.01)
    assert (await operating_conditions(None, "P-1", FAILED))["status"] == "unavailable"


async def test_too_few_readings_make_no_comparison_and_only_some_sensors_are_read(monkeypatch):
    asked = _plant(monkeypatch, tags=[f"T-{i}" for i in range(6)], before=[9.0])
    out = await operating_conditions(None, "P-1", FAILED)
    assert (len(out["tags"]), out["tags_not_read"], len(asked)) == (4, 2, 8)
    assert out["tags"][0]["shift"] is None


@pytest.mark.parametrize("mock, seen", [(False, True), (True, False)])
async def test_the_analysis_reads_real_readings_as_context_that_cannot_be_cited(monkeypatch, mock, seen):
    _plant(monkeypatch, mock=mock)
    given = {}

    class LLM:
        async def _synthesize_cascade(self, *_a):
            return {"answer": None}

        async def rca_synthesize(self, _code, timeline, evidence):
            given.update(timeline=timeline, evidence=evidence)
            return {"answer": None}

    agent = RcaAgent(llm=LLM(), graph=None, vector_store=None, db=None, settings=None, user={}, asset_id="P-1",
                     asset_class="", site_pin=None, include_quarantine=False)
    await agent.run("SEAL", FAILED, [], [], operating_conditions(None, "P-1", FAILED))
    assert any("VT-1" in e["description"] for e in given["timeline"]) is seen
    assert given["evidence"] == []
