"""Security review, group AUTHORIZATION / EVENTS / SITE SCOPE (H2, H3, H7 route, M2, M6, M7, M8, M9,
M11/M12 voice upload, L11).

Service-free: routers are mounted on a bare FastAPI app with their store dependencies overridden by
in-memory fakes. No stack, no secrets, no network, nothing written to any store.
"""

import asyncio
import hashlib
import hmac
import io
import re
import time
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlencode

import pytest
from api import dependencies as deps
from api.config import Settings
from api.middleware.opa import action_for
from api.routers import (
    annotations as annotations_router,
)
from api.routers import (
    assets as assets_router,
)
from api.routers import (
    briefs as briefs_router,
)
from api.routers import (
    elicitation as elicitation_router,
)
from api.routers import (
    events as events_router,
)
from api.routers import (
    governance as governance_router,
)
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

ENGINEER = {"user_id": "eng-1", "role": "engineer", "site_id": "SITE_001", "email": "eng@x.test"}
FIELD = {"user_id": "fw-1", "role": "field_worker", "site_id": "SITE_001", "email": "fw@x.test"}
COMPLIANCE = {"user_id": "co-1", "role": "compliance", "site_id": "SITE_001"}
RELIABILITY = {"user_id": "rel-1", "role": "reliability", "site_id": "SITE_001"}
ADMIN = {"user_id": "adm-1", "role": "admin", "site_id": "SITE_001"}
OTHER_SITE_ENGINEER = {"user_id": "eng-2", "role": "engineer", "site_id": "SITE_002"}


# =============================================================================
# Fakes
# =============================================================================


class FakeQuery:
    """Chainable stand-in for the query builder; records every call."""

    def __init__(self, db: "FakeDb", table: str):
        self.db, self.table_name, self.ops = db, table, []

    @property
    def not_(self):
        """`query.not_.like(...)`: negation is a property in postgrest-py, so it must not be a call."""
        self.ops.append(("not_", (), {}))
        return self

    def __getattr__(self, name):
        def call(*args, **kwargs):
            self.ops.append((name, args, kwargs))
            return self

        return call

    def execute(self):
        self.db.calls.append((self.table_name, self.ops))
        verbs = {op[0] for op in self.ops}
        for verb in ("insert", "upsert", "update", "delete"):
            if verb in verbs:
                payload = next(op[1][0] for op in self.ops if op[0] == verb)
                self.db.writes.append((self.table_name, verb, payload))
        rows = self.db.rows.get(self.table_name, [])
        if "insert" in verbs and not rows:
            rows = [{"item_id": "q-1", "id": "ann-1"}]
        count = self.db.counts.get(self.table_name)
        return SimpleNamespace(data=rows, count=count)


class FakeStorageBucket:
    def __init__(self, db):
        self.db = db

    def upload(self, path, data, opts=None):
        self.db.uploads.append(path)


class FakeDb:
    def __init__(self, rows=None, counts=None):
        self.rows, self.counts = rows or {}, counts or {}
        self.calls, self.writes, self.uploads = [], [], []
        self.vault = FakeStorageBucket(self)

    def table(self, name):
        return FakeQuery(self, name)

    def inserted(self, table):
        return [p for t, v, p in self.writes if t == table and v == "insert"]

    def filters(self, table, column):
        """Every `.eq(column, value)` applied to `table` across the recorded queries."""
        out = []
        for t, ops in self.calls:
            if t == table:
                out += [op[1][1] for op in ops if op[0] == "eq" and op[1][0] == column]
        return out


def _client(router, prefix, user, db=None, settings=None, extra=None):
    app = FastAPI()
    app.include_router(router, prefix=prefix)
    app.dependency_overrides[deps.get_current_user] = lambda: user
    app.dependency_overrides[deps.get_db] = lambda: db
    for dep in (deps.get_redis, deps.get_neo4j_driver, deps.get_qdrant_client, deps.get_es_client):
        app.dependency_overrides[dep] = lambda: None
    if settings is not None:
        app.dependency_overrides[deps.get_settings] = lambda: settings
    for dep, value in (extra or {}).items():
        app.dependency_overrides[dep] = value
    return TestClient(app, raise_server_exceptions=True)


# =============================================================================
# H2: ingest routes are not callable by every role
# =============================================================================

INGEST_PATHS = [
    "/events/work-order",
    "/events/ptw",
    "/events/shift-handover",
    "/events/alarm",
    "/events/tag-out",
    "/events/inspection-complete",
]


@pytest.mark.parametrize("path", INGEST_PATHS)
def test_ingest_routes_map_to_ingest_event(path):
    assert action_for("POST", path) == "ingest_event"


@pytest.mark.parametrize(
    "path",
    [
        "/events/deviation-flag",
        "/events/deviation-flag/abc/resolve",
        "/events/plant-state",
        "/events/some-event-id/ack",
    ],
)
def test_field_worker_event_flows_stay_on_write_api(path):
    # Field workers must still flag deviations and acknowledge briefs.
    assert action_for("POST", path) == "write_api"


def test_ingest_gate_never_applies_to_cors_preflight():
    assert action_for("OPTIONS", "/events/work-order") is None


@pytest.mark.parametrize("path", INGEST_PATHS)
@pytest.mark.parametrize("user", [FIELD, COMPLIANCE], ids=["field_worker", "compliance"])
def test_router_refuses_ingest_for_non_staff(path, user):
    """Defence in depth behind OPA: the handler's own role guard holds even if OPA is bypassed."""
    client = _client(events_router.router, "/events", user, FakeDb())
    assert client.post(path, json={}).status_code == 403


def _work_order(site="SITE_001"):
    return {
        "source_system": "SAP_PM", "site_id": site, "work_order_id": "WO-1", "asset_id": "EQ-101",
        "failure_code": "SEAL", "description": "leak",
    }


def test_engineer_cannot_report_for_another_site():
    client = _client(events_router.router, "/events", ENGINEER, FakeDb())
    assert client.post("/events/work-order", json=_work_order("SITE_002")).status_code == 403


def test_engineer_cannot_set_another_sites_plant_state():
    client = _client(events_router.router, "/events", ENGINEER, FakeDb())
    r = client.post("/events/plant-state", json={"site_id": "SITE_002", "state": "emergency"})
    assert r.status_code == 403


def test_plant_state_is_admin_only_even_for_the_engineers_own_site():
    """Owner decision 2026-11-30: the state pauses briefs site-wide, so only admin sets it
    (the UI already showed the control to admin and demo only)."""
    client = _client(events_router.router, "/events", ENGINEER, FakeDb())
    r = client.post("/events/plant-state", json={"site_id": "SITE_001", "state": "shutdown"})
    assert r.status_code == 403


def test_an_unknown_plant_state_is_refused_before_it_is_stored():
    """A typo stored as the state read as unknown everywhere and suppressed nothing."""
    db = FakeDb()
    client = _client(events_router.router, "/events", ADMIN, db)
    assert client.post("/events/plant-state", json={"site_id": "SITE_001", "state": "outage"}).status_code == 422
    assert db.writes == []


REGO = Path(__file__).resolve().parents[1] / "infra" / "policies" / "kairos.rego"


@pytest.mark.skipif(not REGO.exists(), reason="infra/ is not mounted in this container")
def test_rego_grants_ingest_event_to_staff_only_and_marks_it_sensitive():
    text = REGO.read_text()

    def role_actions(role):
        line = next(ln for ln in text.splitlines() if ln.strip().startswith(f'"{role}":'))
        return set(re.findall(r'"([a-z_*]+)"', line.split(":", 1)[1]))

    for allowed in ("engineer", "reliability", "admin"):
        assert "ingest_event" in role_actions(allowed) or role_actions(allowed) == {"*"}
    for denied in ("field_worker", "compliance"):
        assert "ingest_event" not in role_actions(denied)
    # Without this the catch-all `write_api` rule would hand the action to every role.
    sensitive = text[text.index("_sensitive_actions :="):]
    assert '"ingest_event"' in sensitive[: sensitive.index("}")]


@pytest.mark.skipif(not REGO.exists(), reason="infra/ is not mounted in this container")
def test_compliance_reads_source_documents_but_never_ingests_or_exports():
    """Owner decision 2026-11-30: the auditor opens the file behind a finding or a cited answer
    (its "Open in vault" buttons answered 403). Reading is all it gets: ingest, supersede, topology
    verify and the redacted export (a POST that audits and may call NER) stay on ingest_document."""
    text = REGO.read_text()
    line = next(ln for ln in text.splitlines() if ln.strip().startswith('"compliance":'))
    granted = set(re.findall(r'"([a-z_*]+)"', line.split(":", 1)[1]))
    assert "read_documents" in granted
    assert "ingest_document" not in granted and "write_api" not in granted
    assert action_for("GET", "/documents/DOC-1/artifact-url") == "read_documents"
    assert action_for("GET", "/documents/") == "read_documents"
    assert action_for("POST", "/documents/DOC-1/redacted") == "ingest_document"
    assert action_for("POST", "/documents/DOC-1/topology/verify") == "ingest_document"


@pytest.mark.skipif(not REGO.exists(), reason="infra/ is not mounted in this container")
def test_the_paid_rca_run_is_staff_only_like_the_rca_page():
    """`field_worker` and `compliance` could POST /search/rca-pack through the
    catch-all although the UI keeps both off /rca. Each run is a paid multi-call investigation."""
    text = REGO.read_text()

    def role_actions(role):
        line = next(ln for ln in text.splitlines() if ln.strip().startswith(f'"{role}":'))
        return set(re.findall(r'"([a-z_*]+)"', line.split(":", 1)[1]))

    for allowed in ("engineer", "reliability", "demo"):
        assert "rca_pack" in role_actions(allowed), allowed
    for denied in ("field_worker", "compliance"):
        assert "rca_pack" not in role_actions(denied), denied
    sensitive = text[text.index("_sensitive_actions :="):]
    assert '"rca_pack"' in sensitive[: sensitive.index("}")]
    assert action_for("POST", "/search/rca-pack") == "rca_pack"


# =============================================================================
# H3: inspection evidence
# =============================================================================


class FakeBus:
    def __init__(self, *_a, **_k):
        pass

    async def is_duplicate(self, *_a, **_k):
        return False

    async def mark_seen(self, *_a, **_k):
        return None

    async def publish(self, *_a, **_k):
        return "1-0"

    async def correlate_events(self, *_a, **_k):
        return None


class FakeGraph:
    edges: list = []

    def __init__(self, *_a, **_k):
        pass

    async def merge_event_node(self, **_k):
        return None

    async def merge_document_node(self, *_a, **_k):
        return None

    async def create_knowledge_edge(self, **kwargs):
        FakeGraph.edges.append(kwargs)
        return {"edge_id": "e-1"}


