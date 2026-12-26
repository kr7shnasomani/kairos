"""
The model gate and what it holds back (Layer 0): no network, no DSQL.

The architecture: "A model that passes on global metrics but fails on a specific asset class
(e.g. rotating equipment) is blocked for that class until retrained."

Enforcement routes through the circuit breaker that already halts extraction per asset class, so
there is one mechanism and one place to check, not two that can disagree.
"""

import asyncio
from types import SimpleNamespace

import pytest

from api.config import Settings
from api.services.circuit_breaker import EVERY_CLASS, CircuitBreakerService

MODEL = "nvidia/current-model"


class _Query:
    def __init__(self, rows):
        self._rows = rows

    def eq(self, column, value):
        def read(r):
            return (r.get("details") or {}).get(column.split("->>")[1]) if "->>" in column else r.get(column)
        self._rows = [r for r in self._rows if read(r) == value]
        return self

    def in_(self, column, values):
        self._rows = [r for r in self._rows if r.get(column) in values]
        return self

    def like(self, column, pattern):
        self._rows = [r for r in self._rows if (r.get(column) or "").startswith(pattern.rstrip("*"))]
        return self

    def select(self, *_a, **_kw):
        return self

    gte = order = update = insert = select

    def limit(self, n):
        self._rows = self._rows[:n]
        return self

    def range(self, start, end):
        self._rows = self._rows[start:end + 1]
        return self

    def execute(self):
        return SimpleNamespace(data=self._rows)


class FakeDb:
    """Rows by table, newest first."""

    def __init__(self, *runs, **tables):
        self._tables = {"audit_log": list(runs), **tables}

    def table(self, name):
        return _Query(self._tables.get(name, []))


def _run(passed=True, regressed=(), model=MODEL, validity="VALID"):
    return {"action": "model_gate_result", "entity_id": model,
            "details": {"passed": passed, "regressed_asset_classes": list(regressed), "validity": validity}}


def _breaker(*runs, enforce=True, model=MODEL):
    return CircuitBreakerService(FakeDb(*runs), Settings(MODEL_GATE_ENFORCE=enforce, NVIDIA_NIM_NER_MODEL=model))


def test_enforcement_is_off_by_default():
    """
    On a small corpus a single class can fail on noise. An enforcing gate would halt extraction
    for that class mid-demo, so it must be opt-in.
    """
    assert Settings().MODEL_GATE_ENFORCE is False


async def test_a_regressed_class_is_held_and_the_others_are_not():
    cb = _breaker(_run(False, ["PUMP"]))
    state = await cb.check("PUMP")
    assert (state["halted"], state["reason"]) == (True, "model_gate_regression")
    assert (await cb.check("VESSEL"))["halted"] is False


async def test_with_enforcement_off_nothing_is_held_or_even_looked_up():
    class BrokenDb:
        def table(self, _name):
            raise RuntimeError("database unreachable")

    assert await _breaker(_run(False, ["PUMP"]), enforce=False).model_gate_block("PUMP") is False
    assert await CircuitBreakerService(BrokenDb(), Settings(MODEL_GATE_ENFORCE=False)).model_gate_block("PUMP") is False
    with pytest.raises(RuntimeError):  # with the gate on, "could not check" is not "passed": the step is retried
        await CircuitBreakerService(BrokenDb(), Settings(MODEL_GATE_ENFORCE=True)).model_gate_block("PUMP")


async def test_a_failed_run_that_names_no_class_holds_them_all():
    """An entity type got worse and no class stands out. It was recorded as failed and blocked nothing."""
    assert await _breaker(_run(False)).model_gate_block("VESSEL") is True
    assert await _breaker(_run(False, ["unclassified"])).model_gate_block("VESSEL") is True


async def test_a_later_pass_releases_the_class():
    assert await _breaker(_run(True), _run(False, ["PUMP"])).model_gate_block("PUMP") is False


async def test_an_old_models_pass_does_not_cover_a_new_name_and_a_candidates_failure_does_not_block():
    old = _run(True, model="nvidia/old-model")
    assert await _breaker(old).model_gate_block("PUMP") is True
    assert await _breaker(_run(False, ["PUMP"], model="nvidia/candidate"), _run(True)).model_gate_block("PUMP") is False


async def test_a_run_on_the_regex_fallback_neither_blocks_nor_releases():
    assert await _breaker(_run(True, validity="SUSPECT"), _run(False, ["PUMP"])).model_gate_block("PUMP") is True
    assert await _breaker(_run(False, ["PUMP"], validity="SUSPECT"), _run(True)).model_gate_block("PUMP") is False


