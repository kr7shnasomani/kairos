"""Regression tests for the cheap fixes from the 2026-10 code review (B8, B11, B12, B13 and four Low items).

Service-free: fakes only. No stack, no secrets, no network.
"""

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from api.config import Settings

# --- B12: last_inspection_date reads the KNOWLEDGE_EDGE that is actually written -----------------


class _Result:
    def __init__(self, record):
        self._record = record

    async def single(self):
        return self._record

    def __aiter__(self):
        return self

    async def __anext__(self):
        raise StopAsyncIteration


class _Session:
    def __init__(self, record, seen, params=None):
        self._record, self._seen, self._params = record, seen, params if params is not None else []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_a):
        return False

    async def run(self, cypher, **params):
        self._seen.append(cypher)
        self._params.append(params)
        return _Result(self._record)


class _Driver:
    def __init__(self, record=None):
        self.record, self.seen, self.params = record, [], []

    def session(self, **_k):
        return _Session(self.record, self.seen, self.params)


def test_last_inspection_query_matches_the_knowledge_edge_property_not_a_relationship_type():
    from api.services.graph import GraphService

    driver = _Driver({"inspection_date": "2026-09-14T10:26:36+00:00"})
    got = asyncio.run(GraphService(driver, "neo4j").get_last_inspection_date("EQ-101"))

    assert got == "2026-09-14T10:26:36+00:00"
    cypher = driver.seen[0]
    # `create_knowledge_edge` writes every edge as :KNOWLEDGE_EDGE {relationship_type: ...}; a
    # `[r:INSPECTION_RECORD]` pattern matches no edge, so the field was always null.
    assert "[r:KNOWLEDGE_EDGE {relationship_type: 'INSPECTION_RECORD'}]" in cypher
    assert "[r:INSPECTION_RECORD]" not in cypher


# --- 2026-10-22 review: edge retries and time travel ----------------------------------------------


def test_knowledge_edge_write_is_idempotent_on_edge_id():
    from api.services.graph import GraphService

    driver = _Driver()
    asyncio.run(GraphService(driver, "neo4j").create_knowledge_edge(
        "EQ-101", "Asset", "DOC-1", "Document", "DOCUMENTED_BY",
        valid_from=datetime(2026, 1, 1, tzinfo=UTC), authority_level=3, document_id="DOC-1", confidence=0.9,
    ))

    write = driver.seen[-1]
    # A Temporal retry re-runs the same write; CREATE added a second copy of the edge every time.
    assert "MERGE (src)-[r:KNOWLEDGE_EDGE {edge_id: $edge_id}]->(tgt)" in write
    assert "CREATE (src)" not in write
    for prop in ("valid_from", "valid_to", "authority_level", "document_id", "confidence", "verification_status"):
        assert f"r.{prop} = ${prop}" in write


def test_a_graph_write_that_fails_late_is_not_taken_as_done():
    """The driver reports an error that comes in after the query was accepted only to whoever reads the result."""
    from api.services.graph import GraphService

    class Late(_Driver):
        def session(self, **_k):
            session = _Session(None, [])

            async def run(_cypher, **_params):
                async def consume():
                    raise ConnectionError("dropped")
                return SimpleNamespace(consume=consume)

            session.run = run
            return session

    graph, day = GraphService(Late(), "neo4j"), datetime(2026, 1, 1, tzinfo=UTC)
    for write in (graph.merge_document_node("D"), graph.merge_concept_node("C"), graph.merge_person_node("P"),
                  graph.merge_organisation_node("O"), graph.close_validity_window("E", day)):
        with pytest.raises(ConnectionError):
            asyncio.run(write)


def test_time_travel_cutoff_is_the_same_instant_whatever_the_offset():
    from api.services.graph import GraphService

    driver = _Driver()
    graph = GraphService(driver, "neo4j")
    asyncio.run(graph.get_asset_knowledge_at("EQ-101", as_of=datetime.fromisoformat("2026-05-01T10:00:00+05:30")))
    asyncio.run(graph.get_asset_knowledge_at("EQ-101", as_of=datetime.fromisoformat("2026-05-01T04:30:00")))

    assert driver.params[0]["as_of"] == driver.params[1]["as_of"] == "2026-05-01T04:30:00+00:00"
    assert "datetime(r.valid_from) <= datetime($as_of)" in driver.seen[0]


def test_last_inspection_is_none_when_there_is_no_record():
    from api.services.graph import GraphService

    assert asyncio.run(GraphService(_Driver(None), "neo4j").get_last_inspection_date("EQ-1")) is None


# --- B13: briefs search the collection ingestion writes -----------------------------------------


def test_brief_vector_search_uses_the_documents_collection():
    from api.services.brief_engine import BriefEngine

    calls = []

    class _Vector:
        async def search(self, collection, vector, **kw):
            calls.append(collection)
            return [{"payload": {}}]

    class _Llm:
        async def embed(self, *_a, **_k):
            return [0.0]

    engine = BriefEngine.__new__(BriefEngine)
    engine.settings, engine.vector, engine.llm = Settings(), _Vector(), _Llm()

    hits = asyncio.run(engine._vector_search("failure SEAL-FAIL", "EQ-1"))

    assert hits and calls == [engine.settings.QDRANT_COLLECTION_DOCUMENTS]


# --- B8: recurrence uses one mapping on both sides ----------------------------------------------


def _rows(*codes):
    return [{"payload": {"failure_code": c}} for c in codes]


def test_recurrence_counts_an_unknown_code_against_itself():
    """`CORROSION` twice in 90 days never recurred: the current side mapped to `CORROSION`, the
    prior side to the `"?"` sentinel."""
    from api.routers.events import _count_recurrences
    from api.utils.failure_families import failure_family

    assert _count_recurrences(_rows("CORROSION"), failure_family("CORROSION")) == 1