def _inspection(**over):
    body = {
        "source_system": "app", "site_id": "SITE_001", "asset_id": "EQ-101", "inspection_type": "visual",
        "result": "passed", "document_id": "DOC-1",
    }
    body.update(over)
    return body


@pytest.fixture
def inspection_env(monkeypatch):
    async def canonical(asset_id, *_a, **_k):
        return asset_id

    monkeypatch.setattr(events_router, "_canonical_asset", canonical)
    monkeypatch.setattr(events_router, "EventBusService", FakeBus)
    monkeypatch.setattr("api.services.graph.GraphService", FakeGraph)
    FakeGraph.edges = []


def test_inspection_document_must_exist_in_the_vault(inspection_env):
    db = FakeDb(rows={"documents": []})
    client = _client(events_router.router, "/events", ENGINEER, db)
    assert client.post("/events/inspection-complete", json=_inspection()).status_code == 422
    assert not db.inserted("operational_events") and not FakeGraph.edges


def test_inspection_document_must_be_an_inspection_report(inspection_env):
    db = FakeDb(rows={"documents": [{"document_id": "DOC-1", "document_type": "procedure"}]})
    client = _client(events_router.router, "/events", ENGINEER, db)
    assert client.post("/events/inspection-complete", json=_inspection()).status_code == 422
    assert not FakeGraph.edges


def test_caller_cannot_raise_the_evidence_edge_confidence(inspection_env):
    db = FakeDb(rows={"documents": [{"document_id": "DOC-1", "document_type": "inspection_report"}]})
    client = _client(events_router.router, "/events", ENGINEER, db)
    assert client.post("/events/inspection-complete", json=_inspection(confidence=1.0)).status_code == 202
    assert FakeGraph.edges[-1]["confidence"] == events_router.INSPECTION_EVIDENCE_CONFIDENCE
    # lowering is still honoured, and below 0.7 the finding goes to quarantine under the real actor
    r = client.post("/events/inspection-complete", json=_inspection(confidence=0.5, event_id="ev-2"))
    assert r.status_code == 202 and FakeGraph.edges[-1]["confidence"] == 0.5
    assert db.inserted("quarantine_items")[0]["submitted_by"] == "eng-1"


# =============================================================================
# M6: actor comes from the token
# =============================================================================


def _ack_db(**tables):
    rows = {"operational_events": [{"event_id": "ev-1", "site_id": "SITE_001"}], "briefs": [{"brief_id": "b-1"}]}
    return FakeDb(rows={**rows, **tables})


def test_ack_records_the_token_user_not_the_body():
    db = _ack_db()
    client = _client(events_router.router, "/events", FIELD, db)
    body = {"user_id": "someone-else", "role": "admin", "signature": "forged", "notes": "n"}
    assert client.post("/events/ev-1/ack", json=body).json()["user_id"] == "fw-1"
    row = db.inserted("audit_log")[0]
    assert row["performed_by"] == "fw-1"
    assert row["details"]["role"] == "field_worker"
    assert row["details"]["signature"] != "forged" and row["details"]["signature_alg"] == "HMAC-SHA256"


def test_ack_of_an_unknown_or_other_site_event_is_a_404_and_writes_nothing():
    for events in ([], [{"event_id": "ev-1", "site_id": "SITE_002"}]):
        db = _ack_db(operational_events=events)
        client = _client(events_router.router, "/events", FIELD, db)
        assert client.post("/events/ev-1/ack", json={}).status_code == 404
        assert db.inserted("audit_log") == []


def test_ack_by_a_non_recipient_is_refused_but_staff_may_ack():
    db = _ack_db(briefs=[])
    assert _client(events_router.router, "/events", FIELD, db).post("/events/ev-1/ack", json={}).status_code == 403
    assert db.inserted("audit_log") == []
    db = _ack_db(briefs=[])
    assert _client(events_router.router, "/events", ENGINEER, db).post("/events/ev-1/ack", json={}).status_code == 200
    assert len(db.inserted("audit_log")) == 1


def test_a_repeated_ack_is_idempotent_and_writes_no_second_row():
    db = _ack_db(audit_log=[{"id": 1}])  # the first acknowledgement already exists
    out = _client(events_router.router, "/events", FIELD, db).post("/events/ev-1/ack", json={}).json()
    assert out["repeat"] is True and out["user_id"] == "fw-1"
    assert db.inserted("audit_log") == []


def test_deviation_flag_reporter_is_the_token_user(monkeypatch):
    async def canonical(asset_id, *_a, **_k):
        return asset_id

    monkeypatch.setattr(events_router, "_canonical_asset", canonical)
    monkeypatch.setattr(events_router, "EventBusService", FakeBus)
    db = FakeDb(rows={"briefs": []})
    client = _client(events_router.router, "/events", FIELD, db)
    r = client.post("/events/deviation-flag", json={"asset_id": "EQ-1", "description": "d", "reported_by": "boss"})
    assert r.status_code == 202
    assert db.inserted("quarantine_items")[0]["submitted_by"] == "fw-1"
    assert db.inserted("audit_log")[0]["performed_by"] == "fw-1"


def _deliver(open_flag):
    from api.models.brief import Brief
    from api.services.brief_engine import BriefEngine

    engine = BriefEngine.__new__(BriefEngine)
    engine.db = FakeDb(rows={"briefs": [], "quarantine_items": [{"item_id": "q-1"}] if open_flag else []})
    engine.settings = SimpleNamespace(KAIROS_PHASE=2)  # stores the brief, skips the Redis push
    brief = Brief(brief_id="b-1", trigger_event_id="e", trigger_event_type="work_order_created", asset_id="EQ-1",
                  recipient_user_id="fw-1", priority="normal", headline="h", body="b", confidence=0.8)
    asyncio.run(engine.deliver(brief, None))
    return engine.db


def test_a_brief_assembled_while_a_deviation_flag_is_open_is_held():
    # The flag froze the briefs already out; one assembled afterwards used to go straight to the inbox.
    assert _deliver(open_flag=True).inserted("briefs")[0]["delivery_frozen"] is True
    assert "delivery_frozen" not in _deliver(open_flag=False).inserted("briefs")[0]


def test_only_a_pending_flag_a_person_raised_holds_briefs():
    from api.services.brief_facts import raised_deviation_open
    from api.services.tenant import PIPELINE_SUBMITTER

    db = FakeDb(rows={"quarantine_items": []})
    raised_deviation_open(db, {"asset_id": "EQ-1"})
    ops = db.calls[0][1]
    assert ("eq", ("asset_id", "EQ-1"), {}) in ops
    assert ("eq", ("review_status", "pending"), {}) in ops
    assert ("eq", ("input_type", "deviation_flag"), {}) in ops
    assert ("neq", ("submitted_by", PIPELINE_SUBMITTER), {}) in ops


@pytest.mark.parametrize(("still_held", "released"), [(True, False), (False, True)])
def test_resolving_a_flag_releases_briefs_only_when_no_other_flag_holds_them(monkeypatch, still_held, released):
    monkeypatch.setattr(events_router, "raised_deviation_open", lambda *_a: still_held)
    monkeypatch.setattr(events_router, "briefs_about", lambda *_a: [{"brief_id": "b-1", "asset_id": "EQ-1", "delivery_frozen": True}])
    item = "6f1c1f9e-1b7a-4c51-9d1e-2b5d8e6a7c10"
    db = FakeDb(rows={"quarantine_items": [{"item_id": item, "review_status": "pending", "asset_id": "EQ-1",
                                                   "content": "c"}], "briefs": []})
    r = _client(events_router.router, "/events", ENGINEER, db).post(
        f"/events/deviation-flag/{item}/resolve", json={"resolution": "disputed"})
    assert r.status_code == 200
    assert any(t == "briefs" and v == "update" for t, v, _ in db.writes) is released


def test_tag_out_audit_actor_is_the_token_user(monkeypatch):
    async def canonical(asset_id, *_a, **_k):
        return asset_id

    monkeypatch.setattr(events_router, "_canonical_asset", canonical)
    monkeypatch.setattr(events_router, "EventBusService", FakeBus)
    monkeypatch.setattr("api.services.graph.GraphService", FakeGraph)
    monkeypatch.setattr(events_router.assemble_brief, "apply_async", lambda **_k: SimpleNamespace(id="t-1"))
    db = FakeDb()
    client = _client(events_router.router, "/events", ENGINEER, db)
    body = {"source_system": "app", "site_id": "SITE_001", "asset_id": "EQ-1", "tag_out_reason": "r",
            "performed_by": "forged-name"}
    assert client.post("/events/tag-out", json=body).status_code == 202
    audit = db.inserted("audit_log")[0]
    assert audit["performed_by"] == "eng-1"
    assert audit["details"]["reported_performed_by"] == "forged-name"


def test_elicitation_responses_submitter_is_the_token_user():
    class Temporal:
        async def execute_workflow(self, name, args, **_k):
            self.args = args
            return {"item_id": "i-1"}

    temporal = Temporal()
    db = FakeDb(rows={"elicitation_sessions": [_SESSION], "assets": [_SITE_1_ASSET]})
    client = _client(
        elicitation_router.router, "/elicitation", FIELD, db, extra={deps.get_temporal_client: lambda: temporal}
    )
    r = client.post("/elicitation/WO-1/responses", json={"responses": [{"answer": "a"}], "submitted_by": "boss"})
    assert r.status_code == 200 and temporal.args["submitted_by"] == "fw-1"


_SESSION = {"session_id": "s-1", "work_order_id": "WO-1", "asset_id": "EQ-1", "questions": ["q"],
            "status": "questions_ready", "created_at": "2026-12-01T00:00:00Z"}
_SITE_1_ASSET = {"asset_id": "EQ-1", "site_id": "SITE_001"}


class _Temporal:
    """Records starts; `prior` is what an earlier submission with the same id returned."""

    def __init__(self, prior=None):
        self.started, self.prior = [], prior

    async def execute_workflow(self, name, args, **kw):
        self.started.append(kw["id"])
        return {"item_id": "i-1", "status": "quarantined"}

    def get_workflow_handle(self, workflow_id):
        prior = self.prior

        class Handle:
            async def result(self):
                if prior is None:
                    from temporalio.service import RPCError, RPCStatusCode
                    raise RPCError("not found", RPCStatusCode.NOT_FOUND, b"")
                return prior

        return Handle()


def _elicitation(user, rows, temporal=None):
    temporal = temporal or _Temporal()
    client = _client(elicitation_router.router, "/elicitation", user, FakeDb(rows=rows),
                     extra={deps.get_temporal_client: lambda: temporal})
    return client, temporal


def test_answers_need_an_interview_and_are_taken_once():
    # No session: nothing to answer, and the row would have been filed with no asset (read as real).
    client, temporal = _elicitation(FIELD, {"elicitation_sessions": []})
    assert client.post("/elicitation/WO-1/responses", json={"responses": [{"answer": "a"}]}).status_code == 404
    done = {**_SESSION, "status": "completed"}
    client, temporal = _elicitation(FIELD, {"elicitation_sessions": [done], "assets": [_SITE_1_ASSET]})
    assert client.post("/elicitation/WO-1/responses", json={"responses": [{"answer": "a"}]}).status_code == 409
    assert temporal.started == []


