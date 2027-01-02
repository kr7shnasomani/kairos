"""A job reported as finished is judged, and its interview started, without anyone asking for it.

Service-free: fakes only. No stack, no secrets, no network.
"""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from api.services import interviews
from workers import interviews as worker

NOW = datetime(2026, 12, 1, tzinfo=UTC)


def report(number, hours=0.0, close_notes=None, code="SEAL", site="SITE_001", technician=None):
    return {
        "site_id": site, "occurred_at": (NOW + timedelta(hours=hours)).isoformat(),
        "payload": {"work_order_id": number, "failure_code": code, "close_notes": close_notes, "assigned_technician_id": technician},
    }


def job(number, hours, **kw):
    return [report(number, **kw), report(number, hours, "Replaced the seal", **kw)]


class Db:
    def __init__(self, events=(), sessions=()):
        self.rows = {"operational_events": list(events), "elicitation_sessions": list(sessions)}

    def table(self, name):
        return _Query(self.rows[name])


class _Query:
    def __init__(self, rows):
        self.rows, self.negate = rows, False

    def _keep(self, column, test):
        def read(r):
            return r["payload"].get(column.split("->>")[1]) if "->>" in column else r.get(column)
        self.rows = [r for r in self.rows if test(read(r)) != self.negate]
        self.negate = False
        return self

    @property
    def not_(self):
        self.negate = True
        return self

    def eq(self, column, value):
        return self if column == "event_type" else self._keep(column, lambda v: v == value)

    def in_(self, column, values):
        return self._keep(column, lambda v: v in values)

    def select(self, *_a, **_k):
        return self

    order = limit = select

    def execute(self):
        return SimpleNamespace(data=list(self.rows))


JOB = {"site_id": "SITE_001", "asset_id": "P-101", "work_order_id": "WO-9", "failure_code": "SEAL"}
COMMON = [*job("WO-1", 2), *job("WO-2", 3), *job("WO-3", 4)]


async def reasons(events, **over):
    return (await interviews.interview_reasons(Db(events), **{**JOB, **over}))[0]


async def test_an_ordinary_job_is_left_alone():
    assert await reasons([*COMMON, *job("WO-9", 3)]) == []


async def test_a_job_is_counted_once_however_often_it_is_reported():
    """Two jobs, four reports: counted by report, a rare failure looked common."""
    assert await reasons([*job("WO-1", 2), *job("WO-9", 2)]) == ["rare_failure_code (count=2)"]


async def test_the_repair_time_comes_from_the_first_and_the_closing_report():
    assert await reasons([*COMMON, *job("WO-9", 30)]) == ["slow_resolution (hours=30.0, p90=4.0)"]


async def test_close_notes_that_say_the_usual_way_failed_count_as_novel():
    notes = "Not in the manual. Used a workaround with a temporary gasket."
    assert await reasons([*COMMON, report("WO-9"), report("WO-9", 3, notes)]) == ["novel_troubleshooting"]
    assert not interviews.reads_as_novel("Replaced the seal as per procedure")


async def test_a_blank_failure_code_is_not_rare():
    assert await reasons([report("WO-9", code=""), report("WO-9", 2, "Done", code="")], failure_code="") == []


async def test_the_same_number_at_another_site_and_showcase_jobs_are_not_this_plants_history():
    other = [*job("WO-9", 90, site="SITE_002"), *job("WO-5", 1, site="SITE_DEMO"), *job("WO-6", 1, site="SITE_DEMO")]
    assert await reasons([*job("WO-9", 2), *other]) == ["rare_failure_code (count=2)"]


class Temporal:
    def __init__(self, error=None):
        self.started, self.error = [], error

    async def start_workflow(self, name, params, **options):
        if self.error:
            raise self.error
        self.started.append((name, params, options["id"]))


@pytest.fixture
def run(monkeypatch):
    async def go(db, temporal):
        async def connect(_address):
            return temporal
        monkeypatch.setattr("api.cloud.connect", lambda: db)
        monkeypatch.setattr("temporalio.client.Client.connect", connect)
        return await worker._start(JOB)
    return go


async def test_the_interview_is_addressed_to_the_technician_or_else_the_site(run):
    named, unnamed = Temporal(), Temporal()
    assert await run(Db(job("WO-9", 2, technician="u-tech")), named) == "started"
    assert named.started == [("MicroInterviewWorkflow", {
        "work_order_id": "WO-9", "asset_id": "P-101", "failure_code": "SEAL", "triggered_by": "u-tech",
    }, "elicitation-closeout-SITE_001-WO-9")]
    await run(Db(job("WO-9", 2)), unnamed)
    assert unnamed.started[0][1]["triggered_by"] == "site-SITE_001"