def test_recurrence_folds_case_and_whitespace_on_both_sides():
    from api.routers.events import _count_recurrences
    from api.utils.failure_families import failure_family

    assert _count_recurrences(_rows("corrosion", " Corrosion "), failure_family("CORROSION")) == 2
    assert _count_recurrences(_rows("seal-fail"), failure_family("LEAK-MECH")) == 1  # same family


def test_recurrence_ignores_other_families_and_blank_codes():
    from api.routers.events import _count_recurrences
    from api.utils.failure_families import failure_family

    assert _count_recurrences(_rows("BEARING-FAIL", "CORROSION"), failure_family("SEAL-FAIL")) == 0
    # Two work orders that both omit a code are not a recurrence of anything.
    assert _count_recurrences([{"payload": {}}, {"payload": None}, *_rows("")], failure_family("")) == 0
    assert _count_recurrences(_rows("", None), failure_family(None)) == 0


# --- B11: circuit breaker ----------------------------------------------------------------------

NOW = datetime(2026, 10, 1, 12, 0, tzinfo=UTC)


def _ago(days: float) -> str:
    return (NOW - timedelta(days=days)).isoformat()


def test_weeks_are_strict_seven_day_windows():
    from api.services.circuit_breaker import _weekly_counts

    stamps = [_ago(0.1), _ago(6.9), _ago(7.1), _ago(13.9), _ago(14.1), _ago(20.9), _ago(21.1), _ago(27.9)]
    assert _weekly_counts(stamps, NOW) == [2, 2, 2, 2]


def test_the_oldest_window_is_not_nine_days_wide():
    """Days 28 to 30 used to be folded into the last bucket (`min(.., 3)`)."""
    from api.services.circuit_breaker import _weekly_counts

    assert _weekly_counts([_ago(28.5), _ago(29.9), _ago(60)], NOW) == [0, 0, 0, 0]


def test_a_future_timestamp_counts_as_the_current_week():
    from api.services.circuit_breaker import _weekly_counts

    assert _weekly_counts([(NOW + timedelta(minutes=5)).isoformat()], NOW) == [1, 0, 0, 0]


class _Table:
    def __init__(self, data):
        self._data = data

    def __getattr__(self, _name):
        return lambda *a, **k: self

    def execute(self):
        return SimpleNamespace(data=self._data)


class _Db:
    def __init__(self, override_rows):
        self._rows = override_rows

    def table(self, name):
        return _Table(self._rows if name == "extraction_overrides" else [])


def _check(per_week: list[int]):
    """Run `check` with `per_week[i]` overrides in week i (0 = current)."""
    from api.services.circuit_breaker import CircuitBreakerService

    # `check` reads the real clock, so the rows are dated from it, not from the fixed NOW above.
    now = datetime.now(UTC)
    rows = [{"created_at": (now - timedelta(days=w * 7 + 1)).isoformat()} for w, n in enumerate(per_week) for _ in range(n)]
    return asyncio.run(CircuitBreakerService(_Db(rows)).check("pump"))


def test_a_flat_baseline_can_trip():
    """`[1, 1, 1]` gave std 0 and a z-score of 0, so 50 overrides never halted."""
    out = _check([50, 1, 1, 1])
    assert out["halted"] is True
    assert out["override_count_7d"] == 50


def test_a_flat_baseline_does_not_trip_on_ordinary_noise():
    assert _check([3, 1, 1, 1])["halted"] is False  # mean + 2 is not exceeded
    assert _check([4, 1, 1, 1])["halted"] is True


def test_a_nearly_flat_baseline_does_not_trip_on_two_overrides():
    """`[0, 0, 1]` has std 0.58, so two overrides in a week halted extraction for a whole equipment class."""
    assert _check([2, 0, 0, 1])["halted"] is False
    assert _check([3, 0, 0, 1])["halted"] is True


def test_a_varying_baseline_keeps_the_z_score_rule():
    assert _check([9, 1, 2, 3])["halted"] is True  # mean 2, std 1, z = 7
    assert _check([3, 1, 2, 3])["halted"] is False


def test_no_history_is_not_a_halt():
    out = _check([40, 0, 0, 0])
    assert out["halted"] is False and out["reason"] == "insufficient_history"


# --- Low: /search?as_of=garbage is a 422 --------------------------------------------------------


def test_search_rejects_a_bad_as_of_with_422():
    from api.routers.search import search

    with pytest.raises(HTTPException) as exc:
        asyncio.run(search(
            settings=Settings(), current_user={}, driver=None, qdrant=None, es=None, db=None,
            q="pump", asset_id=None, authority_min=5, include_quarantine=False, as_of="garbage", limit=10,
        ))
    assert exc.value.status_code == 422


# --- Low: the feedback recheck is written before the reply ----------------------------------------


async def test_the_feedback_recheck_is_written_before_the_reply(monkeypatch):
    """It ran after the reply, which loses it on a host that freezes the process between requests."""
    from api.models.brief import BriefFeedback
    from api.routers import briefs

    written = []

    async def slow_recheck(brief_id, *_a):
        await asyncio.sleep(0.01)
        written.append(brief_id)

    monkeypatch.setattr(briefs, "_recheck_brief_sources", slow_recheck)
    monkeypatch.setattr(briefs, "_may_read", lambda *_a: True)
    db = SimpleNamespace(table=lambda _n: _Table([{"brief_id": "B-1"}]))
    out = await briefs.submit_feedback("B-1", BriefFeedback(rating="incorrect"), {"user_id": "u1"}, db)
    assert out["status"] == "received" and written == ["B-1"]


# --- Low: the Event-node comment no longer claims none is written --------------------------------