def test_a_replayed_submission_returns_the_first_result_instead_of_filing_again():
    prior = {"item_id": "i-first", "status": "quarantined"}
    done = {**_SESSION, "status": "completed"}  # the first submission already completed the session
    client, temporal = _elicitation(FIELD, {"elicitation_sessions": [done], "assets": [_SITE_1_ASSET]},
                                    _Temporal(prior=prior))
    body = {"responses": [{"answer": "a"}], "submission_id": "abcd1234-ef"}
    r = client.post("/elicitation/WO-1/responses", json=body)
    assert r.status_code == 200 and r.json() == prior and temporal.started == []
    # A fresh submission names its id in the workflow id, so a later replay finds it.
    client, temporal = _elicitation(FIELD, {"elicitation_sessions": [_SESSION], "assets": [_SITE_1_ASSET]})
    assert client.post("/elicitation/WO-1/responses", json=body).status_code == 200
    assert temporal.started == ["elicitation-store-WO-1-abcd1234-ef"]


def test_an_interview_on_another_site_is_not_found():
    rows = {"elicitation_sessions": [_SESSION], "assets": [_SITE_1_ASSET]}
    client, temporal = _elicitation(OTHER_SITE_ENGINEER, rows)
    assert client.get("/elicitation/WO-1/questions").status_code == 404
    assert client.post("/elicitation/WO-1/responses", json={"responses": [{"answer": "a"}]}).status_code == 404
    assert temporal.started == []
    client, _ = _elicitation(FIELD, rows)
    assert client.get("/elicitation/WO-1/questions").json()["status"] == "questions_ready"


# =============================================================================
# M7: validation corpus and override flooding
# =============================================================================

ANNOTATION = {"document_id": "DOC-1", "entity_text": "HE-302", "entity_type": "ASSET_TAG", "is_correct": True}


@pytest.mark.parametrize(("user", "inserted"), [(FIELD, False), (ENGINEER, False), (RELIABILITY, True), (ADMIN, True)])
def test_only_reliability_and_admin_feed_the_validation_corpus(user, inserted):
    db = FakeDb()
    client = _client(annotations_router.router, "/annotations", user, db)
    assert client.post("/annotations/", json=ANNOTATION).status_code == 201
    assert bool(db.inserted("validation_corpus")) is inserted
    assert db.inserted("ner_annotations"), "the correction itself is still recorded for every role"


@pytest.fixture
def overrides(monkeypatch):
    from api.services.circuit_breaker import CircuitBreakerService

    calls = []

    async def record(self, asset_class, document_id, override_type):
        calls.append((asset_class, document_id))

    monkeypatch.setattr(CircuitBreakerService, "record_override", record)
    return calls


def test_a_users_repeat_correction_on_one_document_records_one_override(overrides):
    wrong = {**ANNOTATION, "is_correct": False}
    db = FakeDb(rows={"quarantine_items": []})
    client = _client(annotations_router.router, "/annotations", FIELD, db)
    assert client.post("/annotations/", json=wrong).status_code == 201
    assert len(overrides) == 1

    # the same user has now corrected that document before
    db.rows["ner_annotations"] = [{"id": "a", "entity_text": "HE-302"}]
    assert client.post("/annotations/", json=wrong).status_code == 201
    assert len(overrides) == 1


def test_corrections_are_rate_limited_per_user(overrides):
    db = FakeDb(counts={"ner_annotations": annotations_router._ANNOTATIONS_PER_HOUR})
    client = _client(annotations_router.router, "/annotations", FIELD, db)
    assert client.post("/annotations/", json={**ANNOTATION, "is_correct": False}).status_code == 429
    assert not overrides and not db.inserted("ner_annotations")


# =============================================================================
# M8: site boundary
# =============================================================================


class FakeAssetGraph:
    def __init__(self, nodes):
        self.nodes = nodes

    async def get_asset(self, asset_id):
        return self.nodes.get(asset_id)


async def test_scoped_asset_hides_other_sites_behind_a_404():
    graph = FakeAssetGraph({"EQ-1": {"asset_id": "EQ-1", "site_id": "SITE_001"}})
    assert (await assets_router.scoped_asset(graph, "EQ-1", ENGINEER))["asset_id"] == "EQ-1"
    assert (await assets_router.scoped_asset(graph, "EQ-1", ADMIN))["asset_id"] == "EQ-1"
    for user in (OTHER_SITE_ENGINEER, ENGINEER):
        target = "EQ-9" if user is ENGINEER else "EQ-1"
        with pytest.raises(HTTPException) as exc:
            await assets_router.scoped_asset(graph, target, user)
        assert exc.value.status_code == 404


async def test_scoped_asset_fails_closed_for_an_account_with_no_site():
    graph = FakeAssetGraph({"EQ-1": {"asset_id": "EQ-1", "site_id": ""}})
    with pytest.raises(HTTPException) as exc:
        await assets_router.scoped_asset(graph, "EQ-1", {"user_id": "u", "role": "engineer", "site_id": ""})
    assert exc.value.status_code == 403


def test_single_asset_create_is_create_only_and_site_scoped():
    source = Path(assets_router.__file__).read_text()
    single = source[source.index('summary="Register a new canonical asset"'):]
    single = single[: single.index("async def _issue_counts")]
    assert ".upsert(" not in single and ".insert(db_row)" in single

    payload = {"tag_number": "T", "name": "n", "equipment_class": "PUMP", "criticality": "critical",
               "site_id": "SITE_002", "facility_id": "F", "confirmed_by_user_id": "x"}
    client = _client(assets_router.router, "/assets", ENGINEER, FakeDb())
    assert client.post("/assets/", json=payload).status_code == 403


def test_events_reads_are_site_scoped():
    db = FakeDb(rows={"operational_events": [{"event_id": "e", "site_id": "SITE_002", "payload": {}}]})
    client = _client(events_router.router, "/events", ENGINEER, db)
    assert client.get("/events/").status_code == 200
    assert db.filters("operational_events", "site_id") == ["SITE_001"]
    assert client.get("/events/e").status_code == 404  # that event belongs to SITE_002

    admin_db = FakeDb(rows={"operational_events": [{"event_id": "e", "site_id": "SITE_002", "payload": {}}]})
    assert _client(events_router.router, "/events", ADMIN, admin_db).get("/events/e").status_code == 200


def test_audit_pack_query_is_site_filtered():
    from api.routers import compliance

    assert "$site_id IS NULL OR a.site_id = $site_id" in compliance._AUDIT_CYPHER


# =============================================================================
# M9: off-boarding
# =============================================================================

SESSION_ID = "6a3acd01-a8c3-4fe5-a43e-923fedf4611c"


def _offboarding_db(personnel_id="expert-1"):
    row = {"id": SESSION_ID, "personnel_id": personnel_id, "personnel_email": "expert@x.test",
           "total_sessions": 2, "status": "scheduled"}
    return FakeDb(rows={"offboarding_sessions": [row], "offboarding_session_items": []})


class _MaybeSingle(FakeQuery):
    """`.maybe_single()` yields one row, not a list."""

    def execute(self):
        res = super().execute()
        if any(op[0] == "maybe_single" for op in self.ops):
            res.data = res.data[0] if res.data else None
        return res


class OffboardingDb(FakeDb):
    def table(self, name):
        return _MaybeSingle(self, name)


def _off_client(user, personnel_id="expert-1"):
    base = _offboarding_db(personnel_id)
    db = OffboardingDb(rows=base.rows, counts={"offboarding_session_items": 0})
    return _client(elicitation_router.router, "/elicitation", user, db), db


def test_offboarding_list_hides_other_peoples_programmes():
    client, _ = _off_client(FIELD)
    assert client.get("/elicitation/offboarding").json()["total"] == 0
    staff, _ = _off_client(ENGINEER)
    assert staff.get("/elicitation/offboarding").json()["total"] == 1
    subject, _ = _off_client({"user_id": "expert-1", "role": "field_worker", "site_id": "SITE_001"})
    assert subject.get("/elicitation/offboarding").json()["total"] == 1


@pytest.mark.parametrize("suffix", ["", "/questions"])
def test_offboarding_detail_and_questions_need_staff_or_the_subject(suffix):
    url = f"/elicitation/offboarding/{SESSION_ID}{suffix}"
    assert _off_client(FIELD)[0].get(url).status_code == 403
    assert _off_client(COMPLIANCE)[0].get(url).status_code == 403
    assert _off_client(ENGINEER)[0].get(url).status_code != 403
    by_email = {"user_id": "u-9", "role": "field_worker", "site_id": "SITE_001", "email": "EXPERT@x.test"}
    assert _off_client(by_email)[0].get(url).status_code != 403


def test_only_staff_or_the_subject_can_complete_a_programme_item():
    body = {"item_id": "item-1", "responses": []}
    url = f"/elicitation/offboarding/{SESSION_ID}/responses"
    client, db = _off_client(FIELD)
    assert client.post(url, json=body).status_code == 403
    assert not db.inserted("quarantine_items") and not any(v == "update" for _, v, _ in db.writes)


def test_offboarding_response_submitter_is_the_token_user():
    subject = {"user_id": "expert-1", "role": "field_worker", "site_id": "SITE_001"}
    client, db = _off_client(subject)
    db.rows["offboarding_session_items"] = [{"id": "item-1", "session_number": 1, "equipment_family": "PUMP",
                                             "questions": [], "status": "questions_ready"}]
    db.counts["offboarding_session_items"] = 1  # one session still to go
    r = client.post(f"/elicitation/offboarding/{SESSION_ID}/responses",
                    json={"item_id": "item-1", "responses": [], "submitted_by": "boss"})
    assert r.status_code == 200
    assert db.inserted("quarantine_items")[0]["submitted_by"] == "expert-1"
    # The first answered session moves the programme out of "scheduled".
    assert ("offboarding_sessions", "update", {"status": "in_progress"}) in db.writes


@pytest.mark.parametrize(("item_status", "detail"), [("completed", "already been answered"), ("pending", "not ready")])
def test_an_offboarding_session_takes_answers_once_and_only_when_ready(item_status, detail):
    client, db = _off_client(ENGINEER)
    db.rows["offboarding_session_items"] = [{"id": "item-1", "session_number": 1, "equipment_family": "PUMP",
                                             "questions": ["q"], "status": item_status}]
    r = client.post(f"/elicitation/offboarding/{SESSION_ID}/responses",
                    json={"item_id": "item-1", "responses": [{"question_index": 0, "answer": "a"}]})
    assert r.status_code == 409 and detail in r.json()["detail"]
    assert not db.inserted("quarantine_items")