async def test_the_circuit_breaker_page_lists_what_the_gate_holds():
    assert [(s["asset_class"], s["halted"]) for s in await _breaker(_run(False, ["PUMP"])).get_all_states()] == [("PUMP", True)]
    assert [s["asset_class"] for s in await _breaker(_run(False)).get_all_states()] == [EVERY_CLASS]


# --- the ingest -----------------------------------------------------------------------------------

@pytest.fixture
def link(monkeypatch):
    """`link_to_graph` for a document that names one pump, with the gate on; returns its result and the edges written."""
    from workflows import document_pipeline as pipeline

    monkeypatch.setenv("MODEL_GATE_ENFORCE", "true")
    monkeypatch.setenv("NVIDIA_NIM_NER_MODEL", MODEL)
    monkeypatch.setattr("api.services.circuit_breaker.get_settings", Settings)
    edges = []

    class Graph:
        def __init__(self, _driver):
            pass

        async def merge_document_node(self, *_a, **_k):
            return None

        async def create_knowledge_edge(self, **kw):
            edges.append(kw["source_id"])
            return {"edge_id": "e", "conflict": None, "written": True}

    async def quiet(*_a, **_k):
        return None

    monkeypatch.setattr("api.services.graph.GraphService", Graph)
    monkeypatch.setattr(pipeline, "_get_neo4j_driver", lambda: None)
    monkeypatch.setattr(pipeline, "_announce_review", quiet)

    async def go(*runs, tag="P-101", asset_id=None):
        edges.clear()
        db = FakeDb(*runs, documents=[{"document_id": "DOC-1", "document_type": "procedure"}],
                    assets=[{"asset_id": "P-101", "equipment_class": "PUMP"}])
        monkeypatch.setattr(pipeline, "_get_db", lambda: db)
        entity = {"text": tag, "entity_type": "ASSET_TAG", "confidence": 0.95}
        return await pipeline.link_to_graph("DOC-1", [entity], asset_id, 4, "job-1"), list(edges)
    return go


async def test_a_failed_model_writes_nothing_to_the_graph_for_that_class(link):
    out, edges = await link(_run(False, ["PUMP"]))
    assert out["halted_classes"] == ["PUMP"] and edges == []
    out, edges = await link(_run(True), _run(False, ["PUMP"]))
    assert out["edges_created"] == 1 and edges == ["P-101"]


async def test_the_asset_a_document_was_uploaded_for_is_checked_too(link):
    """An unknown tag links the document to that asset, which went round the gate."""
    out, edges = await link(_run(False, ["PUMP"]), tag="XV-9999", asset_id="P-101")
    assert out["circuit_breaker_halted"] is True and edges == []


# --- letting go -----------------------------------------------------------------------------------

@pytest.mark.parametrize("runs, released", [
    ([_run(False, ["PUMP"])], []),
    ([_run(False, ["VESSEL"]), _run(False, ["PUMP"])], ["DOC-1"]),
    ([_run(True), _run(False, ["PUMP"])], ["DOC-1", "DOC-2"]),
])
def test_held_documents_are_linked_once_all_their_classes_are_clear(monkeypatch, runs, released):
    from workers import release_held
    from workflows.document_pipeline import held_error

    started = []

    async def retry(_db, _temporal, doc):
        started.append(doc["document_id"])
        return "job"

    async def connect(_address):
        return object()

    def job(document_id, error):
        return {"document_id": document_id, "pipeline_stage": "failed", "error": error}

    db = FakeDb(
        *runs,
        extraction_jobs=[job("DOC-1", held_error(["PUMP"])), job("DOC-2", held_error(["PUMP", "VESSEL"])), job("DOC-3", "Extraction stopped")],
        documents=[{"document_id": f"DOC-{i}", "status": "active"} for i in (1, 2, 3)],
    )
    monkeypatch.setattr("api.cloud.connect", lambda: db)
    monkeypatch.setattr("api.routers.documents._retry_failed_extraction", retry)
    monkeypatch.setattr("temporalio.client.Client.connect", connect)
    monkeypatch.setattr("api.services.circuit_breaker.get_settings", lambda: Settings(MODEL_GATE_ENFORCE=True, NVIDIA_NIM_NER_MODEL=MODEL))
    assert asyncio.run(release_held._release()) == len(released) and started == released