def test_graph_service_no_longer_claims_event_nodes_are_never_written():
    import inspect

    from api.services import graph

    src = inspect.getsource(graph)
    assert "No `Event` node is ever written" not in src
    assert "merge_event_node" in src


# --- Guards for the kept parts of the 2 October Antigravity batch -----------------------------------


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


def test_cors_is_the_outermost_middleware_so_401_403_429_carry_cors_headers():
    """Starlette inserts each added middleware at index 0, so the one added last is outermost. When CORS
    sat innermost, the OPA and rate-limit responses had no CORS headers and the browser only saw
    "Failed to fetch"."""
    from starlette.middleware.cors import CORSMiddleware

    from api.main import app

    names = [m.cls.__name__ for m in app.user_middleware]
    # OpenTelemetry's instrument_app may wrap the stack; CORS must still sit outside everything we add.
    assert names.index("CORSMiddleware") < min(i for i, n in enumerate(names) if n != "CORSMiddleware" and "OpenTelemetry" not in n)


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


def test_a_malformed_id_is_a_404_not_a_500():
    """`GET /briefs/governor` matched `/{brief_id}`, Postgres raised 22P02 on the non-uuid id, and the
    shared DSQL handler answered 500. A malformed id names no record: 404, for every by-id route."""
    from postgrest.exceptions import APIError

    from api.main import app

    handler = app.exception_handlers[APIError]
    request = SimpleNamespace(url="https://api/briefs/governor")
    resp = asyncio.run(handler(request, APIError({"code": "22P02", "message": "invalid input syntax for type uuid"})))
    assert resp.status_code == 404


def _deviation_payload(resolution):
    from api.models.event import DeviationFlagResolveRequest

    return DeviationFlagResolveRequest(resolution=resolution)


class _NoFlag:
    """A DSQL stand-in whose deviation-flag lookup finds nothing (the route then answers 404)."""

    def table(self, _name):
        return self

    def select(self, *_a):
        return self

    def eq(self, *_a):
        return self

    def execute(self):
        return SimpleNamespace(data=[])


def test_an_engineer_cannot_promote_through_the_deviation_resolve_route():
    """Review C17: confirming a deviation marks its quarantine item `promoted`, and promotion is
    reliability/admin only. The route allowed an engineer to do it."""
    from api.routers import events

    engineer = {"user_id": "u-eng", "role": "engineer"}
    with pytest.raises(HTTPException) as exc:
        asyncio.run(events.resolve_deviation_flag("3f2504e0-4f89-11d3-9a0c-0305e82c3301",
                                                  _deviation_payload("promoted"), _NoFlag(), engineer))
    assert exc.value.status_code == 403


@pytest.mark.parametrize("user,resolution", [
    ({"user_id": "u-eng", "role": "engineer"}, "disputed"),     # an engineer can still dismiss
    ({"user_id": "u-rel", "role": "reliability"}, "promoted"),  # reliability can now confirm
    ({"user_id": "u-adm", "role": "admin"}, "promoted"),
])
def test_allowed_deviation_resolutions_reach_the_lookup(user, resolution):
    from api.routers import events

    with pytest.raises(HTTPException) as exc:
        asyncio.run(events.resolve_deviation_flag("3f2504e0-4f89-11d3-9a0c-0305e82c3301",
                                                  _deviation_payload(resolution), _NoFlag(), user))
    assert exc.value.status_code == 404  # past the role check, stopped only by the empty fake


@pytest.mark.parametrize("failing", [None, "audit_log", "moc_items"])
def test_a_deviation_moc_never_exists_without_the_row_that_says_who_asked(monkeypatch, failing):
    from api.models.event import DeviationFlagResolveRequest
    from api.routers import events

    class Db(_Scripted):
        def execute(self):
            if self._table == failing and self._op == "insert":
                raise RuntimeError("store unreachable")
            return super().execute()

    flag = {"item_id": "i-1", "review_status": "pending", "asset_id": "P-1", "content": "valve moved"}
    db = Db({"quarantine_items": [flag], "briefs": [{"brief_id": "b-1"}]})
    monkeypatch.setattr(events, "raised_deviation_open", lambda *_a: False)
    call = events.resolve_deviation_flag(
        "i-1", DeviationFlagResolveRequest(resolution="promoted", moc_warranted=True), db, {"user_id": "u", "role": "admin"})
    if failing is None:
        out = asyncio.run(call)
        assert [t for t, op, _ in db.writes if op == "insert"] == ["audit_log", "moc_items"] and out["briefs_unfrozen"] == 1
        assert ("briefs", "update", {"delivery_frozen": False}) in db.writes
        return
    with pytest.raises(RuntimeError):
        asyncio.run(call)
    # Back in the queue with its briefs still held, so the person can try again.
    assert db.writes[-1][0] == "quarantine_items" and db.writes[-1][2]["review_status"] == "pending"
    assert not [w for w in db.writes if w[0] in ("moc_items", "briefs")]


def test_dismissing_a_deviation_never_drafts_a_moc(monkeypatch):
    """An engineer, who may not confirm a deviation, got a MoC that read "Physical deviation confirmed"."""
    from api.models.event import DeviationFlagResolveRequest
    from api.routers import events

    db = _Scripted({"quarantine_items": [{"item_id": "i-1", "review_status": "pending", "asset_id": "P-1"}]})
    monkeypatch.setattr(events, "raised_deviation_open", lambda *_a: False)
    out = asyncio.run(events.resolve_deviation_flag(
        "i-1", DeviationFlagResolveRequest(resolution="disputed", moc_warranted=True), db, {"user_id": "u", "role": "engineer"}))
    assert out["moc_id"] is None and not [w for w in db.writes if w[0] == "moc_items"]