def test_offboarding_answers_are_bounded_and_match_the_questions():
    client, db = _off_client(ENGINEER)
    db.rows["offboarding_session_items"] = [{"id": "item-1", "session_number": 1, "equipment_family": "PUMP",
                                             "questions": ["q"], "status": "questions_ready"}]
    url = f"/elicitation/offboarding/{SESSION_ID}/responses"
    assert client.post(url, json={"item_id": "item-1", "responses": [{"question_index": 3, "answer": "a"}]}).status_code == 422
    assert client.post(url, json={"item_id": "item-1", "responses": [{"question_index": 0, "answer": "x" * 4001}]}).status_code == 422
    assert client.post(url, json={"item_id": "item-1", "responses": [{"question_index": 0, "answer": "a"}] * 21}).status_code == 422
    assert not db.inserted("quarantine_items")


def test_offboarding_list_counts_completed_sessions_in_one_query():
    client, db = _off_client(ENGINEER)
    db.rows["offboarding_session_items"] = [{"session_id": SESSION_ID}, {"session_id": SESSION_ID}]
    body = client.get("/elicitation/offboarding").json()
    assert body["items"][0]["sessions_completed"] == 2 and body["items"][0]["completion_pct"] == 100
    assert sum(1 for t, _ in db.calls if t == "offboarding_session_items") == 1


def test_offboarding_programme_needs_a_future_retirement_date():
    from datetime import date

    client, db = _off_client(ENGINEER)
    body = {"personnel_id": "P-1", "personnel_email": "p@x.test", "retirement_date": "2020-01-01"}
    assert client.post("/elicitation/offboarding", json=body).status_code == 422
    assert client.post("/elicitation/offboarding", json={**body, "retirement_date": "2999-01-01", "session_interval_days": 0}).status_code == 422
    assert not db.writes
    assert elicitation_router.OffboardingCreateRequest(**{**body, "retirement_date": "2999-01-01"}).retirement_date == date(2999, 1, 1)


def test_offboarding_sessions_all_land_before_retirement():
    from datetime import UTC, date, datetime

    start = datetime(2026, 12, 1, tzinfo=UTC)
    plenty = elicitation_router._session_dates(start, date(2027, 12, 1), 6, 12)
    assert [d.day for d in plenty[:2]] == [1, 13] and len(plenty) == 6
    squeezed = elicitation_router._session_dates(start, date(2026, 12, 21), 6, 12)
    assert len(squeezed) == 6 and squeezed[-1].date() < date(2026, 12, 21)
    short = elicitation_router._session_dates(start, date(2026, 12, 4), 6, 12)
    assert [d.day for d in short] == [1, 2, 3]


# =============================================================================
# M11 / M12: voice upload size and storage path
# =============================================================================


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("note.wav", "note.wav"),
        ("../../etc/passwd", "passwd"),
        ("..\\..\\win.ini", "win.ini"),
        ("a b/c d.mp3", "c_d.mp3"),
        ("..", "fallback"),
        ("", "fallback"),
        (None, "fallback"),
        (".hidden", "hidden"),
        ("naïve$%.wav", "na_ve__.wav"),
    ],
)
def test_safe_segment(raw, expected):
    assert elicitation_router._safe_segment(raw, "fallback") == expected


def _voice_client(monkeypatch, max_mb=1, user=FIELD):
    monkeypatch.setattr(elicitation_router, "get_settings", lambda: Settings(MAX_UPLOAD_MB=max_mb))
    queued = []
    monkeypatch.setattr(
        "workers.voice_transcription.transcribe_voice_note.delay",
        lambda **kw: queued.append(kw) or SimpleNamespace(id="t-1"),
    )
    db = FakeDb(rows={"quarantine_items": [], "operational_events": [{"asset_id": "EQ-1"}], "assets": [_SITE_1_ASSET]})
    return _client(elicitation_router.router, "/elicitation", user, db), db, queued


def test_voice_upload_over_the_limit_is_rejected_before_storage(monkeypatch):
    client, db, queued = _voice_client(monkeypatch, max_mb=1)
    big = io.BytesIO(b"\0" * (2 * 1024 * 1024))
    r = client.post("/elicitation/WO-1/voice", files={"file": ("a.wav", big, "audio/wav")})
    assert r.status_code == 413
    assert not db.uploads and not queued


def test_voice_upload_path_is_sanitised_and_submitter_is_the_token_user(monkeypatch):
    client, db, queued = _voice_client(monkeypatch)
    r = client.post(
        "/elicitation/WO-1/voice",
        data={"submitted_by": "boss"},
        files={"file": ("../../other-bucket/x y.wav", io.BytesIO(b"abc"), "audio/wav")},
    )
    assert r.status_code == 202
    sha8 = hashlib.sha256(b"abc").hexdigest()[:8]
    assert db.uploads == [f"voice_notes/WO-1/{sha8}_x_y.wav"]
    assert queued[0]["submitted_by"] == "fw-1" and queued[0]["filename"] == "x_y.wav"
    # A repeat is judged per tag, or a note sent again with a corrected tag was dropped and stayed under the wrong one.
    assert db.filters("quarantine_items", "work_order_id") == ["WO-1"]


def test_a_voice_note_carries_when_it_was_recorded_and_never_a_time_ahead_of_ours(monkeypatch):
    client, _db, queued = _voice_client(monkeypatch)

    def recorded(audio, **data):
        assert client.post("/elicitation/WO-1/voice", data=data, files={"file": ("a.wav", io.BytesIO(audio), "audio/wav")}).status_code == 202
        return queued[-1]["recorded_at"]

    assert recorded(b"1", recorded_at="2026-01-02T09:00:00+05:30") == "2026-01-02T03:30:00+00:00"
    assert recorded(b"2", recorded_at="2999-01-01T00:00:00Z") < "2999"
    assert recorded(b"3") is None
    assert recorded(b"4", recorded_at="0001-01-01T00:00:00+14:00") is None  # not a time in UTC: a 500 before


def test_a_voice_note_sent_straight_to_storage_is_filed_like_an_attached_one(monkeypatch):
    client, db, queued = _voice_client(monkeypatch)
    held = []
    bucket = FakeStorageBucket(db)
    bucket.info = lambda path: held.append(path) or {"size": 3}
    bucket.download = lambda _p: b"abc"
    bucket.remove = held.extend
    db.vault = bucket
    form = {"upload_id": "A" * 22, "file_name": "x y.wav", "content_type": "audio/wav"}
    assert client.post("/elicitation/WO-1/voice", data=form).status_code == 202
    assert held == [f"uploads/fw-1/{'A' * 22}"] * 2  # read from the caller's folder, then removed
    assert db.uploads == [f"voice_notes/WO-1/{hashlib.sha256(b'abc').hexdigest()[:8]}_x_y.wav"] and len(queued) == 1


def test_voice_upload_refuses_a_file_that_is_not_audio(monkeypatch):
    client, db, queued = _voice_client(monkeypatch)
    r = client.post("/elicitation/WO-1/voice", files={"file": ("notes.txt", io.BytesIO(b"abc"), "text/plain")})
    assert r.status_code == 415
    assert not db.uploads and not queued


def test_voice_upload_needs_a_tag_that_resolves_on_the_callers_site(monkeypatch):
    client, db, queued = _voice_client(monkeypatch, user=OTHER_SITE_ENGINEER)
    assert client.post("/elicitation/WO-1/voice", files={"file": ("a.wav", io.BytesIO(b"abc"), "audio/wav")}).status_code == 404
    client, db, queued = _voice_client(monkeypatch)
    db.rows.update({"operational_events": [], "assets": [], "asset_alias_map": []})
    assert client.post("/elicitation/NOPE-1/voice", files={"file": ("a.wav", io.BytesIO(b"abc"), "audio/wav")}).status_code == 404
    assert not db.uploads and not queued


def test_voice_target_names_the_asset_or_is_not_found(monkeypatch):
    client, db, _ = _voice_client(monkeypatch)
    assert client.get("/elicitation/WO-1/voice").json() == {"work_order_id": "WO-1", "asset_id": "EQ-1"}
    assert _voice_client(monkeypatch, user=OTHER_SITE_ENGINEER)[0].get("/elicitation/WO-1/voice").status_code == 404
    db.rows.update({"operational_events": [], "assets": [], "asset_alias_map": []})
    assert client.get("/elicitation/NOPE-1/voice").status_code == 404


# =============================================================================
# M2 / L11: briefs
# =============================================================================


def test_inbox_filters_recipients_with_in_not_an_or_string():
    source = Path(briefs_router.__file__).read_text()
    assert "recipient_user_id.eq.{" not in source
    # a hostile site claim is just another value in the list, never extra filter syntax
    hostile = {"user_id": "u1", "role": "field_worker", "site_id": "S,recipient_user_id.neq.x"}
    assert briefs_router._brief_recipients(hostile) == ["u1", "site-S,recipient_user_id.neq.x"]


def test_ack_is_final():
    db = FakeDb(rows={"briefs": [{"brief_id": "5b1f2c3d-0000-4000-8000-0000000000b1", "requires_countersignature": False,
                                        "acknowledged_by": "fw-1", "acknowledged_at": "2026-01-01T00:00:00Z"}]})
    client = _client(briefs_router.router, "/briefs", FIELD, db)
    assert client.post("/briefs/5b1f2c3d-0000-4000-8000-0000000000b1/ack").status_code == 409
    assert not db.writes


def test_ack_of_an_unacknowledged_brief_still_works():
    db = FakeDb(rows={"briefs": [{"brief_id": "5b1f2c3d-0000-4000-8000-0000000000b1", "requires_countersignature": False,
                                        "acknowledged_by": None, "acknowledged_at": None}]})
    client = _client(briefs_router.router, "/briefs", FIELD, db)
    assert client.post("/briefs/5b1f2c3d-0000-4000-8000-0000000000b1/ack").json()["status"] == "acknowledged"


def test_feedback_requires_being_able_to_read_the_brief():
    brief = {"brief_id": "5b1f2c3d-0000-4000-8000-0000000000b1", "recipient_user_id": "someone-else", "requires_countersignature": False}
    body = {"rating": "accurate"}
    db = FakeDb(rows={"briefs": [brief]})
    assert _client(briefs_router.router, "/briefs", FIELD, db).post("/briefs/5b1f2c3d-0000-4000-8000-0000000000b1/feedback", json=body).status_code == 404
    assert not db.inserted("brief_feedback")

    mine = {**brief, "recipient_user_id": "fw-1"}
    db = FakeDb(rows={"briefs": [mine]})
    assert _client(briefs_router.router, "/briefs", FIELD, db).post("/briefs/5b1f2c3d-0000-4000-8000-0000000000b1/feedback", json=body).status_code == 200
    assert db.inserted("brief_feedback")


# =============================================================================
# H7: MoC webhook
# =============================================================================

SECRET = "s3cret"


