"""Layer 8 delay compensation — ARCHITECTURE.md §Layer 8, third normalization operation.

The architecture asks for out-of-sequence events to be "buffered and reordered before being
committed to the trigger queue", with a configurable late-arrival window.

Kairos implements this by delaying the **derived output** rather than the source of record:
events are written to `operational_events` immediately, and brief assembly is deferred by
`LATE_ARRIVAL_WINDOW_MINUTES`. A later event for the same asset revokes the pending task and
re-enqueues, so the brief waits for stragglers; assembly then reads events back ordered by
`occurred_at`, which is where the reordering happens. Nothing is ever held in a buffer that
could lose it.

The load-bearing exemption is PTW. A uniform hold would deliver a safety brief *after* the
permit was issued, so PTW is immediate. It leaves other events' pending briefs alone: they go to
other recipients (the technician, the site), and their assembly already reads the permit back
from `operational_events`.

Source inspection. No stack, no secrets, no network.
"""

import asyncio
import inspect
import time
from types import SimpleNamespace

from api.config import Settings
from api.routers import events as events_router

SOURCE = inspect.getsource(events_router)


def test_late_arrival_window_is_configurable():
    s = Settings()
    assert s.LATE_ARRIVAL_WINDOW_MINUTES > 0
    assert "LATE_ARRIVAL_WINDOW_MINUTES * 60" in SOURCE, (
        "brief assembly must be deferred by the configured late-arrival window"
    )


def test_brief_assembly_is_deferred_not_immediate():
    """The buffer. Without `countdown`, a brief is assembled from the first event alone and a
    correlated event arriving 10 s later has nothing to attach to."""
    assert "countdown=window_secs" in SOURCE


def test_a_later_event_revokes_the_pending_brief():
    """The reorder tolerance: re-enqueuing restarts the window so the brief captures both
    events, instead of emitting one brief per event."""
    assert "control.revoke(" in SOURCE
    assert "kairos:brief_pending:" in SOURCE


def test_ptw_is_exempt_from_the_hold_and_leaves_other_briefs_alone():
    """The safety-critical exemption. A held PTW brief is worse than no buffering at all —
    the permit would already be issued by the time the brief arrived. And it must not cancel the
    technician's work-order brief: different recipient, different brief."""
    ptw = SOURCE[SOURCE.index("async def ingest_ptw"):]
    ptw = ptw[: ptw.index("@router.post", 10)] if "@router.post" in ptw[10:] else ptw
    assert "countdown" not in ptw, "PTW must not be delayed by the late-arrival window"
    assert "control.revoke(" not in ptw, "a PTW must not cancel another event's pending brief"


def test_pending_brief_slot_is_per_event_not_per_asset():
    """Two work orders on one asset go to two technicians. A per-asset slot made the second
    revoke the first's queued brief, so only the last technician was briefed."""
    assert 'f"kairos:brief_pending:{payload.asset_id}:{payload.work_order_id}"' in SOURCE
    assert 'f"kairos:brief_pending:{payload.asset_id}"' not in SOURCE


def test_assembly_reads_events_ordered_by_occurred_at():
    """Where the actual reordering happens: arrival order does not matter because assembly
    reads the source of record back in `occurred_at` order."""
    from api.services import brief_engine

    assert '.order("occurred_at"' in inspect.getsource(brief_engine)


# --- Dedup is recorded after the ingest succeeds, never before ----------------------------------


class _FakeRedis:
    def __init__(self):
        self.keys: dict[str, str] = {}

    async def get(self, key):
        return self.keys.get(key)

    async def set(self, key, value, ex=None, nx=False):
        if nx and key in self.keys:
            return None
        self.keys[key] = value
        return True


def _bus():
    from api.services.event_bus import EventBusService

    return EventBusService(_FakeRedis(), Settings())


def test_checking_for_a_duplicate_does_not_record_the_event():
    """Recording at check time meant a POST that then failed (DSQL 500) made the connector's
    retry answer "deduplicated", so a critical PTW brief was never created."""

    async def run():
        bus = _bus()
        assert await bus.is_duplicate("EQ-1", "ptw_generated", business_id="PTW-9") is False
        assert await bus.is_duplicate("EQ-1", "ptw_generated", business_id="PTW-9") is False, (
            "a failed first attempt must leave the retry free to run"
        )
        await bus.mark_seen("EQ-1", "ptw_generated", business_id="PTW-9")
        assert await bus.is_duplicate("EQ-1", "ptw_generated", business_id="PTW-9") is True

    asyncio.run(run())