def test_a_flag_raised_while_another_is_being_resolved_keeps_the_briefs_held(monkeypatch):
    """The release undid the hold of a flag raised between its check and its write."""
    from api.models.event import DeviationFlagResolveRequest
    from api.routers import events

    db = _Scripted({"quarantine_items": [{"item_id": "i-1", "review_status": "pending", "asset_id": "P-1"}],
                    "briefs": [{"brief_id": "b-1"}]})
    db.is_ = lambda *_a: db
    monkeypatch.setattr(events, "raised_deviation_open", lambda *_a, answers=iter([False, True]): next(answers))
    out = asyncio.run(events.resolve_deviation_flag(
        "i-1", DeviationFlagResolveRequest(resolution="disputed"), db, {"user_id": "u", "role": "engineer"}))
    assert db.writes[-1] == ("briefs", "update", {"delivery_frozen": True}) and out["briefs_unfrozen"] == 0


def test_reliability_may_open_the_deviation_resolve_route():
    """The route's role gate names reliability; it used to stop at engineer and admin, so the role
    allowed to promote could not resolve a deviation flag at all."""
    import inspect

    from api.routers import events

    gate = inspect.signature(events.resolve_deviation_flag).parameters["current_user"].default.dependency
    asyncio.run(gate({"role": "reliability"}))


def test_blast_radius_serialises_neo4j_temporal_values():
    """Visual pass 2026-12-01: the P&ID document's blast radius answered 500 because an edge
    carried a `neo4j.time.DateTime`, which the JSON encoder cannot serialise."""
    import json

    from neo4j.time import DateTime

    from api.services.graph import _plain

    edge = _plain({"edge_id": "E1", "valid_from": DateTime(2026, 11, 30, 10, 0, 0), "confidence": 0.9})
    assert edge["valid_from"].startswith("2026-11-30T10:00:00")
    json.dumps(edge)  # would raise on the raw DateTime


# --- Governance red-team pass (2026-12-05) ---------------------------------------------------------


class _OneRow:
    """DSQL stand-in whose every select returns one quarantine row, and which records writes."""

    def __init__(self, row):
        self.row, self.writes = row, []

    def table(self, _name):
        return self

    def select(self, *_a, **_k):
        return self

    def eq(self, *_a):
        return self

    def update(self, values):
        self.writes.append(values)
        return self

    def insert(self, values):
        self.writes.append(values)
        return self

    def execute(self):
        return SimpleNamespace(data=[self.row])


_RAISED = {"item_id": "i-1", "review_status": "pending", "input_type": "deviation_flag",
           "submitted_by": "3f2504e0-4f89-11d3-9a0c-0305e82c3301", "asset_id": "P-1", "session_context": {}}
_ADMIN = {"user_id": "u-adm", "role": "admin"}


def test_a_raised_deviation_flag_cannot_be_promoted_or_disputed_past_its_brief_freeze():
    """Promote or Dispute closed a person's deviation flag but never unfroze the asset's briefs, and the
    resolve route then refuses a non-pending flag, so the briefs stayed frozen for good."""
    from api.models.document import PromoteQuarantineRequest
    from api.routers import governance

    sb = _OneRow(dict(_RAISED))
    payload = PromoteQuarantineRequest(authority_level=4, relationship_type="DOCUMENTED_BY")
    with pytest.raises(HTTPException) as exc:
        asyncio.run(governance.promote_quarantine_item("i-1", payload, sb, None, _ADMIN))
    assert exc.value.status_code == 409
    with pytest.raises(HTTPException) as exc:
        asyncio.run(governance.dispute_quarantine_item("i-1", _ADMIN, sb, {"reason": "x"}))
    assert exc.value.status_code == 409
    assert sb.writes == []


def test_a_pipeline_review_row_still_takes_the_generic_promote():
    """The pipeline files its own checks as deviation flags; they froze nothing and promote as before."""
    from api.models.document import PromoteQuarantineRequest
    from api.routers import governance

    row = {**_RAISED, "submitted_by": governance.tenant.PIPELINE_SUBMITTER, "asset_id": None}
    payload = PromoteQuarantineRequest(authority_level=4, relationship_type="DOCUMENTED_BY")
    with pytest.raises(HTTPException) as exc:
        asyncio.run(governance.promote_quarantine_item("i-1", payload, _OneRow(row), None, _ADMIN))
    assert exc.value.status_code == 400  # past the guard, stopped only by the missing asset


def test_a_dispute_records_its_reason():
    from api.routers import governance

    sb = _OneRow({**_RAISED, "input_type": "field_observation"})
    asyncio.run(governance.dispute_quarantine_item("i-1", {"user_id": "u-rel", "role": "reliability"}, sb, {"reason": "wrong pump"}))
    audit = [w for w in sb.writes if w.get("action") == "quarantine_disputed"]
    assert audit and audit[0]["details"]["reason"] == "wrong pump"


def test_real_assets_hides_every_test_prefix_and_keeps_rows_with_no_asset():
    from api.services.corpus import TEST_ASSET_PREFIXES, real_assets

    seen = []
    real_assets(SimpleNamespace(or_=lambda f: seen.append(f)), "asset_id")
    assert seen[0].startswith("asset_id.is.null,and(")
    for prefix in TEST_ASSET_PREFIXES:
        assert f"asset_id.not.like.{prefix}*" in seen[0]


def test_a_moc_traces_the_document_its_approval_retires():
    """Approval closes source A's edge, so source A's blast radius is the one to show; a supersession
    MoC has no conflict and retires its old document."""
    from api.routers.governance import _moc_blast_document, _supersession

    conflict = {"source_a": {"document_id": "DOC-A"}, "source_b": {"document_id": "DOC-B"}}
    assert _moc_blast_document({}, conflict) == "DOC-A"
    swap = {"conflicting_sources": [{"old": "DOC-OLD", "new": "DOC-NEW"}]}
    assert _supersession(swap) == {"old": "DOC-OLD", "new": "DOC-NEW"}
    assert _moc_blast_document(swap, None) == "DOC-OLD"
    assert _moc_blast_document({"conflicting_sources": []}, None) is None