@pytest.mark.parametrize("status", ["completed", "questions_ready"])
async def test_a_closeout_sent_again_asks_nobody_twice(run, status):
    temporal = Temporal()
    session = {"session_id": "s", "work_order_id": "WO-9", "asset_id": "P-101", "status": status, "created_at": NOW.isoformat()}
    assert await run(Db(job("WO-9", 2), [session]), temporal) == "already_interviewed"
    assert temporal.started == []


async def test_another_plants_job_with_the_same_number_does_not_count_as_interviewed(run):
    session = {"session_id": "s", "work_order_id": "WO-9", "asset_id": "DEMO-P-9", "status": "completed", "created_at": NOW.isoformat()}
    assert await run(Db(job("WO-9", 2), [session]), Temporal()) == "started"


async def test_a_run_already_started_is_not_an_error_but_a_sleeping_temporal_is_retried(run):
    from temporalio.exceptions import WorkflowAlreadyStartedError

    already = WorkflowAlreadyStartedError("id", "MicroInterviewWorkflow")
    assert await run(Db(job("WO-9", 2)), Temporal(already)) == "already_interviewed"
    with pytest.raises(ConnectionError):  # Celery retries on any error
        await run(Db(job("WO-9", 2)), Temporal(ConnectionError("asleep")))
    assert worker.interview_finished_job.autoretry_for == (Exception,)


# --- the ingest -----------------------------------------------------------------------------------

async def _ingest(monkeypatch, close_notes, *, queue_down=False):
    from api.models.event import WorkOrderEvent
    from api.routers import events
    from tests.fakes import ADMIN

    seen, queued = [], []

    async def nothing(*_a, **_k):
        return None

    async def same(asset_id, *_a):
        return asset_id

    class Bus:
        def __init__(self, *_a):
            pass

        async def is_duplicate(self, *_a, business_id, content):
            seen.append(("asked", business_id))
            return False

        async def mark_seen(self, *_a, business_id, content):
            seen.append(("marked", business_id))

        publish_work_order = correlate_events = nothing

    def delay(sent):
        if queue_down:
            raise ConnectionError("queue down")
        queued.append(sent)
        seen.append(("queued", None))

    class Rows:
        data = []

    class Table:
        def __getattr__(self, name):
            return (lambda *_a, **_k: Rows()) if name == "execute" else (lambda *_a, **_k: self)

    for name in ("_store_event", "_materialise_event_node", "_repair_before"):
        monkeypatch.setattr(events, name, nothing)
    monkeypatch.setattr(events, "_canonical_asset", same)
    monkeypatch.setattr(events, "EventBusService", Bus)
    monkeypatch.setattr(events, "assemble_brief", SimpleNamespace(apply_async=lambda **_k: SimpleNamespace(id="t-1")))
    monkeypatch.setattr(events, "interview_finished_job", SimpleNamespace(delay=delay))
    redis = SimpleNamespace(get=nothing, setex=nothing)
    event = WorkOrderEvent(source_system="SAP_PM", site_id="SITE_001", work_order_id="WO-9", asset_id="P-101",
                           failure_code="SEAL", description="Leak", close_notes=close_notes)
    out = await events.ingest_work_order(
        event, ADMIN, redis, SimpleNamespace(table=lambda _n: Table()), SimpleNamespace(LATE_ARRIVAL_WINDOW_MINUTES=5), None, None, None)
    assert out["status"] == "accepted"
    return seen, queued


async def test_only_a_finished_job_is_queued_and_the_event_is_marked_seen_last(monkeypatch):
    seen, queued = await _ingest(monkeypatch, "Replaced the seal")
    assert queued == [JOB]
    # Its own key, so a repair closed within minutes of its first report is not dropped as a repeat of it.
    assert seen == [("asked", "SITE_001:P-101:WO-9:closed"), ("queued", None), ("marked", "SITE_001:P-101:WO-9:closed")]

    seen, queued = await _ingest(monkeypatch, None)
    assert queued == [] and seen == [("asked", "SITE_001:P-101:WO-9"), ("marked", "SITE_001:P-101:WO-9")]


async def test_a_queue_that_is_down_never_fails_the_event(monkeypatch):
    seen, _ = await _ingest(monkeypatch, "Replaced the seal", queue_down=True)
    assert seen[-1] == ("marked", "SITE_001:P-101:WO-9:closed")
