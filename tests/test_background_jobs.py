"""Jobs outside a request: the ingestion workflow, escalation, off-boarding and the workers' limits.

Service-free: fakes only. No stack, no secrets, no network.
"""

import asyncio
from types import SimpleNamespace

from api.config import Settings


def test_every_workflow_activity_is_registered_with_the_temporal_worker():
    """An activity the workflow calls but the worker does not register fails only when it is reached,
    which for a failure-handling activity is exactly when something has already gone wrong."""
    import re
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    base = next(c for c in (root / "backend", Path("/app")) if (c / "workflows" / "document_pipeline.py").exists())
    pipeline = (base / "workflows" / "document_pipeline.py").read_text()
    worker = (base / "workers" / "temporal_worker.py").read_text()
    activities = re.findall(r"@activity\.defn\s*\n(?:async )?def (\w+)", pipeline)
    assert activities, "no activities found"
    registered = worker.split("activities=[")[1]
    for name in activities:
        assert re.search(rf"\b{name}\b", registered), f"{name} is not registered with the worker"


def test_run_with_client_closes_the_shared_client_even_when_the_task_fails():
    import asyncio

    from api.services import http

    closed = []

    async def fake_close():
        closed.append(True)

    original = http.close_shared_client
    http.close_shared_client = fake_close
    try:
        async def boom():
            raise RuntimeError("task failed")

        try:
            http.run_with_client(boom())
        except RuntimeError:
            pass
        assert closed == [True]
        assert http.run_with_client(asyncio.sleep(0, result=7)) == 7
    finally:
        http.close_shared_client = original


def test_pipeline_quarantine_row_is_inserted_once_across_retries():
    from workflows.document_pipeline import _quarantine_once

    rows: list[dict] = []

    class _Q:
        def __init__(self):
            self.filters: dict = {}

        def select(self, *_a):
            return self

        def eq(self, col, val):
            self.filters[col] = val
            return self

        def limit(self, _n):
            return self

        def insert(self, row):
            self.row = row
            return self

        def execute(self):
            if hasattr(self, "row"):
                rows.append(self.row)
                return SimpleNamespace(data=[self.row])
            hit = [r for r in rows if r["content"] == self.filters["content"]
                   and r["session_context"].get("source_document_id") == self.filters["session_context->>source_document_id"]]
            return SimpleNamespace(data=hit)

    sb = SimpleNamespace(table=lambda _n: _Q())
    row = {"content": "PID element: XV-1 (valve)", "session_context": {"source_document_id": "D-1"}}
    # A Temporal retry re-runs the activity; the second attempt must not add a second review item.
    assert asyncio.run(_quarantine_once(sb, row, "source_document_id", "D-1")) is True
    assert asyncio.run(_quarantine_once(sb, row, "source_document_id", "D-1")) is False
    assert len(rows) == 1


def test_sla_escalation_runs_once_per_row_even_when_two_reads_overlap():
    from api.services.sla_service import SLAService

    conflicts = {"C-1": {"conflict_id": "C-1", "track": "engineering", "asset_id": "EQ-101",
                         "sla_deadline": "2026-01-01T00:00:00+00:00", "status": "open", "escalated_at": None}}
    audits: list = []

    class _T:
        def __init__(self, name):
            self.name, self.op, self.values, self.ids = name, "select", None, None

        def select(self, *_a):
            return self

        def lt(self, *_a):
            return self

        def neq(self, *_a):
            return self

        def eq(self, *_a):
            return self

        def is_(self, *_a):
            return self

        @property
        def not_(self):
            return self

        def like(self, *_a):
            return self

        def or_(self, *_a):
            return self

        def in_(self, _col, ids):
            self.ids = ids
            return self

        def update(self, values):
            self.op, self.values = "update", values
            return self

        def insert(self, rows):
            self.op = "insert"
            audits.extend(rows if isinstance(rows, list) else [rows])
            return self

        def execute(self):
            if self.name != "knowledge_conflicts" or self.op == "insert":
                return SimpleNamespace(data=[])
            pending = [r for r in conflicts.values() if r["escalated_at"] is None]
            if self.op == "select":
                return SimpleNamespace(data=[dict(r) for r in pending])
            hit = [r for r in pending if r["conflict_id"] in self.ids]
            for r in hit:
                r.update(self.values)
            return SimpleNamespace(data=[dict(r) for r in hit])

    sb = SimpleNamespace(table=lambda n: _T(n))
    first = asyncio.run(SLAService.check_and_escalate(sb))
    second = asyncio.run(SLAService.check_and_escalate(sb))

    assert first["conflicts_escalated"] == 1 and second["conflicts_escalated"] == 0
    assert [a["entity_id"] for a in audits] == ["C-1"]


def test_sla_escalation_chunks_a_large_backlog():
    """Every id goes into the request URL, so a large backlog is sent in chunks, not one request."""
    from api.services import sla_service

    calls: list = []

    class _T:
        def update(self, _values):
            return self

        def in_(self, _col, ids):
            calls.append(list(ids))
            self.ids = ids
            return self

        def is_(self, *_a):
            return self

        def execute(self):
            return SimpleNamespace(data=[{"item_id": i} for i in self.ids])

    rows = [{"item_id": f"Q-{n}"} for n in range(sla_service._ESCALATE_CHUNK * 2 + 5)]
    sb = SimpleNamespace(table=lambda _n: _T())
    out = asyncio.run(sla_service._escalate(sb, "quarantine_items", "item_id", rows, {"escalated_at": "now"}))

    assert [len(c) for c in calls] == [sla_service._ESCALATE_CHUNK, sla_service._ESCALATE_CHUNK, 5]
    assert len(out) == len(rows)


def test_far_off_boarding_sessions_wait_in_the_database_not_the_broker():
    """Redis hands a message held past its visibility timeout (one hour) to a worker again, every hour,
    for as long as the session is days away."""
    import inspect

    from api.routers import elicitation
    from workers.celery_app import celery_app

    assert 'if row["session_number"] == 1:\n            generate_offboarding_questions' in inspect.getsource(elicitation)
    due = celery_app.conf.beat_schedule["offboarding-due"]
    import workers.offboarding  # noqa: F401 - registers the task

    assert due["task"] in celery_app.tasks


def test_drift_is_flagged_inside_the_windows_that_pair_events():
    """Events are paired only within these windows, so a tolerance above them could never be passed."""
    from api.config import Settings

    fields = Settings.model_fields
    tolerance = fields["TIMESTAMP_DRIFT_TOLERANCE_MINUTES"].default
    assert tolerance < fields["LATE_ARRIVAL_WINDOW_MINUTES"].default and tolerance < fields["DEDUP_WINDOW_MINUTES"].default


def test_the_ingestion_worker_takes_a_few_files_at_a_time():
    from workers import temporal_worker

    assert "max_concurrent_activities=4" in open(temporal_worker.__file__).read()