# ---------------------------------------------------------------------------
# Round 3: governance writes that can be finished and cannot be done twice
# ---------------------------------------------------------------------------

class _Scripted:
    """DSQL stand-in: selects return `rows[table]`; an update filtered on a status that no longer
    holds (`claim_lost`) returns no rows, as PostgREST does when the conditional update matches nothing."""

    def __init__(self, rows, claim_lost=False):
        self.rows, self.claim_lost, self.writes = rows, claim_lost, []
        self._table, self._op, self._payload, self._eqs = None, None, None, []

    def table(self, name):
        self._table, self._op, self._payload, self._eqs = name, "select", None, []
        return self

    def select(self, *_a, **_k):
        return self

    def eq(self, column, value):
        self._eqs.append((column, value))
        return self

    def neq(self, column, value):
        self._eqs.append((column, value))
        return self

    def order(self, *_a, **_k):
        return self

    def limit(self, *_a):
        return self

    def update(self, values):
        self._op, self._payload = "update", values
        return self

    def insert(self, values):
        self._op, self._payload = "insert", values
        return self

    def delete(self):
        self._op, self._payload = "delete", {}
        return self

    def execute(self):
        if self._op == "select":
            rows = self.rows.get(self._table, [])
            return SimpleNamespace(data=rows, count=len(rows))
        conditional = any(c in ("review_status", "status", "review_pending", "confirmed") for c, _ in self._eqs)
        if self._op in ("update", "delete") and conditional and self.claim_lost:
            return SimpleNamespace(data=[])
        self.writes.append((self._table, self._op, self._payload))
        return SimpleNamespace(data=[dict(self._payload)])


_PENDING = {"item_id": "i-2", "review_status": "pending", "input_type": "field_observation",
            "submitted_by": "u-tech", "asset_id": "P-1", "session_context": {}}


def test_a_promote_that_loses_the_claim_writes_no_edge(monkeypatch):
    """The pending check is a read: two promotes, or a promote racing a dispute, each wrote an edge."""
    from api.models.document import PromoteQuarantineRequest
    from api.routers import governance

    edges = []

    class Graph:
        def __init__(self, *_a):
            pass

        async def merge_document_node(self, *_a):
            pass

        async def create_knowledge_edge(self, **kw):
            edges.append(kw)
            return {"edge_id": "e", "conflict": None, "written": True}

    monkeypatch.setattr(governance, "GraphService", Graph)
    payload = PromoteQuarantineRequest(authority_level=4, relationship_type="DOCUMENTED_BY")
    sb = _Scripted({"quarantine_items": [dict(_PENDING)]}, claim_lost=True)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(governance.promote_quarantine_item("i-2", payload, sb, None, _ADMIN))
    assert exc.value.status_code == 409 and edges == []


def test_a_promote_with_no_asset_node_goes_back_to_the_queue(monkeypatch):
    """MATCH found no asset node, so no edge existed, yet the item read promoted."""
    from api.models.document import PromoteQuarantineRequest
    from api.routers import governance

    class Graph:
        def __init__(self, *_a):
            pass

        async def merge_document_node(self, *_a):
            pass

        async def create_knowledge_edge(self, **_kw):
            return {"edge_id": "e", "conflict": None, "written": False}

    monkeypatch.setattr(governance, "GraphService", Graph)
    payload = PromoteQuarantineRequest(authority_level=4, relationship_type="DOCUMENTED_BY")
    sb = _Scripted({"quarantine_items": [dict(_PENDING)]})
    with pytest.raises(HTTPException) as exc:
        asyncio.run(governance.promote_quarantine_item("i-2", payload, sb, None, _ADMIN))
    assert exc.value.status_code == 409
    statuses = [p.get("review_status") for t, op, p in sb.writes if t == "quarantine_items"]
    assert statuses == ["promoted", "pending"]
    assert not [p for t, op, p in sb.writes if t == "audit_log"]


@pytest.mark.parametrize("role, kept", [("demo", 4), ("reliability", 1), ("admin", 1)])
def test_only_a_role_that_may_assert_authority_promotes_above_level_4(monkeypatch, role, kept):
    """Uploads were capped, promotion was not: the demo account could file a level 1 fact, which clears the
    safety gate for everyone reading the showcase."""
    from api.models.document import PromoteQuarantineRequest
    from api.routers import governance

    levels = []

    class Graph:
        def __init__(self, *_a):
            pass

        async def merge_document_node(self, _id, props):
            levels.append(props["authority_level"])

        async def create_knowledge_edge(self, **kw):
            levels.append(kw["authority_level"])
            return {"edge_id": "e", "conflict": None, "written": True}

    monkeypatch.setattr(governance, "GraphService", Graph)
    sb = _Scripted({"quarantine_items": [{**_PENDING, "asset_id": "DEMO-P-1"}]})
    payload = PromoteQuarantineRequest(authority_level=1, relationship_type="DOCUMENTED_BY")
    out = asyncio.run(governance.promote_quarantine_item("i-2", payload, sb, None, {"user_id": "u", "role": role}))
    audit = next(p for t, _op, p in sb.writes if t == "audit_log")
    assert levels == [kept, kept] and out["authority_level"] == kept
    assert audit["details"]["authority_level"] == kept and audit["details"]["requested_authority_level"] == 1