def test_every_duplicate_check_is_paired_with_a_mark_after_success():
    assert SOURCE.count("is_duplicate(") == SOURCE.count("mark_seen(") > 0


def test_event_insert_is_idempotent_on_event_id():
    """A retry after a partial failure re-runs the handler; a plain insert would hit the primary
    key and 500 forever, so the brief would still never be created. It must not be an upsert
    either: `event_id` is client-supplied, so that let any ingest role overwrite another event."""
    assert ".upsert(" not in SOURCE and "on_conflict" not in SOURCE
    assert SOURCE.count("await _store_event(db, {") >= 6


class _EventsTable:
    def __init__(self, db):
        self.db, self.op, self.row, self.filters = db, "select", None, {}

    def insert(self, row):
        self.op, self.row = "insert", row
        return self

    def upsert(self, *_a, **_k):
        raise AssertionError("an upsert lets a caller overwrite another event")

    def select(self, *_a):
        return self

    def eq(self, key, value):
        self.filters[key] = value
        return self

    def limit(self, *_a):
        return self

    def execute(self):
        from postgrest.exceptions import APIError

        if self.op == "insert":
            if self.row["event_id"] in self.db.rows:
                raise APIError({"code": "23505", "message": "duplicate key value"})
            self.db.rows[self.row["event_id"]] = self.row
            return SimpleNamespace(data=[self.row])
        return SimpleNamespace(data=[r for r in self.db.rows.values() if r["event_id"] == self.filters["event_id"]])


class _EventsDB:
    def __init__(self):
        self.rows: dict[str, dict] = {}

    def table(self, _name):
        return _EventsTable(self)


def _event_row(**over):
    return {"event_id": "ev-1", "event_type": "work_order_created", "site_id": "SITE_001",
            "asset_id": "EQ-101", "payload": {"work_order_id": "WO-1"}, **over}


def test_store_event_inserts_a_new_event():
    db = _EventsDB()
    asyncio.run(events_router._store_event(db, _event_row()))
    assert db.rows["ev-1"]["asset_id"] == "EQ-101"


def test_store_event_accepts_an_identical_retry():
    db = _EventsDB()
    asyncio.run(events_router._store_event(db, _event_row()))
    asyncio.run(events_router._store_event(db, _event_row(received_at="later")))  # same event, a retry


def test_store_event_accepts_a_retry_whose_payload_has_a_new_received_at():
    """`received_at` lives in the payload and is stamped per request, so every honest retry differed."""
    db = _EventsDB()
    asyncio.run(events_router._store_event(db, _event_row(payload={"work_order_id": "WO-1", "received_at": "t1"})))
    asyncio.run(events_router._store_event(db, _event_row(payload={"work_order_id": "WO-1", "received_at": "t2"})))
    assert db.rows["ev-1"]["payload"]["received_at"] == "t1"


def test_store_event_refuses_to_overwrite_another_event_and_changes_nothing():
    import pytest
    from fastapi import HTTPException

    db = _EventsDB()
    asyncio.run(events_router._store_event(db, _event_row()))
    for change in ({"payload": {"work_order_id": "WO-2"}}, {"asset_id": "EQ-999"},
                   {"site_id": "SITE_002"}, {"event_type": "ptw_generated"}):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(events_router._store_event(db, _event_row(**change)))
        assert exc.value.status_code == 409
    assert {**db.rows["ev-1"], "received_at": None} == {**_event_row(), "received_at": None}


def test_when_an_event_reached_us_is_our_clock_not_the_senders():
    """It decides who may see an older interview programme, so a backdated job must not open one."""
    db = _EventsDB()
    asyncio.run(events_router._store_event(db, _event_row(received_at="2001-01-01T00:00:00+00:00")))
    assert db.rows["ev-1"]["received_at"] > "2026"