def _sign(body: bytes, ts: float, secret=SECRET) -> str:
    return hmac.new(secret.encode(), str(int(ts)).encode() + b"." + body, hashlib.sha256).hexdigest()


def _verify(body=b'{"a": 1}', *, secret=SECRET, ts=None, sig=None, dev=False, now=None):
    now = time.time() if now is None else now
    ts = now if ts is None else ts
    governance_router.verify_moc_webhook(
        secret, body, _sign(body, ts) if sig is None else sig, str(int(ts)), dev_unsigned_ok=dev, now=now
    )


def test_a_fresh_correct_signature_passes():
    _verify()


def test_signature_covers_the_raw_bytes():
    body = b'{"moc_id": "M", "status": "approved"}'
    now = time.time()
    sig = _sign(body, now)
    with pytest.raises(HTTPException) as exc:  # same JSON, different bytes
        _verify(b'{"moc_id":"M","status":"approved"}', sig=sig, now=now)
    assert exc.value.status_code == 401
    with pytest.raises(HTTPException):
        _verify(b'{"moc_id": "M", "status": "approved", "approved_by": "x"}', sig=sig, now=now)


def test_a_stale_or_future_request_is_rejected_even_when_correctly_signed():
    now = time.time()
    for ts in (now - 3600, now + 3600):
        with pytest.raises(HTTPException) as exc:
            _verify(ts=ts, now=now)
        assert exc.value.status_code == 401


def test_the_timestamp_is_part_of_the_signed_material():
    now = time.time()
    body = b"{}"
    old_sig = _sign(body, now - 10)
    with pytest.raises(HTTPException):  # a captured signature cannot be re-stamped as fresh
        governance_router.verify_moc_webhook(SECRET, body, old_sig, str(int(now)), dev_unsigned_ok=False, now=now)


@pytest.mark.parametrize("missing", ["sig", "ts", "both"])
def test_missing_headers_are_rejected_when_a_secret_is_set(missing):
    now = time.time()
    sig = None if missing in ("sig", "both") else _sign(b"{}", now)
    ts = None if missing in ("ts", "both") else str(int(now))
    with pytest.raises(HTTPException) as exc:
        governance_router.verify_moc_webhook(SECRET, b"{}", sig, ts, dev_unsigned_ok=False, now=now)
    assert exc.value.status_code == 401


def test_no_secret_never_means_unsigned_where_auth_is_enforced():
    with pytest.raises(HTTPException) as exc:
        governance_router.verify_moc_webhook(None, b"{}", None, None, dev_unsigned_ok=False)
    assert exc.value.status_code == 503
    # a blank secret is no secret
    with pytest.raises(HTTPException):
        governance_router.verify_moc_webhook("", b"{}", None, None, dev_unsigned_ok=False)


def test_unsigned_is_accepted_only_where_the_dev_bypass_is_allowed():
    governance_router.verify_moc_webhook(None, b"{}", None, None, dev_unsigned_ok=True)
    assert Settings(APP_ENV="development", APP_DEBUG=True).dev_bypass_allowed is True
    assert Settings(APP_ENV="development", APP_DEBUG=False).dev_bypass_allowed is False


def test_webhook_route_is_exempt_from_opa_only_by_exact_path():
    assert action_for("POST", "/governance/moc/webhook") is None
    assert action_for("POST", "/governance/moc/MOC-1/approve") == "resolve_admin_conflict"
    assert action_for("POST", "/governance/moc") == "resolve_admin_conflict"


def _webhook_client(secret, db, debug=False):
    settings = Settings(MOC_WEBHOOK_SECRET=secret, APP_ENV="development", APP_DEBUG=debug)
    return _client(governance_router.router, "/governance", None, db, settings=settings,
                   extra={deps.get_neo4j_driver: lambda: None})


def test_webhook_end_to_end_uses_the_raw_body_and_signed_timestamp():
    db = FakeDb(rows={"moc_items": [{"moc_id": "M-1", "status": "draft", "conflict_id": None}]})
    client = _webhook_client(SECRET, db)
    body = b'{"moc_id": "M-1", "status": "rejected", "approved_by": "eng"}'
    now = time.time()
    headers = {"X-Webhook-Signature": _sign(body, now), "X-Webhook-Timestamp": str(int(now)),
               "Content-Type": "application/json"}
    assert client.post("/governance/moc/webhook", content=body, headers=headers).status_code == 200
    assert client.post("/governance/moc/webhook", content=body).status_code == 401
    tampered = body.replace(b"rejected", b"approved")
    assert client.post("/governance/moc/webhook", content=tampered, headers=headers).status_code == 401


def test_webhook_cannot_reopen_or_flip_an_approved_moc():
    db = FakeDb(rows={"moc_items": [{"moc_id": "M-1", "status": "approved", "conflict_id": None}]})
    client = _webhook_client(SECRET, db)
    body = b'{"moc_id": "M-1", "status": "rejected"}'
    now = time.time()
    headers = {"X-Webhook-Signature": _sign(body, now), "X-Webhook-Timestamp": str(int(now))}
    assert client.post("/governance/moc/webhook", content=body, headers=headers).status_code == 409
    assert not [w for w in db.writes if w[0] == "moc_items"]


def test_webhook_rejects_a_non_object_body():
    client = _webhook_client(None, FakeDb(), debug=True)
    assert client.post("/governance/moc/webhook", content=b"[1]").status_code == 400
    assert client.post("/governance/moc/webhook", content=b"not json").status_code == 400


# =============================================================================
# The OPA and rate-limit middleware decide on the routed path, not the Host-derived URL
# =============================================================================


def _middleware_client(middleware, **kwargs):
    app = FastAPI()

    @app.post("/events/work-order")
    async def work_order():
        return {"reached": True}

    app.add_middleware(middleware, **kwargs)
    return TestClient(app, raise_server_exceptions=True)


def test_opa_action_is_computed_from_the_routed_path_even_with_a_poisoned_host():
    """`Host: x/health` makes `request.url.path` `/health/events/work-order`, which the skip list
    treats as exempt, so OPA was never asked. The scope path is what the router matches."""
    from api.middleware.opa import OPAMiddleware

    client = _middleware_client(OPAMiddleware, opa_url="http://opa.invalid", settings=None, debug=False)
    for host in ("testserver", "x/health"):
        # Enforced route + no token + not dev => 401. A skipped route would have answered 200.
        assert client.post("/events/work-order", headers={"Host": host}).status_code == 401, host


def _returns(value):
    async def get(_settings):
        return value

    return get


def test_ratelimit_exemption_cannot_be_forged_through_the_host_header(monkeypatch):
    import api.middleware.ratelimit as rl

    hits = []

    class Redis:
        async def incr(self, key):
            hits.append(key)
            return 1

        async def expire(self, *_a):
            return True

    monkeypatch.setattr(rl, "get_redis", _returns(Redis()))
    client = _middleware_client(rl.RateLimitMiddleware, settings=None, limit_per_minute=10)
    assert client.post("/events/work-order", headers={"Host": "x/health"}).status_code == 200
    assert len(hits) == 1, "a Host-poisoned request must still be counted"


def test_detailed_health_is_rate_limited_and_liveness_is_not(monkeypatch):
    import api.middleware.ratelimit as rl

    counts: dict[str, int] = {}

    class Redis:
        async def incr(self, key):
            counts[key] = counts.get(key, 0) + 1
            return counts[key]

        async def expire(self, *_a):
            return True

    monkeypatch.setattr(rl, "get_redis", _returns(Redis()))
    app = FastAPI()
    app.get("/health/")(lambda: {"ok": True})
    app.get("/health/detailed")(lambda: {"ok": True})
    app.add_middleware(rl.RateLimitMiddleware, settings=None, limit_per_minute=1)
    client = TestClient(app)

    # Five store round-trips per call: a loop on it drained the free cloud quotas.
    assert [client.get("/health/detailed").status_code for _ in range(2)] == [200, 429]
    assert all(client.get("/health/").status_code == 200 for _ in range(3))


# =============================================================================
# C1: the demo identity, through the real OPAMiddleware
# =============================================================================

_DEMO_USER = {"user_id": "demo-1", "role": "demo", "site_id": "SITE_001", "email": "demo@kairos.local"}
# (method, path). Policy is the coarse layer: it lets the demo role reach every write route that the
# API fence then narrows to showcase rows (`test_tenant_isolation.py` covers the fence and the guards).
_DEMO_ROUTES = [
    ("GET", "/search/"), ("POST", "/search/synthesize"), ("POST", "/search/synthesize/stream"),
    ("POST", "/search/rca-pack"), ("POST", "/search/feedback"),
    ("GET", "/briefs/"), ("GET", "/assets/"), ("GET", "/documents/"),
    ("GET", "/compliance/dashboard"), ("GET", "/audit-log/"), ("GET", "/events/"),
    ("GET", "/governance/model-gate/history"), ("GET", "/elicitation/offboarding"),
    ("POST", "/documents/ingest"), ("POST", "/documents/D-1/supersede"),
    ("POST", "/documents/D-1/ocr-review/reject"), ("POST", "/assets/"),
    ("POST", "/assets/bulk"), ("POST", "/assets/EQ-1/aliases/x/confirm"),
    ("POST", "/events/work-order"), ("POST", "/events/plant-state"),
    ("POST", "/events/deviation-flag"), ("POST", "/events/abc/ack"),
    ("POST", "/briefs/B-1/ack"), ("POST", "/briefs/B-1/countersign"),
    ("POST", "/briefs/B-1/feedback"), ("POST", "/governance/quarantine/Q-1/promote"),
    ("POST", "/governance/conflicts/C-1/resolve"), ("POST", "/governance/moc/M-1/approve"),
    ("POST", "/annotations/"), ("POST", "/elicitation/offboarding"), ("POST", "/elicitation/W-1/responses"),
]


@pytest.mark.skipif(not REGO.exists(), reason="infra/ is not mounted in this container")
def test_a_demo_token_reads_everything_and_the_policy_admits_the_showcase_writes(monkeypatch):
    from api.middleware.opa import OPAMiddleware

    text = REGO.read_text()
    line = next(ln for ln in text.splitlines() if ln.strip().startswith('"demo":'))
    grants = set(re.findall(r'"([a-z_*]+)"', line.split(":", 1)[1]))

    async def fake_user(self, request):
        return dict(_DEMO_USER)

    async def fake_opa(self, user, action, resource):
        # The same decision the rego makes for demo: its explicit list, nothing from the catch-all.
        return action in grants

    monkeypatch.setattr(OPAMiddleware, "_user_from_request", fake_user)
    monkeypatch.setattr(OPAMiddleware, "_ask_opa", fake_opa)

    app = FastAPI()
    for method, path in _DEMO_ROUTES:
        app.add_api_route(path, lambda: {"reached": True}, methods=[method])
    app.add_middleware(OPAMiddleware, opa_url="http://opa.invalid", settings=None, debug=False)
    client = TestClient(app)

    for method, path in _DEMO_ROUTES:
        assert client.request(method, path).status_code == 200, (method, path)