def test_a_moc_decided_meanwhile_is_not_overwritten():
    from api.routers import governance

    moc = {"moc_id": "m-1", "status": "pending_approval"}
    with pytest.raises(HTTPException) as exc:
        asyncio.run(governance._decide_moc(_Scripted({}, claim_lost=True), moc, {"status": "approved"}))
    assert exc.value.status_code == 409
    asyncio.run(governance._decide_moc(_Scripted({}), moc, {"status": "approved"}))


async def test_a_real_event_is_not_filed_on_a_showcase_asset_by_its_alias(monkeypatch):
    from api.routers import events

    async def canonical(*_a, **_k):
        return "DEMO-P-1101A"

    monkeypatch.setattr("api.routers.assets.resolve_canonical_asset_id", canonical)
    with pytest.raises(HTTPException) as exc:
        await events._canonical_asset("P-1101A", None, _Scripted({}), {"user_id": "e", "role": "engineer"})
    assert exc.value.status_code == 404


def test_a_dispute_that_loses_the_claim_is_refused():
    from api.routers import governance

    sb = _Scripted({"quarantine_items": [dict(_PENDING)]}, claim_lost=True)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(governance.dispute_quarantine_item("i-2", _ADMIN, sb, {"reason": "x"}))
    assert exc.value.status_code == 409


def test_an_moc_approval_whose_graph_step_fails_stays_open_for_a_retry(monkeypatch):
    """Approved first, a graph failure left the old edge open and the retry refused as already approved."""
    from api.routers import governance

    async def broken(*_a, **_k):
        raise RuntimeError("neo4j unreachable")

    monkeypatch.setattr(governance, "_resolve_moc_conflict", broken)
    sb = _Scripted({"moc_items": [{"moc_id": "MOC-1", "status": "pending_approval", "conflict_id": "c-1"}]})
    with pytest.raises(RuntimeError):
        asyncio.run(governance.approve_moc_item("MOC-1", sb, None, _ADMIN, {}))
    assert not [p for t, op, p in sb.writes if t == "moc_items"]


def test_a_rejected_moc_cannot_be_approved():
    from api.routers import governance

    sb = _Scripted({"moc_items": [{"moc_id": "MOC-1", "status": "rejected", "conflict_id": None}]})
    with pytest.raises(HTTPException) as exc:
        asyncio.run(governance.approve_moc_item("MOC-1", sb, None, _ADMIN, {}))
    assert exc.value.status_code == 409 and sb.writes == []


@pytest.mark.parametrize("action, key", [
    ("document_supersede_requested", "moc_id"), ("document_superseded", "moc_created"), ("deviation_flag_resolved", "moc_id"),
])
def test_whoever_asked_for_a_change_cannot_approve_it(monkeypatch, action, key):
    from api.routers import governance

    async def effects(*_a, **_k):
        return None

    async def showcase(*_a, **_k):
        return True

    monkeypatch.setattr(governance, "_resolve_moc_conflict", effects)
    monkeypatch.setattr("api.services.tenant.is_showcase_row", showcase)

    class Db(_Scripted):
        """The audit log holds one request, by u-asker."""

        def execute(self):
            if self._table == "audit_log" and self._op == "select":
                wanted = {("action", action), ("performed_by", "u-asker"), (f"details->>{key}", "MOC-1")}
                return SimpleNamespace(data=[{"performed_by": "u-asker"}] if set(self._eqs) == wanted else [])
            return super().execute()

    def approve(user_id, role):
        sb = Db({"moc_items": [{"moc_id": "MOC-1", "status": "pending_approval", "conflict_id": None}]})
        out = asyncio.run(governance.approve_moc_item("MOC-1", sb, None, {"user_id": user_id, "role": role}, {}))
        return out["status"]

    with pytest.raises(HTTPException) as exc:
        approve("u-asker", "admin")
    assert exc.value.status_code == 403
    assert approve("u-other", "engineer") == "approved"
    assert approve("u-asker", "demo") == "approved"  # one shared login, on showcase records only


def test_a_second_resolve_of_an_administrative_conflict_is_refused():
    """A second resolve overwrote who resolved it and when, and logged a second resolution."""
    from api.routers import governance

    cid = "7c9e6679-7425-40de-944b-e07fc1f90ae7"
    sb = _Scripted({"knowledge_conflicts": [{"conflict_id": cid, "track": "administrative", "status": "resolved"}]})
    with pytest.raises(HTTPException) as exc:
        asyncio.run(governance.resolve_conflict(cid, _ADMIN, sb, {"note": "x"}))
    assert exc.value.status_code == 409 and sb.writes == []


def test_an_oversized_conflict_resolution_is_refused():
    from api.routers import governance

    with pytest.raises(HTTPException) as exc:
        asyncio.run(governance.resolve_conflict("c", _ADMIN, _Scripted({}), {"note": "x" * 5000}))
    assert exc.value.status_code == 422


def test_an_ocr_decision_another_reviewer_took_first_is_refused():
    """Release and reject each read the job held; a release racing a reject started extraction on a
    rejected scan."""
    from api.routers import documents

    held = {"job_id": "j-1", "document_id": "D", "pipeline_stage": "review_required", "review_pending": 1}
    sb = _Scripted({"extraction_jobs": [held]}, claim_lost=True)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(documents.reject_held_document("D", sb, None, _ADMIN))
    assert exc.value.status_code == 409
    with pytest.raises(HTTPException) as exc:
        asyncio.run(documents._claim_held(sb, held))
    assert exc.value.status_code == 409



# ---------------------------------------------------------------------------
# Round 3: elicitation and alias decisions
# ---------------------------------------------------------------------------

_FIELD = {"user_id": "u-fw", "role": "field_worker"}


class _Temporal:
    def __init__(self, result=None):
        self.result, self.started = result or {"item_id": "q-1", "status": "quarantined"}, []

    async def execute_workflow(self, *a, **k):
        self.started.append(a)
        return self.result

    async def start_workflow(self, *a, **k):
        self.started.append(a)

    def get_workflow_handle(self, _id):
        raise AssertionError("no prior submission in these tests")