def test_store_event_reraises_other_database_errors():
    import pytest
    from postgrest.exceptions import APIError

    class Down(_EventsDB):
        def table(self, _name):
            t = _EventsTable(self)
            t.execute = lambda: (_ for _ in ()).throw(APIError({"code": "23503", "message": "fk"}))
            return t

    with pytest.raises(APIError):
        asyncio.run(events_router._store_event(Down(), _event_row()))


# --- The cool-down must not swallow a different kind of brief ------------------------------------


class _Table:
    def __init__(self, rows):
        self.rows, self.filters = rows, []

    def select(self, *_a, **_k):
        return self

    def eq(self, key, value):
        self.filters.append(lambda r: r.get(key) == value)
        return self

    def neq(self, key, value):
        self.filters.append(lambda r: r.get(key) != value)
        return self

    def gte(self, *_a):
        return self

    def in_(self, *_a):
        return self

    def limit(self, *_a):
        return self

    def insert(self, row):
        self.rows.append(row)
        return self

    def update(self, _values):
        self.rows = []  # no deviation flag in these tests, so no brief's hold changes
        return self

    def execute(self):
        return SimpleNamespace(data=[r for r in self.rows if all(f(r) for f in self.filters)])


class _Db:
    def __init__(self):
        self.briefs: list[dict] = []

    def table(self, _name):
        return _Table(self.briefs)


def _brief(brief_id, trigger, priority="normal"):
    from api.models.brief import Brief

    return Brief(
        # One trigger event per brief: `deliver` derives the stored id from it.
        brief_id=brief_id, trigger_event_id=f"evt-{brief_id}", trigger_event_type=trigger, asset_id="EQ-1",
        recipient_user_id="tech-1", priority=priority, headline="h", body="b", confidence=0.8,
    )


def _engine():
    from api.services.brief_engine import BriefEngine

    engine = BriefEngine.__new__(BriefEngine)
    engine.db = _Db()
    engine.settings = SimpleNamespace(KAIROS_PHASE=2)  # stores the brief, skips the Redis push
    return engine


def test_cooldown_does_not_suppress_the_recurring_failure_brief():
    """WO-1 at 09:05, then a same-family WO-2 at 10:00: the "failed twice" brief is a different
    kind of message to the same technician and must not be swallowed by WO-1's cool-down."""

    async def run():
        engine = _engine()
        first = await engine.deliver(_brief("b1", "work_order_created"), None)
        return first, await engine.deliver(_brief("b2", "recurring_failure_detected", "high"), None)

    first, second = asyncio.run(run())
    assert second != first


def test_cooldown_still_collapses_a_repeat_of_the_same_kind():
    async def run():
        engine = _engine()
        first = await engine.deliver(_brief("b1", "work_order_created"), None)
        return first, await engine.deliver(_brief("b2", "work_order_created"), None)

    first, second = asyncio.run(run())
    assert second == first


def test_two_different_tag_outs_on_one_asset_are_both_kept():
    """Keyed on asset and type alone, a second tag-out on the same asset inside ten minutes answered
    "deduplicated" and was never stored. Only the same tag-out (same event id) is a duplicate."""
    import inspect

    from api.routers import events

    src = inspect.getsource(events.ingest_tag_out)
    assert "is_duplicate(payload.asset_id, payload.event_type, business_id=payload.event_id)" in src
    assert "mark_seen(payload.asset_id, payload.event_type, business_id=payload.event_id)" in src


# --- Identity, times and retries ---------------------------------------------------------

import pytest  # noqa: E402
from pydantic import ValidationError  # noqa: E402

from api.models import event as event_models  # noqa: E402


def _work_order(**over):
    return event_models.WorkOrderEvent(**{
        "site_id": "SITE_A", "source_system": "SAP_PM", "work_order_id": "WO-1", "asset_id": "P-1",
        "failure_code": "LEAK", "description": "d", "assigned_technician_id": "u", **over,
    })


def test_two_sites_may_use_one_number():
    """Permit, work-order and alarm numbers are each site's own. Keyed on the number alone, site B's
    permit was "deduplicated" against site A's and got no brief, and a demo id could block a real one."""
    for key in ("work_order_id", "ptw_id", "alarm_id"):
        asset = "" if key == "ptw_id" else "{payload.asset_id}:"  # one job or alarm number can be for two pumps
        assert f'f"{{payload.site_id}}:{asset}{{payload.{key}}}' in SOURCE
        assert f"business_id=payload.{key}" not in SOURCE