def test_the_demo_user_resolves_from_app_metadata_with_the_demo_role(monkeypatch):
    deps._auth_cache.clear()
    user = SimpleNamespace(
        id="u-demo", email="demo@kairos.local",
        app_metadata={"role": "demo", "site_id": "SITE_001"},
    )
    client = SimpleNamespace(auth=SimpleNamespace(get_user=lambda token: SimpleNamespace(user=user)))
    monkeypatch.setattr(deps, "connect", lambda *a, **k: client)
    import asyncio

    resolved = asyncio.run(deps.resolve_token("demo-token", Settings(AUTH_CACHE_TTL_SECONDS=0)))
    deps._auth_cache.clear()
    assert resolved["role"] == "demo" and resolved["site_id"] == "SITE_001"


@pytest.mark.parametrize("ts", ["nan", "NaN", "inf", "-inf"])
def test_moc_webhook_rejects_a_non_finite_timestamp(ts):
    """`nan` passed the skew check (every comparison with nan is False), so a body signed over it
    replayed forever."""
    import hashlib
    import hmac as hmac_mod

    sig = hmac_mod.new(b"s3cret", ts.encode() + b"." + b"{}", hashlib.sha256).hexdigest()
    with pytest.raises(HTTPException) as exc:
        governance_router.verify_moc_webhook("s3cret", b"{}", sig, ts, dev_unsigned_ok=False)
    assert exc.value.status_code == 401


def test_moc_webhook_non_ascii_signature_is_401_not_500():
    import time

    with pytest.raises(HTTPException) as exc:
        governance_router.verify_moc_webhook("s3cret", b"{}", "sïgnature", str(int(time.time())), dev_unsigned_ok=False)
    assert exc.value.status_code == 401


# =============================================================================
# Regressions for the assets, documents and governance fixes
# =============================================================================

def _ops(db, table, verb):
    return [op for t, ops in db.calls if t == table for op in ops if op[0] == verb]


def test_governance_reads_write_nothing():
    """Escalation ran inside these GETs and wrote escalated_at and audit rows on every page view,
    the demo role's included. It is a scheduled task now; a read must not write."""
    # Overdue and not yet escalated: exactly what the old read path would have escalated.
    overdue = {
        "knowledge_conflicts": [{"conflict_id": "c1", "track": "engineering", "asset_id": "P-1", "sla_deadline": "2020-01-01T00:00:00Z", "escalated_at": None, "status": "open"}],
        "quarantine_items": [{"item_id": "q1", "asset_id": "P-1", "input_type": "field_note", "sla_due_at": "2020-01-01T00:00:00Z", "escalated_at": None, "review_status": "pending"}],
    }
    for path in ("/governance/conflicts", "/governance/quarantine", "/governance/sla-report"):
        db = FakeDb(rows=overdue)
        client = _client(governance_router.router, "/governance", ENGINEER, db)
        assert client.get(path).status_code == 200, path
        assert db.writes == [], (path, db.writes)


def test_sla_report_hides_the_pid_manifest_bookkeeping_row():
    """It counted the manifest row the quarantine list hides (26 overdue against 25)."""
    db = FakeDb()
    _client(governance_router.router, "/governance", ENGINEER, db).get("/governance/sla-report")
    likes = [op[1] for op in _ops(db, "quarantine_items", "like")]
    assert ("content", "PID_TOPOLOGY_MANIFEST:*") in likes


def test_sla_report_says_how_many_overdue_items_are_escalated():
    db = FakeDb(rows={"knowledge_conflicts": [{"conflict_id": "c", "escalated_at": "2026-11-29T00:00:00Z"}, {"conflict_id": "d", "escalated_at": None}]})
    body = _client(governance_router.router, "/governance", ENGINEER, db).get("/governance/sla-report").json()
    assert body["escalated"]["conflicts"] == 1
    assert "escalated_this_run" not in body


def test_event_feed_filters_by_occurred_after_and_rejects_garbage():
    client = _client(events_router.router, "/events", ENGINEER, FakeDb())
    assert client.get("/events/?occurred_after=yesterday").status_code == 422
    db = FakeDb()
    assert _client(events_router.router, "/events", ENGINEER, db).get("/events/?occurred_after=2026-11-01T00:00:00Z").status_code == 200
    assert [op[1][0] for op in _ops(db, "operational_events", "gte")] == ["occurred_at"]


def test_asset_scoped_search_runs_the_same_site_check_as_main_search():
    """GET /search/assets/{id} skipped `scoped_asset`, so a site-pinned role could read another
    site's documents by naming one of its assets."""
    import inspect

    from api.routers import search as search_router

    assert "scoped_asset(" in inspect.getsource(search_router.search_asset)


def test_asset_detail_resolves_aliases_and_lists_only_confirmed_ones():
    import inspect

    assert "resolve_canonical_asset_id(" in inspect.getsource(assets_router.get_asset)
    assert '.eq("confirmed", True)' in inspect.getsource(assets_router.get_asset_aliases)


def test_document_list_paging_is_bounded():
    """limit=-1 and an offset past the end answered 500; limit had no ceiling."""
    from api.routers import documents as documents_router

    client = _client(documents_router.router, "/documents", ENGINEER, FakeDb())
    for qs in ("limit=0", "limit=201", "offset=-1"):
        assert client.get(f"/documents/?{qs}").status_code == 422, qs


def test_redacted_export_is_a_guarded_post_the_demo_fence_lists():
    """A GET wrote an audit row and could run NER, so any prefetch or crawler spent both."""
    from api.routers import documents as documents_router
    from api.services import tenant

    methods = {m for r in documents_router.router.routes if getattr(r, "path", "") == "/{document_id}/redacted" for m in r.methods}
    assert methods == {"POST"}
    assert ("POST", "/documents/{document_id}/redacted") in tenant.DEMO_WRITE_ALLOWED


def test_a_fixture_topology_cannot_be_verified():
    from api.routers import documents as documents_router

    db = FakeDb(rows={"quarantine_items": [{"session_context": {"topology_source": "demo_fixture"}}]})
    client = _client(documents_router.router, "/documents", ENGINEER, db)
    r = client.post("/documents/DOC-1/topology/verify", json={"decisions": [{"element_id": "V-1", "decision": "confirmed"}]})
    assert r.status_code == 409
    assert db.writes == []


def test_login_and_asset_inputs_are_bounded():
    from api.models.asset import AssetCreate
    from api.routers.auth import LoginRequest
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        LoginRequest(email="a" * 321, password="x")
    base = {"name": "n", "equipment_class": "pump", "criticality": "critical", "site_id": "S", "facility_id": "F", "confirmed_by_user_id": "u"}
    assert AssetCreate(tag_number="P-205", **base).tag_number == "P-205"
    assert AssetCreate(tag_number=" P/205  A ", **base).tag_number == "P/205 A"  # the plant's own spelling; the id is made from it
    for bad in ("", "///", "P\x00-1", "P" * 201):
        with pytest.raises(ValidationError):
            AssetCreate(tag_number=bad, **base)


def test_detailed_health_checks_db_and_opa():
    import inspect

    from api.routers import health as health_router

    src = inspect.getsource(health_router.detailed_health_check)
    assert '"database": "pending"' in src and '"opa": "pending"' in src


def test_a_permit_from_another_real_site_is_not_readable_by_staff():
    """The PTW exception let any engineer, reliability or admin user read every site's permits."""
    import asyncio

    other_site = {"recipient_user_id": "someone-else", "asset_id": "EQ-9", "requires_countersignature": True}
    db = FakeDb(rows={"assets": [{"site_id": "SITE_002"}]})
    assert asyncio.run(briefs_router._on_callers_site(db, other_site, ENGINEER)) is False
    db = FakeDb(rows={"assets": [{"site_id": "SITE_001"}]})
    assert asyncio.run(briefs_router._on_callers_site(db, other_site, ENGINEER)) is True
    # Site-wide address on another site, and the admin who sees every site.
    assert asyncio.run(briefs_router._on_callers_site(FakeDb(), {"recipient_user_id": "site-SITE_002"}, ENGINEER)) is False
    assert asyncio.run(briefs_router._on_callers_site(FakeDb(), {"recipient_user_id": "site-SITE_002"}, ADMIN)) is True


def test_open_renders_only_safe_types_inline_and_download_always_downloads(monkeypatch):
    from api.routers import documents as documents_router

    class Bucket:
        def create_signed_url(self, _path, _ttl, options):
            return f"https://files.example/a?token=t&{urlencode(options)}"

    def client(mime):
        db = FakeDb(rows={"documents": [{"vault_url": "https://files.example/object/authenticated/kairos-vault/a.pdf", "file_name": "a.pdf", "mime_type": mime}]})
        db.vault = Bucket()
        return _client(documents_router.router, "/documents", ENGINEER, db)

    monkeypatch.setattr(documents_router, "vault_storage_path", lambda _u: "a.pdf")
    assert "download=" not in client("application/pdf").get("/documents/D/artifact-url?inline=true").json()["signed_url"]
    assert "download=" in client("application/pdf").get("/documents/D/artifact-url").json()["signed_url"]
    # HTML or SVG would run in the storage origin, so it downloads even when asked to open.
    assert "download=" in client("text/html").get("/documents/D/artifact-url?inline=true").json()["signed_url"]


# =============================================================================
# Governance: more regressions
# =============================================================================


def test_push_volume_gate_leaves_permit_and_critical_briefs_out_of_the_ceiling():
    """It counted every brief, so an hour of 5 governed briefs plus 2 permits read as a breach of 6
    while the inbox governor, which exempts both, had kept the operator within the ceiling."""
    routine = [{"recipient_user_id": "op-1", "delivered_at": f"2026-12-01T10:0{i}:00+00:00",
                "priority": "high", "requires_countersignature": False} for i in range(5)]
    permits = [{"recipient_user_id": "op-1", "delivered_at": f"2026-12-01T10:3{i}:00+00:00",
                "priority": "high", "requires_countersignature": True} for i in range(2)]
    db = FakeDb(rows={"briefs": routine + permits})
    body = _client(governance_router.router, "/governance", ENGINEER, db).get("/governance/push-volume-gate").json()
    assert body["peak_per_operator_per_hour"] == 5
    assert body["breach_count"] == 0 and body["within_eemua_norms"] is True
    assert body["briefs_delivered"] == 7 and body["exempt_briefs"] == 2