def _interview(monkeypatch, session, result=None):
    from api.routers import elicitation

    async def found(*_a):
        return session

    monkeypatch.setattr(elicitation, "_session", found)
    return elicitation, _Temporal(result)


def test_answers_to_an_interview_with_no_questions_yet_are_refused(monkeypatch):
    """The session row exists before the model writes its questions; answers filed then had no question."""
    elicitation, temporal = _interview(monkeypatch, {"session_id": "s", "asset_id": "P-1", "status": "pending", "questions": []})
    body = elicitation.ElicitationResponseRequest(responses=[{"answer": "a"}])
    with pytest.raises(HTTPException) as exc:
        asyncio.run(elicitation.submit_responses("WO-1", body, _FIELD, None, temporal))
    assert exc.value.status_code == 409 and temporal.started == []


def test_an_answer_to_a_question_that_does_not_exist_is_refused(monkeypatch):
    elicitation, temporal = _interview(monkeypatch, {"session_id": "s", "asset_id": "P-1", "status": "questions_ready", "questions": ["q1"]})
    body = elicitation.ElicitationResponseRequest(responses=[{"answer": "a", "question_index": 3}])
    with pytest.raises(HTTPException) as exc:
        asyncio.run(elicitation.submit_responses("WO-1", body, _FIELD, None, temporal))
    assert exc.value.status_code == 422 and temporal.started == []


def test_a_second_submission_of_an_answered_interview_is_refused(monkeypatch):
    """Two submissions with different ids each read the interview open and each filed the answers;
    the store activity now claims the interview, and the loser is told."""
    session = {"session_id": "s", "asset_id": "P-1", "status": "questions_ready", "questions": ["q1"]}
    elicitation, temporal = _interview(monkeypatch, session, {"item_id": None, "status": "already_answered"})
    body = elicitation.ElicitationResponseRequest(responses=[{"answer": "a", "question_index": 0}])
    with pytest.raises(HTTPException) as exc:
        asyncio.run(elicitation.submit_responses("WO-1", body, _FIELD, None, temporal))
    assert exc.value.status_code == 409
    assert temporal.started[0][1]["session_id"] == "s"


def test_the_store_activity_files_nothing_when_the_claim_is_lost(monkeypatch):
    from workflows import elicitation_workflow

    sb = _Scripted({}, claim_lost=True)
    monkeypatch.setattr(elicitation_workflow, "_get_db", lambda: sb)
    out = asyncio.run(elicitation_workflow.store_elicitation_response(
        {"work_order_id": "WO-1", "responses": [], "session_id": "s"}))
    assert out["status"] == "already_answered"
    assert not [t for t, op, _ in sb.writes if t == "quarantine_items"]


def test_a_new_interview_cannot_replace_an_open_one(monkeypatch):
    from api.routers import elicitation

    async def ok(*_a, **_k):
        return None

    monkeypatch.setattr(elicitation.tenant, "guard_work_order", ok)
    body = elicitation.ElicitationTriggerRequest(work_order_id="WO-1", asset_id="P-1", failure_code="F1", equipment_class="PUMP")
    sb = _Scripted({"elicitation_sessions": [{"session_id": "s"}]})
    with pytest.raises(HTTPException) as exc:
        asyncio.run(elicitation.trigger_elicitation(body, sb, _Temporal(), _ADMIN))
    assert exc.value.status_code == 409


def test_an_alias_decided_by_someone_else_first_is_not_audited(monkeypatch):
    """Confirm read the alias open, a reject deleted it, and confirm still logged `asset_alias_confirmed`."""
    from api.routers import assets

    async def ok(*_a, **_k):
        return {}

    monkeypatch.setattr(assets, "scoped_asset", ok)
    monkeypatch.setattr(assets, "GraphService", lambda *_a: None)
    sb = _Scripted({"asset_alias_map": [{"alias": "P/101", "canonical_asset_id": "P-1", "confirmed": False}]}, claim_lost=True)
    for decide in (assets.confirm_asset_alias, assets.reject_asset_alias):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(decide("P-1", "P/101", None, sb, _ADMIN))
        assert exc.value.status_code == 409
    assert not [t for t, op, _ in sb.writes if t == "audit_log"]


# --- Round 4: work that stopped without a trace ---------------------------------------------------

def test_a_dead_interview_start_does_not_lock_the_work_order(monkeypatch):
    """Question generation that failed for good left the session `pending`, and every later attempt on
    the work order was told it already had an open interview."""
    from api.routers import elicitation

    async def ok(*_a, **_k):
        return None

    monkeypatch.setattr(elicitation.tenant, "guard_work_order", ok)
    body = elicitation.ElicitationTriggerRequest(work_order_id="WO-1", asset_id="P-1", failure_code="F1", equipment_class="PUMP")

    def trigger(session):
        """Whether the request got past the open-interview check."""
        sb = _Scripted({"elicitation_sessions": [session]})
        sb.filter = sb.gte = sb.is_ = sb.or_ = sb.in_ = sb.like = lambda *_a: sb
        sb.not_ = sb
        try:
            asyncio.run(elicitation.trigger_elicitation(body, sb, _Temporal(), _ADMIN))
        except HTTPException as exc:
            return exc.status_code != 409
        return True

    now = datetime.now(UTC)
    old, fresh = (now - timedelta(hours=1)).isoformat(), now.isoformat()
    assert trigger({"status": "pending", "created_at": old})
    assert not trigger({"status": "pending", "created_at": fresh})
    assert not trigger({"status": "questions_ready", "created_at": old})