@pytest.mark.parametrize("when", ["9999-12-31T23:59:59Z", "1999-12-31T00:00:00Z", "31/12/2026"])
def test_a_wild_event_time_is_refused_before_anything_is_stored(when):
    with pytest.raises(ValidationError):
        _work_order(occurred_at=when)


@pytest.mark.parametrize("sent, read", [
    ("", None), ("0001-01-01T00:00:00", None), ("1900-01-01", None), ("9999-12-31", None), ("99991231", None), ("00000000", None),
    ("31.12.2026", "2026-12-31T00:00:00+00:00"), ("20261231T140000Z", "2026-12-31T14:00:00+00:00"), ("2026-12-31T24:00:00", "2027-01-01T00:00:00+00:00"), ("2026-12-31T14:00:00+05:30", "2026-12-31T14:00:00+05:30"), ("2026-12-31 14:00:00 +0530", "2026-12-31T14:00:00+05:30")])
def test_an_open_end_date_does_not_lose_the_event(sent, read):
    """"Bearing failed, do not start" was refused because its end date was 9999-12-31."""
    event = _work_order(planned_start=sent)
    assert (event.planned_start and event.planned_start.isoformat()) == read
    assert read or not sent.strip("0") or event.extra == {"planned_start": sent}


def test_a_year_one_event_time_means_none_was_sent():
    event = _work_order(occurred_at="0001-01-01T00:00:00Z")
    assert event.occurred_at == event.received_at and event.extra == {"occurred_at": "0001-01-01T00:00:00Z"}


def test_an_event_cannot_call_itself_another_kind():
    sent = _work_order(event_type="ptw_generated")  # the sender's own word is kept beside the event, and counts for nothing
    assert sent.event_type == _work_order().event_type == "work_order_created" and sent.extra == {"event_type": "ptw_generated"}


def test_event_ids_are_bounded():
    with pytest.raises(ValidationError):
        _work_order(work_order_id="W" * 201)
    with pytest.raises(ValidationError):
        _work_order(event_id="")


def test_a_retry_without_a_time_is_the_same_event():
    """The server stamped `occurred_at` on each attempt, so the retry differed from the stored row and
    was refused for good."""
    db = _EventsDB()
    for _ in range(2):
        payload = _work_order(event_id="EV-9").model_dump(mode="json")
        asyncio.run(events_router._store_event(db, _event_row(event_id="EV-9", occurred_at=payload["occurred_at"], payload=payload)))
    timed = _work_order(event_id="EV-9", occurred_at="2026-01-01T00:00:00Z").model_dump(mode="json")
    with pytest.raises(Exception) as exc:  # a real time that differs is a different event
        asyncio.run(events_router._store_event(db, _event_row(event_id="EV-9", occurred_at=timed["occurred_at"], payload=timed)))
    assert exc.value.status_code == 409


def test_the_same_work_order_reported_again_is_not_a_recurring_failure():
    rows = [{"payload": {"failure_code": "LEAK", "work_order_id": "WO-1"}}]
    family = events_router.failure_family("LEAK")
    assert events_router._count_recurrences(rows, family, "WO-1") == 0
    assert events_router._count_recurrences(rows, family, "WO-2") == 1


def test_a_handover_slot_belongs_to_its_incoming_lead():
    assert 'shift:{payload.site_id}:{payload.incoming_shift_lead_id}"' in SOURCE


def test_a_permit_changed_and_changed_back_is_news_both_times():
    async def run():
        bus, news = _bus(), []
        for scope in ("A", "A", "AB", "A"):
            news.append(not await bus.is_duplicate("", "ptw_generated", business_id="PTW-9", content=scope))
            await bus.mark_seen("", "ptw_generated", business_id="PTW-9", content=scope)
        assert news == [True, False, True, True]

    asyncio.run(run())


# --- what a source system sends that nobody thought of ---------------------------------------------


def _permit(**more):
    from api.models.event import PTWEvent
    return PTWEvent(**{"source_system": "PTW", "site_id": "SITE_001", "ptw_id": "PTW-1", "work_area": "Bay", "asset_ids": ["P-1"], "ptw_type": "isolation",
                       "issuing_engineer_id": "u", "occurred_at": "2026-07-01T00:00:00Z"} | more)


