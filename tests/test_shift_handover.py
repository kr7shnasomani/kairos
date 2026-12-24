"""The handover brief lists what is open, not the last ten things reported.

Service-free: fakes only. No stack, no secrets, no network.
"""

from datetime import UTC, datetime, timedelta

import pytest

from api.models.event import ShiftHandoverEvent
from api.services import brief_engine

NOW = datetime.now(UTC)


def row(kind, hours_ago, asset="P-101", **payload):
    return {"event_id": f"{kind}-{hours_ago}", "event_type": kind, "asset_id": asset, "payload": payload,
            "occurred_at": (NOW - timedelta(hours=hours_ago)).isoformat()}


def order(number, hours_ago, asset="P-101", **payload):
    return row("work_order_created", hours_ago, asset, work_order_id=number, description=f"Job {number}", **payload)


@pytest.fixture
def engine(monkeypatch):
    def build(*events):
        eng = object.__new__(brief_engine.BriefEngine)
        eng.db = None

        async def site_events(_site, kind, since=None):
            found = [e for e in events if e["event_type"] == kind and (since is None or datetime.fromisoformat(e["occurred_at"]) >= NOW - since)]
            return sorted(found, key=lambda e: e["occurred_at"], reverse=True)

        async def nothing(*_a, **_k):
            return []

        async def names(_db, ids):
            return {}

        monkeypatch.setattr(eng, "_site_events", site_events)
        monkeypatch.setattr(eng, "_get_open_conflicts", nothing)
        monkeypatch.setattr(brief_engine, "display_names", names)
        return eng
    return build


async def test_a_work_order_closed_by_a_later_report_is_not_open(engine):
    eng = engine(order("WO-1", 50), order("WO-1", 2, close_notes="Seal replaced"), order("WO-2", 40), order("WO-2", 30, close_notes=" "))
    assert [o["payload"]["work_order_id"] for o in await eng._get_open_work_orders("S")] == ["WO-2"]


async def test_urgent_work_comes_first_so_a_cut_list_never_hides_it(engine):
    eng = engine(*[order(f"WO-{i}", i) for i in range(1, 7)], order("WO-OLD", 900, priority="critical"))
    opened = await eng._get_open_work_orders("S")
    assert opened[0]["payload"]["work_order_id"] == "WO-OLD" and len(opened) == 7


async def test_an_alarm_is_active_until_a_job_on_its_asset_is_closed(engine):
    def alarm(tag, hours_ago, asset="P-101"):
        return row("alarm_acknowledged", hours_ago, asset, alarm_tag=tag, alarm_id=f"{tag}-{hours_ago}")

    eng = engine(
        alarm("PAH-1", 30), order("WO-1", 20, close_notes="Fixed"),  # dealt with
        alarm("PAH-2", 10), alarm("PAH-2", 5),                        # came back after the job: one alarm
        alarm("TAH-9", 24 * 8, "H-1"),                                # older than the window
    )
    assert [a["payload"]["alarm_id"] for a in await eng._get_active_alarms("S")] == ["PAH-2-5"]


async def test_the_brief_counts_every_open_item_and_says_when_it_shows_fewer(engine):
    eng = engine(*[order(f"WO-{i}", i) for i in range(1, 13)], row("ptw_generated", 3, ptw_id="PTW-7", ptw_type="hot_work", asset_ids=["V-247"]),
                 row("ptw_generated", 40, ptw_id="PTW-OLD", ptw_type="hot_work", asset_ids=["V-1"]))
    brief = await eng.assemble_shift_handover_brief(ShiftHandoverEvent(
        source_system="manual", site_id="S", outgoing_shift_lead_id="a", incoming_shift_lead_id="b", handover_time=NOW))
    assert brief.headline.startswith("Shift handover: 12 open work orders, 0 active alarms")
    assert "Open work orders, 12 (showing 5):" in brief.body
    assert "PTW-7" in brief.body and "PTW-OLD" not in brief.body