def test_push_volume_gate_reports_each_operator_even_when_the_ceiling_holds():
    """With no breach the page showed an empty table; it now lists what was measured per operator."""
    rows = [
        {"recipient_user_id": "op-1", "delivered_at": "2026-12-01T10:05:00+00:00", "priority": "high", "requires_countersignature": False},
        {"recipient_user_id": "op-1", "delivered_at": "2026-12-01T10:40:00+00:00", "priority": "high", "requires_countersignature": False},
        {"recipient_user_id": "op-1", "delivered_at": "2026-12-02T08:00:00+00:00", "priority": "high", "requires_countersignature": True},
        {"recipient_user_id": "op-2", "delivered_at": "2026-12-03T09:00:00+00:00", "priority": "high", "requires_countersignature": False},
        {"recipient_user_id": "op-3", "delivered_at": "2026-12-03T11:00:00+00:00", "priority": "critical", "requires_countersignature": False},
    ]
    db = FakeDb(rows={"briefs": rows})
    body = _client(governance_router.router, "/governance", ENGINEER, db).get("/governance/push-volume-gate").json()
    assert body["breach_count"] == 0 and body["operator_count"] == 3
    ops = {o["recipient_user_id"]: o for o in body["operators"]}
    assert [o["recipient_user_id"] for o in body["operators"]] == ["op-1", "op-2", "op-3"]
    assert ops["op-1"] | {"recipient_name": None} == {
        "recipient_user_id": "op-1", "recipient_name": None, "briefs": 3, "exempt": 1, "peak_per_hour": 2, "busiest_hour": "2026-12-01T10",
    }
    # Only exempt briefs: counted, but no governed hour to report.
    assert ops["op-3"]["briefs"] == 1 and ops["op-3"]["peak_per_hour"] == 0 and ops["op-3"]["busiest_hour"] is None


def test_push_volume_gate_names_site_queues_and_caps_the_operator_list():
    """A brief with no technician goes to its site's queue (`site-<SITE_ID>`); the page showed that
    as a person, "Operator site-SIT", the same for every site."""
    def brief(user, hour):
        return {"recipient_user_id": user, "delivered_at": f"2026-12-01T{hour}:05:00+00:00", "priority": "high", "requires_countersignature": False}

    rows = [brief(f"op-{i:02d}", "08") for i in range(24)]
    rows += [brief("site-SITE_DEMO", "09"), brief("site-SITE_DEMO", "11"), brief(None, "10")]
    db = FakeDb(rows={"briefs": rows})
    body = _client(governance_router.router, "/governance", ENGINEER, db).get("/governance/push-volume-gate").json()
    # 24 people, the site queue and "unknown" (the brief with no recipient, counted, not dropped).
    assert body["operator_count"] == 26 and len(body["operators"]) == 25
    queue = body["operators"][0]
    # Two hours at the same peak: the later one is the busiest; the queue has the most briefs.
    assert queue["recipient_user_id"] == "site-SITE_DEMO" and queue["busiest_hour"] == "2026-12-01T11"
    assert queue["recipient_name"] == "Bharuch Complex site queue"


def test_push_volume_gate_never_shows_the_demo_role_a_real_account_id():
    """A real account id let a demo visitor address briefs to that operator. Names still show."""
    real = "3f2504e0-4f89-11d3-9a0c-0305e82c3301"
    rows = [{"recipient_user_id": u, "delivered_at": "2026-12-01T08:05:00+00:00", "priority": "high",
             "requires_countersignature": False, "asset_id": None} for u in (real, "site-SITE_DEMO", "u-demo")]
    demo = {"user_id": "u-demo", "role": "demo", "site_id": "SITE_DEMO"}
    body = _client(governance_router.router, "/governance", demo, FakeDb(rows={"briefs": rows})).get(
        "/governance/push-volume-gate").json()
    ids = {o["recipient_user_id"] for o in body["operators"]}
    assert real not in ids and {"site-SITE_DEMO", "u-demo"} <= ids and len(ids) == 3
    seen = _client(governance_router.router, "/governance", ENGINEER, FakeDb(rows={"briefs": rows})).get(
        "/governance/push-volume-gate").json()
    assert real in {o["recipient_user_id"] for o in seen["operators"]}


def test_timestamp_drift_report_never_writes_even_when_enforcing():
    """The GET ran the ingest check, which opens a conflict when enforcement is on, so every page
    view added three duplicate conflicts, the demo role's views included."""
    siblings = [
        {"event_id": "e1", "compound_event_id": "c-1", "source_system": "cmms", "occurred_at": "2026-12-01T10:00:00Z", "asset_id": "P-1", "event_type": "work_order"},
        {"event_id": "e2", "compound_event_id": "c-1", "source_system": "dcs", "occurred_at": "2026-12-01T14:00:00Z", "asset_id": "P-1", "event_type": "alarm"},
    ]
    db = FakeDb(rows={"operational_events": siblings})
    client = _client(governance_router.router, "/governance", ENGINEER, db, settings=Settings(TIMESTAMP_DRIFT_ENFORCE=True))
    body = client.get("/governance/timestamp-drift").json()
    assert db.writes == []
    item = body["items"][0]
    assert item["action"] == "flagged_at_ingest"
    assert item["asset_id"] == "P-1" and item["event_types"] == ["alarm", "work_order"]


def test_ingest_opens_at_most_one_drift_conflict_per_compound_event():
    import asyncio

    from api.services.timestamp_alignment import TimestampAlignmentService

    siblings = [
        {"event_id": "e1", "source_system": "cmms", "occurred_at": "2026-12-01T10:00:00Z", "asset_id": "P-1"},
        {"event_id": "e2", "source_system": "dcs", "occurred_at": "2026-12-01T14:00:00Z", "asset_id": "P-1"},
    ]
    enforce = Settings(TIMESTAMP_DRIFT_ENFORCE=True)
    fresh = FakeDb(rows={"operational_events": siblings})
    assert asyncio.run(TimestampAlignmentService(fresh, enforce).check_compound_event("c-1"))["action"] == "conflict_opened"
    assert fresh.inserted("knowledge_conflicts")[0]["source_a"]["compound_event_id"] == "c-1"
    seen = FakeDb(rows={"operational_events": siblings, "knowledge_conflicts": [{"conflict_id": "k-1"}]})
    assert asyncio.run(TimestampAlignmentService(seen, enforce).check_compound_event("c-1"))["action"] == "conflict_exists"
    assert seen.writes == []


def test_sla_report_counts_what_the_lists_count():
    """The report skipped the provenance, test-asset and e2e filters the conflict and quarantine lists
    apply, so the hub's Overdue tile and the lists could disagree."""
    from api.services.corpus import TEST_QUARANTINE_CONTENT

    db = FakeDb()
    _client(governance_router.router, "/governance", ENGINEER, db).get("/governance/sla-report")
    assert any(op[1][0] == "parameter" for op in _ops(db, "knowledge_conflicts", "in_"))
    assert any("not.like" in op[1][0] for op in _ops(db, "knowledge_conflicts", "or_"))
    assert ("content", TEST_QUARANTINE_CONTENT) in [op[1] for op in _ops(db, "quarantine_items", "like")]


# =============================================================================
# Events feed: priority is derived, the feed pages and filters on the server, the
# detail page carries the caller's acknowledgement and the brief the event triggered.
# =============================================================================

_FEED = [
    {"event_id": "alm-1", "event_type": "alarm_acknowledged", "asset_id": "P-1", "site_id": "SITE_001",
     "occurred_at": "2026-10-01T10:00:00+00:00", "payload": {"severity": "critical", "alarm_description": "Seal pot level low"}},
    {"event_id": "ptw-1", "event_type": "ptw_generated", "asset_id": None, "site_id": "SITE_001",
     "occurred_at": "2026-10-01T09:00:00+00:00", "payload": {"ptw_type": "isolation"}},
    {"event_id": "ins-1", "event_type": "inspection_complete", "asset_id": "HX-2", "site_id": "SITE_001",
     "occurred_at": "2026-10-01T08:00:00+00:00", "payload": {"result": "failed", "findings": "Tube fouling"}},
    {"event_id": "wo-1", "event_type": "work_order_created", "asset_id": "P-1", "site_id": "SITE_001",
     "occurred_at": "2026-10-01T07:00:00+00:00", "payload": {"priority": "low", "description": "Replace gland packing"}},
]


def test_event_priority_follows_what_the_event_is():
    """Only work orders carry `priority`; alarms, permits and failed inspections all read Normal before."""
    p = events_router.event_priority
    assert [p(e["event_type"], e["payload"]) for e in _FEED] == ["critical", "critical", "high", "low"]
    assert p("alarm_acknowledged", {"severity": "medium"}) == "normal"
    assert p("inspection_complete", {"result": "passed"}) == "normal"
    assert p("work_order_created", {}) == "normal"
    for word in ("bogus", "1", "sehr hoch", "HIGH", " High "):  # never filed as ordinary because nobody knows the word
        assert p("work_order_created", {"priority": word}) == p("alarm_acknowledged", {"severity": word}) == "high"
    for word in ("FAIL", "Not OK", "nicht bestanden", "rejected", "2", ""):
        assert p("inspection_complete", {"result": word}) == "high"


def test_event_feed_filters_on_derived_priority_and_the_rows_text():
    db = FakeDb(rows={"operational_events": _FEED, "audit_log": [{"entity_id": "wo-1"}]})
    client = _client(events_router.router, "/events", ENGINEER, db)

    body = client.get("/events/", params={"priority": "critical"}).json()
    assert [i["event_id"] for i in body["items"]] == ["alm-1", "ptw-1"] and body["total"] == 2
    # The search reaches the description each row shows, not only its id and asset.
    body = client.get("/events/", params={"q": "seal"}).json()
    assert [i["event_id"] for i in body["items"]] == ["alm-1"]
    # The caller's acknowledgements are read back; the column was hardcoded to pending.
    body = client.get("/events/", params={"q": "p-1", "limit": 1, "offset": 1}).json()
    assert body["total"] == 2 and [(i["event_id"], i["acknowledged"]) for i in body["items"]] == [("wo-1", True)]
    assert db.writes == []
    assert client.get("/events/", params={"priority": "urgent"}).status_code == 422


def test_event_summary_counts_each_facet_under_the_other_filters():
    from datetime import UTC, datetime

    today = datetime.now(UTC).replace(hour=12).isoformat()
    rows = [*_FEED, {**_FEED[0], "event_id": "alm-2", "occurred_at": today}]
    db = FakeDb(rows={"operational_events": rows})
    client = _client(events_router.router, "/events", ENGINEER, db)

    body = client.get("/events/summary", params={"priority": "critical"}).json()
    assert body["total"] == 5
    assert body["by_priority"] == {"critical": 3, "high": 1, "low": 1}  # not narrowed by its own filter
    assert body["by_type"] == {"alarm_acknowledged": 2, "ptw_generated": 1}
    assert len(body["daily"]) == 14 and body["daily"][-1] == {"day": today[:10], "critical": 1}