def test_a_field_kairos_does_not_have_is_kept_shown_and_named_in_the_reply():
    """A permit's own isolation points and its end date were dropped, and the sender was told "accepted"."""
    from api.services.brief_facts import also_sent
    permit = _permit(isolation_points=["XV-1", "XV-2"], valid_until="2026-07-02", empty=None, _demo_visitor="x", brief_priority="low")
    assert permit.extra == {"isolation_points": ["XV-1", "XV-2"], "valid_until": "2026-07-02", "_demo_visitor": "x", "brief_priority": "low"}
    sent = permit.model_dump(mode="json")
    assert "brief_priority" not in sent and "_demo_visitor" not in sent  # a sender sets nothing that only Kairos sets
    assert "XV-1" in also_sent(sent)[0] and "2026-07-02" in also_sent(sent)[0]
    assert events_router._no_field(permit)["stored_not_used"] == sorted(permit.extra) and events_router._no_field(_permit()) == {}
    assert type(permit)(**sent).extra == permit.extra  # read back from the table it is the same
    long = _permit(blob="x" * 9000, points=[f"XV-{n}" for n in range(3000)], gas_test="40 % LEL, DO NOT ENTER").extra
    assert long["gas_test"] == "40 % LEL, DO NOT ENTER" and "cut here, 9000 letters" in long["blob"] and "XV-0" in long["points"] and sum(map(len, long.values())) < 9000


@pytest.mark.parametrize(("first", "second", "same"), [
    ({}, {"event_id": "other", "source_system": "SAP", "occurred_at": "2026-07-01T00:03:00Z"}, True),  # one job told by two systems
    ({"description": "leak at the seal"}, {"description": "  Leak at the SEAL "}, True),
    ({"description": "leak at the seal"}, {"description": "gas at 40 % LEL, area closed"}, False),
    ({}, {"asset_id": "P-102"}, False), ({}, {"close_notes": "done"}, False), ({}, {"lel_percent": 40}, False),
])
def test_only_an_event_that_says_the_same_is_the_same_event(first, second, same):
    """The same number with other words inside ten minutes was answered "deduplicated" and lost."""
    assert (events_router._said(_work_order(**first)) == events_router._said(_work_order(**second))) is same


@pytest.mark.parametrize("sent", [
    {"work_order_id": 4711}, {"description": None}, {"planned_start": None}, {"priority": "1"}, {"priority": None}, {"occurred_at": None},
    {"planned_start": "20261231"}, {"planned_start": "20261231140000"}, {"planned_start": "0000-00-00"}, {"planned_start": "00000000"}, {"failure_code": None}])
def test_ordinary_habits_of_other_systems_are_accepted(sent):
    made = _work_order(**sent)
    if sent.get("planned_start"):
        assert (made.planned_start.isoformat()[:10] if made.planned_start else None) == ("2026-12-31" if "2026" in sent["planned_start"] else None)


def test_lists_and_dates_the_way_other_systems_send_them():
    permit = _permit(asset_ids="P-101, XV-203; XV-204", occurred_at=f"/Date({int(time.time() * 1000)})/")
    assert permit.asset_ids == ["P-101", "XV-203", "XV-204"] and permit.occurred_at.year >= 2026
    from api.services.brief_facts import needs_a_look
    seen = event_models.InspectionCompleteEvent(site_id="S", source_system="SAP", inspection_id="I", asset_id="P-1", inspection_type="VT", inspector_id="u", result=None, findings=["crack", "leak"])
    assert seen.findings == "crack; leak" and needs_a_look(seen.result)


def test_an_alarm_without_its_severity_is_for_a_person():
    from api.services.brief_facts import urgency
    alarm = event_models.AlarmEvent(site_id="S", source_system="DCS", alarm_id="A", asset_id="P-1", alarm_tag="T", alarm_description="d", severity=None, acknowledged_by=None)
    assert urgency(alarm.severity) == "high" and alarm.acknowledged_by == "not given"
    assert [urgency(w) for w in ("4-Low", "3 (Medium)", "niedrig", "not critical", "1", "", None)] == ["low", "normal", "low", "high", "high", "normal", "normal"]