def _transcribe(monkeypatch, transcript, retries):
    from api.services import whisper
    from workers import voice_transcription as voice

    sb = _Scripted({})
    sb.filter = lambda *_a: sb
    sb.vault = SimpleNamespace(download=lambda _p: b"audio")
    monkeypatch.setattr(voice, "_db", lambda: sb)
    monkeypatch.setattr(voice, "_run_ner", lambda _t: [])
    monkeypatch.setattr(whisper.WhisperService, "__init__", lambda self: None)
    monkeypatch.setattr(whisper.WhisperService, "transcribe", lambda self, *_a: transcript)
    task = voice.transcribe_voice_note
    task.push_request(retries=retries, called_directly=False, is_eager=True)
    try:
        sha = __import__("hashlib").sha256(b"audio").hexdigest()
        return task.run("WO-1", "p", sha, "u", "a.webm"), [p for t, op, p in sb.writes if t == "quarantine_items"]
    finally:
        task.pop_request()


_OUTAGE = {"text": "", "error": "503", "language": "unknown", "confidence": 0.0}


def test_a_voice_note_survives_a_transcription_outage(monkeypatch):
    """The technician was told "accepted"; one failed call to the provider then dropped the note."""
    from celery.exceptions import Retry

    from workers import voice_transcription as voice

    monkeypatch.setattr(voice.transcribe_voice_note, "retry", lambda **_k: Retry("later"))
    with pytest.raises(Retry):
        _transcribe(monkeypatch, _OUTAGE, retries=0)
    out, filed = _transcribe(monkeypatch, _OUTAGE, retries=len(voice._RETRY_WAITS_S))
    assert out["status"] == "failed"
    assert len(filed) == 1 and "not transcribed" in filed[0]["content"] and filed[0]["review_status"] == "pending"


def test_a_voice_note_is_filed_with_what_was_said(monkeypatch):
    out, filed = _transcribe(monkeypatch, {"text": "Seal weeps", "language": "en", "confidence": 0.9}, retries=0)
    assert out["status"] == "complete" and filed[0]["content"] == "Seal weeps"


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


async def test_a_confirmed_alias_is_not_registered_as_a_second_asset():
    from api.routers.assets import confirmed_alias_targets

    class Aliases:
        def table(self, _n):
            return self

        def __getattr__(self, _f):
            return lambda *_a, **_k: self

        def execute(self):
            return SimpleNamespace(data=[{"alias": "P-101", "canonical_asset_id": "EQ-101"}, {"alias": "EQ-7", "canonical_asset_id": "EQ-7"},
                                         {"alias": "P-1101A", "canonical_asset_id": "DEMO-P-1101A"}])

    assert await confirmed_alias_targets(Aliases(), ["P-101", "EQ-7"]) == {"P-101": "EQ-101"}
    assert await confirmed_alias_targets(Aliases(), []) == {}


def test_a_deviation_note_cannot_pose_as_a_stored_drawing():
    from api.models.event import DeviationFlagEvent
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        DeviationFlagEvent(asset_id="P-1", description="PID_TOPOLOGY_MANIFEST:DOC-1")
    assert DeviationFlagEvent(asset_id="P-1", description="Valve moved, see PID_TOPOLOGY_MANIFEST: in the list").description


def test_interview_prompts_name_the_documents_on_file(monkeypatch):
    """Both interviews read `name` off nodes that never carry one, so every prompt said nothing was known."""
    from api.services import corpus

    async def rows(_db, _ids, *_c):
        return [{"document_id": "D1", "file_name": "Seal bulletin.pdf"}, {"document_id": "D2", "file_name": "Shift log.txt"}]

    monkeypatch.setattr(corpus, "document_rows", rows)
    monkeypatch.setattr(corpus, "partition_test_artifacts", lambda _rows: {"D2"})
    found = [{"document_id": "D1", "verified": True}, {"document_id": "D2", "verified": True}, {"document_id": "GONE", "verified": False}]
    assert asyncio.run(corpus.interview_material(None, found)) == (["Seal bulletin.pdf"], [])


@pytest.mark.parametrize("expert, showcase", [("EMP-7", False), ("DEMO-EMP-7", True)])
def test_an_experts_interview_reads_only_the_documents_of_their_own_plant(monkeypatch, expert, showcase):
    """The query matched on equipment class alone: 24 of the 25 documents for a real expert were showcase ones."""
    from api.services.graph import GraphService
    from workers import offboarding

    class Db:
        def table(self, name):
            row = {"personnel_id": expert} if name == "offboarding_sessions" else {
                "id": "i", "session_id": "s", "equipment_family": "PUMP", "status": "pending"}
            self.execute = lambda: SimpleNamespace(data=row)
            return self

        def __getattr__(self, _name):
            return lambda *_a, **_k: self

    class Asked(Exception):
        pass

    async def documents(_self, **kwargs):
        raise Asked(kwargs)

    monkeypatch.setattr("api.cloud.connect", Db)
    monkeypatch.setattr(GraphService, "interview_documents", documents)
    with pytest.raises(Asked) as asked:
        asyncio.run(offboarding._generate("i"))
    assert asked.value.args[0] == {"equipment_class": "PUMP", "showcase": showcase}


def test_drift_is_flagged_inside_the_windows_that_pair_events():
    """Events are paired only within these windows, so a tolerance above them could never be passed."""
    from api.config import Settings

    fields = Settings.model_fields
    tolerance = fields["TIMESTAMP_DRIFT_TOLERANCE_MINUTES"].default
    assert tolerance < fields["LATE_ARRIVAL_WINDOW_MINUTES"].default and tolerance < fields["DEDUP_WINDOW_MINUTES"].default


def test_the_ingestion_worker_takes_a_few_files_at_a_time():
    from workers import temporal_worker

    assert "max_concurrent_activities=4" in open(temporal_worker.__file__).read()