def test_event_summary_buckets_days_in_the_viewers_time_zone():
    from datetime import UTC, datetime, timedelta

    # 00:30 on the viewer's day in IST is 19:00 UTC the day before: it moves to the IST day's bar.
    ist_today = (datetime.now(UTC) + timedelta(minutes=330)).date()
    at = datetime(ist_today.year, ist_today.month, ist_today.day, tzinfo=UTC) - timedelta(hours=5)
    db = FakeDb(rows={"operational_events": [{**_FEED[0], "occurred_at": at.isoformat()}]})
    client = _client(events_router.router, "/events", ENGINEER, db)
    by_day = lambda body: {d["day"]: d.get("critical", 0) for d in body["daily"]}  # noqa: E731
    assert by_day(client.get("/events/summary").json())[(ist_today - timedelta(days=1)).isoformat()] == 1
    ist = client.get("/events/summary", params={"tz_offset": 330}).json()
    assert ist["daily"][-1]["day"] == ist_today.isoformat() and by_day(ist)[ist_today.isoformat()] == 1
    client = _client(events_router.router, "/events", ENGINEER, FakeDb())
    assert client.get("/events/summary", params={"tz_offset": 900}).status_code == 422


def test_an_event_page_past_the_end_is_empty_with_the_true_total():
    from postgrest.exceptions import APIError

    class PastEnd(FakeDb):
        def table(self, name):
            query = super().table(name)
            execute = query.execute

            def guarded():
                ranges = [op[1] for op in query.ops if op[0] == "range"]
                if ranges and ranges[-1][0] >= 4:
                    raise APIError({"code": "PGRST103", "message": "Requested range not satisfiable"})
                return execute()

            query.execute = guarded
            return query

    db = PastEnd(rows={"operational_events": _FEED}, counts={"operational_events": 4})
    r = _client(events_router.router, "/events", ENGINEER, db).get("/events/", params={"offset": 500})
    assert r.status_code == 200 and r.json()["items"] == [] and r.json()["total"] == 4


def test_event_detail_carries_priority_brief_acknowledgement_and_names(monkeypatch):
    uuid = "cad613ea-8be2-4d3d-8587-f123868dfdf1"

    async def names(_db, ids):
        return {i: "Kiran Joshi" for i in ids if i == uuid}

    monkeypatch.setattr(events_router, "display_names", names)
    wo = {**_FEED[3], "event_subtype": "recurring", "payload": {**_FEED[3]["payload"], "assigned_technician_id": uuid}}
    db = FakeDb(rows={
        "operational_events": [wo],
        "briefs": [{"brief_id": "b-1", "recipient_user_id": "eng-1", "requires_countersignature": False}],
        "audit_log": [{"timestamp": "2026-10-02T00:00:00+00:00"}],
    })
    body = _client(events_router.router, "/events", ENGINEER, db).get("/events/wo-1").json()
    assert body["priority"] == "low" and body["event_subtype"] == "recurring"
    assert body["brief_id"] == "b-1"
    assert body["acknowledged"] is True and body["can_ack"] is False
    assert body["people"] == {uuid: "Kiran Joshi"}


def test_event_detail_offers_no_ack_the_api_would_refuse():
    demo = {"user_id": "demo-1", "role": "demo", "site_id": "SITE_DEMO"}
    db = FakeDb(rows={"operational_events": [_FEED[0]]})  # a real-site event
    body = _client(events_router.router, "/events", demo, db).get("/events/alm-1").json()
    assert body["can_ack"] is False
    # Someone else's brief that is not a permit is neither linked nor a stake in the event.
    db = FakeDb(rows={"operational_events": [_FEED[0]],
                            "briefs": [{"brief_id": "b-2", "recipient_user_id": "other", "requires_countersignature": False}]})
    body = _client(events_router.router, "/events", FIELD, db).get("/events/alm-1").json()
    assert body["brief_id"] is None and body["can_ack"] is False


# =============================================================================
# Audit trail and system health: the whole log, a redacted export, honest health
# =============================================================================

from api.routers import audit_log as audit_router  # noqa: E402
from api.routers import health as health_router  # noqa: E402
from api.services import tenant  # noqa: E402


def _audit_client(db, user=COMPLIANCE):
    return _client(audit_router.router, "/audit-log", user, db=db)


@pytest.mark.parametrize("qs", ["limit=0", "limit=-1", "limit=201", "offset=-1"])
def test_audit_log_paging_is_bounded(qs):
    assert _audit_client(FakeDb()).get(f"/audit-log/?{qs}").status_code == 422


def test_an_audit_page_past_the_end_is_empty_with_the_true_total():
    class PastEnd(FakeDb):
        def table(self, name):
            query = super().table(name)
            execute = query.execute

            def guarded():
                ranges = [op[1] for op in query.ops if op[0] == "range"]
                if ranges and ranges[-1][0] >= 1764:
                    raise RuntimeError("PGRST103: An offset of 999999 was requested")
                return execute()

            query.execute = guarded
            return query

    db = PastEnd(rows={"audit_log": [{"id": 1}]}, counts={"audit_log": 1764})
    r = _audit_client(db).get("/audit-log/?offset=999999&limit=25")
    assert r.status_code == 200
    assert r.json()["items"] == [] and r.json()["total"] == 1764


def test_an_audit_page_that_fails_for_another_reason_is_an_error_not_an_empty_page():
    # Any error past page 1 used to read as "past the end": an empty table with the real total.
    class Broken(FakeDb):
        def table(self, name):
            query = super().table(name)

            def broken():
                raise RuntimeError("Server disconnected")

            query.execute = broken
            return query

    db = Broken(rows={"audit_log": [{"id": 1}]}, counts={"audit_log": 1764})
    with pytest.raises(RuntimeError, match="Server disconnected"):
        _audit_client(db).get("/audit-log/?offset=50&limit=25")


def test_the_audit_summary_counts_every_entry_by_type():
    rows = [{"entity_type": "document"}] * 3 + [{"entity_type": "query"}] * 2 + [{"entity_type": None}]
    db = FakeDb(rows={"audit_log": rows}, counts={"audit_log": 6})
    body = _audit_client(db).get("/audit-log/summary?entity_id=EQ-101").json()
    assert body == {"total": 6, "by_entity_type": {"document": 3, "query": 2, "unknown": 1}}
    assert db.filters("audit_log", "entity_id") == ["EQ-101"]


def test_the_audit_export_masks_identifiers_and_records_itself():
    rows = [
        {"id": 2, "action": "offboarding_programme_created", "entity_type": "offboarding_session", "entity_id": "s-1",
         "performed_by": "eng-1", "timestamp": "2026-11-01T00:00:00Z",
         "details": {"personnel_email": "ravi.kumar@plant.in", "total_sessions": 5}},
        {"id": 1, "action": "synthesis", "entity_type": "query", "entity_id": None, "performed_by": "eng-1",
         "timestamp": "2026-10-01T00:00:00Z", "details": {"query": "What did ravi.kumar@plant.in log on P-101?"}},
    ]
    db = FakeDb(rows={"audit_log": rows}, counts={"audit_log": 2})
    r = _audit_client(db).post("/audit-log/export", json={"entity_type": "query"})
    assert r.status_code == 200
    body = r.json()
    assert "ravi.kumar@plant.in" not in r.text
    # One pseudonym for one address across the whole file, and the record itself kept as written.
    assert body["items"][0]["details"]["personnel_email"] == "[EMAIL_1]"
    assert body["items"][1]["details"]["query"] == "What did [EMAIL_1] log on P-101?"
    assert body["items"][0]["action"] == "offboarding_programme_created" and body["items"][0]["performed_by"] == "eng-1"
    assert body["exported"] == 2 and body["truncated"] is False and body["pii_counts"] == {"EMAIL": 2}
    assert db.filters("audit_log", "entity_type") == ["query"]
    record = next(p for p in db.inserted("audit_log") if p["action"] == "audit_log_exported")
    assert record["performed_by"] == "co-1"
    assert record["details"]["pii_counts"] == {"EMAIL": 2} and "ravi" not in str(record)


def test_the_audit_export_masks_people_named_in_details_not_only_performers(monkeypatch):
    # The mask knew only the performers' display names, so a name in a query went out in clear.
    async def graph_people(self, limit=5000):
        return ["Rajesh Kumar"]

    monkeypatch.setattr(audit_router.GraphService, "person_names", graph_people)
    rows = [
        {"id": 1, "action": "synthesis", "entity_type": "query", "entity_id": None, "performed_by": "Prakash Menon",
         "timestamp": "2026-10-01T00:00:00Z", "details": {"query": "What did Rajesh Kumar log on P-101?", "signer": "Prakash Menon"}},
    ]
    db = FakeDb(rows={"audit_log": rows}, counts={"audit_log": 1})
    r = _audit_client(db).post("/audit-log/export", json={})
    assert r.status_code == 200
    assert "Rajesh Kumar" not in r.text and "Prakash Menon" not in r.json()["items"][0]["details"]["signer"]


def test_the_audit_export_is_a_read_of_the_audit_log_for_policy():
    # A POST would fall to `write_api`, which the compliance auditor (the one who exports) lacks.
    assert action_for("POST", "/audit-log/export") == "read_audit"
    assert action_for("POST", "/audit-log/export", "demo") == "read_audit"
    assert ("POST", "/audit-log/export") in tenant.DEMO_UNGUARDED


def test_detailed_health_reports_a_temporal_outage_instead_of_failing(monkeypatch):
    def unreachable(*_):
        raise RuntimeError("Failed client connect: dns error")

    monkeypatch.setattr(health_router, "get_temporal_client", unreachable)
    monkeypatch.setattr(health_router, "shared_client", unreachable)
    app = FastAPI()
    app.include_router(health_router.router, prefix="/health")
    app.dependency_overrides[deps.get_current_user] = lambda: ADMIN
    app.dependency_overrides[deps.get_db] = lambda: FakeDb()
    for dep in (deps.get_redis, deps.get_neo4j_driver, deps.get_qdrant_client, deps.get_es_client):
        app.dependency_overrides[dep] = lambda: None
    r = TestClient(app).get("/health/detailed")
    assert r.status_code == 503
    assert r.json()["checks"]["temporal"] == "error"
    assert r.json()["checks"]["database"] == "ok"


def test_a_malformed_brief_or_conflict_id_is_a_404_not_a_500():
    """The columns are UUIDs, so PostgREST raised 22P02 and the caller got a server error."""
    from api.dependencies import valid_brief_id, valid_conflict_id

    for check in (valid_brief_id, valid_conflict_id):
        with pytest.raises(HTTPException) as exc:
            check("not-a-uuid")
        assert exc.value.status_code == 404
    assert valid_brief_id("5b1f2c3d-0000-4000-8000-0000000000b1")


def test_brief_feedback_takes_only_the_three_ratings():
    from pydantic import ValidationError

    from api.models.brief import BriefFeedback

    with pytest.raises(ValidationError):
        BriefFeedback(rating="great")
    assert BriefFeedback(rating="incorrect").rating == "incorrect"
