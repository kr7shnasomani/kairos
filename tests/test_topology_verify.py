"""
P&ID element-by-element verification gate (Layer 3 → Layer 7) — no network, no DSQL.

Guards the gate the architecture calls non-negotiable: candidate topology must not be treated as
canonical until an engineer has confirmed it element by element. Before this, the endpoint returned
a hardcoded `"verification_status": "unverified"` string, so no reviewer action could ever change
what the drawing reported.
"""

import asyncio

import pytest

from api.services.topology import SAFETY_CRITICAL_GROUPS, TopologyVerificationService

DOC = "DOC-PID-1"


class _Query:
    """Chainable stand-in for the query builder."""

    def __init__(self, rows: list[dict], updates: list[dict]):
        self._rows, self._updates = rows, updates

    def select(self, *_a, **_kw):
        return self

    def eq(self, *_a):
        return self

    def neq(self, *_a):
        return self

    def insert(self, payload):
        self._updates.append(payload)
        return self

    def update(self, payload):
        self._updates.append(payload)
        return self

    def execute(self):
        return type("Result", (), {"data": self._rows})()


class FakeDb:
    def __init__(self, rows: list[dict]):
        self.rows = rows
        self.updates: list[dict] = []

    def table(self, _name: str):
        return _Query(self.rows, self.updates)


class RecordingGraph:
    def __init__(self):
        self.calls: list[dict] = []

    async def set_topology_element_verification(self, **kw):
        self.calls.append(kw)
        return 1


def _row(element_id: str, group: str, review_status: str = "pending") -> dict:
    return {
        "item_id": f"item-{element_id}",
        "review_status": review_status,
        "reviewer_id": None,
        "reviewed_at": None,
        "session_context": {
            "id": element_id,
            "element_group": group,
            "source_document_id": DOC,
        },
    }


async def test_unreviewed_drawing_is_unverified_and_not_canonical():
    sb = FakeDb([_row("XV-203", "isolation_boundaries"), _row("FT-3047", "instrumentation_loops")])
    svc = TopologyVerificationService(sb)
    summary = svc.summarize(await svc.element_statuses(DOC))

    assert summary["verification_status"] == "unverified"
    assert summary["canonical_ready"] is False


async def test_status_is_derived_per_element_not_per_document():
    """The bug this replaces: one document-level literal applied to every element."""
    sb = FakeDb([
        _row("XV-203", "isolation_boundaries", "promoted"),
        _row("FT-3047", "instrumentation_loops", "pending"),
        _row("PG-18", "isolation_valves", "disputed"),
    ])
    svc = TopologyVerificationService(sb)
    statuses = await svc.element_statuses(DOC)

    assert statuses["XV-203"]["verification_status"] == "verified"
    assert statuses["FT-3047"]["verification_status"] == "unverified"
    assert statuses["PG-18"]["verification_status"] == "disputed"


async def test_partial_confirmation_does_not_reach_canonical():
    sb = FakeDb([
        _row("XV-203", "isolation_boundaries", "promoted"),
        _row("FT-3047", "instrumentation_loops", "pending"),
    ])
    svc = TopologyVerificationService(sb)
    summary = svc.summarize(await svc.element_statuses(DOC))

    assert summary["verification_status"] == "partially_verified"
    assert summary["canonical_ready"] is False


async def test_all_safety_critical_confirmed_is_canonical_ready():
    sb = FakeDb([
        _row("XV-203", "isolation_boundaries", "promoted"),
        _row("FT-3047", "instrumentation_loops", "promoted"),
    ])
    svc = TopologyVerificationService(sb)
    summary = svc.summarize(await svc.element_statuses(DOC))

    assert summary["verification_status"] == "verified"
    assert summary["canonical_ready"] is True
    assert summary["safety_critical_verified"] == 2


async def test_a_single_disputed_element_blocks_canonical():
    """A drawing with a contested element is not canonical, however much else is confirmed."""
    sb = FakeDb([
        _row("XV-203", "isolation_boundaries", "promoted"),
        _row("FT-3047", "instrumentation_loops", "promoted"),
        _row("PG-18", "isolation_valves", "disputed"),
    ])
    svc = TopologyVerificationService(sb)
    summary = svc.summarize(await svc.element_statuses(DOC))

    assert summary["canonical_ready"] is False


async def test_confirming_an_element_promotes_its_existing_graph_edge():
    sb = FakeDb([_row("XV-203", "isolation_boundaries")])
    graph = RecordingGraph()
    svc = TopologyVerificationService(sb, graph)

    result = await svc.verify_elements(
        DOC, [{"element_id": "XV-203", "decision": "confirmed"}], reviewer_id="eng-1"
    )

    assert result["applied"] == ["XV-203"]
    assert graph.calls[0]["verification_status"] == "verified"
    assert graph.calls[0]["verified_by"] == "eng-1"
    assert sb.updates[0]["review_status"] == "promoted"


async def test_rejecting_an_element_marks_it_disputed_not_verified():
    sb = FakeDb([_row("XV-203", "isolation_boundaries")])
    graph = RecordingGraph()
    svc = TopologyVerificationService(sb, graph)

    await svc.verify_elements(
        DOC, [{"element_id": "XV-203", "decision": "rejected"}], reviewer_id="eng-1"
    )

    assert sb.updates[0]["review_status"] == "disputed"
    assert graph.calls[0]["verification_status"] == "disputed"


async def test_unknown_element_is_reported_not_silently_applied():
    sb = FakeDb([_row("XV-203", "isolation_boundaries")])
    svc = TopologyVerificationService(sb, RecordingGraph())

    result = await svc.verify_elements(
        DOC, [{"element_id": "GHOST-1", "decision": "confirmed"}], reviewer_id="eng-1"
    )

    assert result["applied"] == []
    assert result["unknown_elements"] == ["GHOST-1"]


async def test_a_decision_the_graph_cannot_take_is_not_recorded():
    """Recorded anyway, a rejection that missed the graph left a disputed isolation device
    `verified` there, so permit briefs kept listing it. Now the request fails and saves nothing."""
    from api.services.topology import TopologyGraphUnavailable

    class BrokenGraph:
        async def set_topology_element_verification(self, **_kw):
            raise RuntimeError("neo4j unreachable")

    sb = FakeDb([_row("XV-203", "isolation_boundaries")])
    svc = TopologyVerificationService(sb, BrokenGraph())

    with pytest.raises(TopologyGraphUnavailable) as caught:
        await svc.verify_elements(DOC, [{"element_id": "XV-203", "decision": "rejected"}], reviewer_id="eng-1")

    assert caught.value.element_id == "XV-203"
    assert sb.updates == []


def test_safety_critical_groups_match_the_architecture():
    assert SAFETY_CRITICAL_GROUPS == {"isolation_boundaries", "instrumentation_loops"}


async def test_manifest_row_is_excluded_but_element_rows_are_not():
    """
    Regression: the manifest used to be filtered with
    `.neq("session_context->>element_type", "topology_manifest")`. Element rows carry no
    `element_type` key, so that compared against SQL NULL — which is NULL, not TRUE — and
    PostgREST dropped *every element row*. Live drawings reported `elements_total: 0` while
    plainly having elements, and no Confirm action could ever match an element id.

    The manifest must be excluded; the elements must survive.
    """
    manifest = {
        "item_id": "manifest",
        "review_status": "pending",
        "reviewer_id": None,
        "reviewed_at": None,
        "session_context": {
            "source_document_id": DOC,
            "element_type": "topology_manifest",
            "topology": {},
        },
    }
    sb = FakeDb([manifest, _row("XV-203", "isolation_boundaries"), _row("FT-3047", "instrumentation_loops")])
    statuses = await TopologyVerificationService(sb).element_statuses(DOC)

    assert set(statuses) == {"XV-203", "FT-3047"}
    assert "manifest" not in statuses


# =============================================================================
# Verified topology as synthesis evidence (Layer 3 → Layer 11)
# =============================================================================


class _FakeGraph:
    """Stands in for GraphService.get_verified_topology_for_asset."""

    def __init__(self, by_asset: dict[str, list[dict]]):
        self._by_asset = by_asset
        self.asked: list[str] = []

    async def get_verified_topology_for_asset(self, asset_tag: str, limit: int = 20, aliases=(), documents=()):
        self.asked.append(asset_tag)
        return self._by_asset.get(asset_tag.upper(), [])


def _element(label, group, auth=3):
    return {
        "element_id": f"TOPO-{label}",
        "label": label,
        "element_type": group,
        "document_id": "DOC-PID-1",
        "authority_level": auth,
        "confidence": 0.9,
        "verified_by": "eng-1",
        "verification_status": "verified",
    }


class _Vault:
    """DSQL stand-in for `trusted_topology`: the drawings' vault rows and the asset's site."""

    def __init__(self, docs, asset_site="SITE_A", fixtures=()):
        self.tables = {
            "documents": docs, "asset_alias_map": [], "assets": [{"asset_id": "P-101", "site_id": asset_site}] if asset_site else [],
            "quarantine_items": [{"session_context": {"source_document_id": d}} for d in fixtures],
        }

    def table(self, name):
        self._rows = self.tables[name]
        return self

    def in_(self, column, values):
        self._rows = [r for r in self._rows if r[column] in values]
        return self

    def __getattr__(self, _filter):
        return lambda *_a, **_k: self

    def execute(self):
        return type("R", (), {"data": self._rows})()


def _drawing(document_id="DOC-PID-1", site="SITE_A", status="active"):
    return {"document_id": document_id, "status": status, "access_tags": {"site_id": site}}


async def test_topology_evidence_is_anchored_to_the_asset_in_the_question():
    """Evidence must carry the queried tag as `asset_id`, or `_authority_candidates`' same-asset
    filter drops it and admitting topology achieves nothing."""
    from api.routers.search import _verified_topology_evidence

    graph = _FakeGraph({"V-247": [_element("XV-203", "isolation_valves")]})
    ev = await _verified_topology_evidence("isolation boundary for V-247?", graph, None, db=_Vault([_drawing()]))

    assert graph.asked == ["V-247"]
    assert [e["asset_id"] for e in ev] == ["V-247"]
    assert ev[0]["relevance_score"] is not None  # or the scored branch is skipped entirely


async def test_topology_evidence_keeps_the_edges_own_authority():
    """Topology is not privileged for being topology — it clears the gate only if the edge it came
    from already would. An authority-4 edge must not arrive as authority 3."""
    from api.routers.search import _verified_topology_evidence

    graph = _FakeGraph({"V-247": [_element("XV-203", "isolation_valves", auth=4)]})
    ev = await _verified_topology_evidence("isolate V-247", graph, None, db=_Vault([_drawing()]))

    assert ev[0]["authority_level"] == 4


async def test_no_asset_in_query_means_no_topology_evidence():
    from api.routers.search import _verified_topology_evidence

    graph = _FakeGraph({"V-247": [_element("XV-203", "isolation_valves")]})
    assert await _verified_topology_evidence("what is the isolation procedure?", graph) == []
    assert graph.asked == []


async def test_asset_without_verified_topology_yields_nothing():
    """The refusal path. An asset whose drawing has no verified element must add no evidence, so
    the gate still refuses rather than answering from a lower-authority document."""
    from api.routers.search import _verified_topology_evidence

    graph = _FakeGraph({"V-247": [_element("XV-203", "isolation_valves")]})
    assert await _verified_topology_evidence("isolation boundary for HE-303?", graph) == []


async def test_graph_failure_degrades_to_no_evidence_not_an_error():
    """A graph outage must refuse, never crash the synthesis request."""
    from api.routers.search import _verified_topology_evidence

    class _Broken:
        async def get_verified_topology_for_asset(self, asset_tag, limit=20, aliases=(), documents=()):
            raise RuntimeError("neo4j unreachable")

    assert await _verified_topology_evidence("isolation boundary for V-247?", _Broken()) == []


def test_only_isolation_queries_admit_topology():
    """Scope guard: a pressure question about the same asset must not pick up drawing evidence."""
    from api.routers.search import _TOPOLOGY_EVIDENCE_CATEGORIES

    assert _TOPOLOGY_EVIDENCE_CATEGORIES == {"isolation_interlock_sequence"}


def test_a_fixture_topology_is_never_verified_or_canonical():
    """A demo fixture on a real drawing showed "Canonical, 11 of 11 verified",
    because the loader confirmed every element. A fixture never counts."""
    from api.services.topology import as_fixture, is_fixture

    statuses = {
        "V-1": {"element_group": "isolation_boundaries", "verification_status": "verified"},
        "F-1": {"element_group": "instrumentation_loops", "verification_status": "verified"},
    }
    summary = TopologyVerificationService.summarize(statuses)
    assert summary["canonical_ready"] is True  # what the stored rows say

    assert is_fixture({"topology_source": "demo_fixture"})
    assert not is_fixture({"topology_source": "vision_model"})
    assert not is_fixture({})
    fixed, elements = as_fixture(summary, statuses)
    assert fixed["canonical_ready"] is False
    assert fixed["elements_verified"] == 0 and fixed["safety_critical_verified"] == 0
    assert {e["verification_status"] for e in elements.values()} == {"unverified"}


def test_fixture_elements_never_reach_copilot_evidence_or_permit_briefs(monkeypatch):
    """The demo loader once marked a fixture's elements verified in the graph,
    and two readers took verified topology at face value: the Copilot's topology evidence and the
    isolation section of permit briefs."""
    import asyncio

    from api.routers import search as search_router
    from api.services import brief_engine as brief_module

    rows = [
        {"element_id": "XV-1", "label": "XV-1", "element_type": "valve", "document_id": "DOC-FIX", "authority_level": 3, "confidence": 0.9},
        {"element_id": "XV-2", "label": "XV-2", "element_type": "valve", "document_id": "DOC-REAL", "authority_level": 3, "confidence": 0.9},
    ]

    class Graph:
        async def get_verified_topology_for_asset(self, _tag, limit=20, aliases=(), documents=()):
            return rows

    async def fixtures(_sb):
        return {"DOC-FIX"}

    monkeypatch.setattr("api.services.topology.fixture_document_ids", fixtures)
    vault = _Vault([_drawing("DOC-FIX"), _drawing("DOC-REAL")])

    evidence = asyncio.run(search_router._verified_topology_evidence("isolation boundary for V-247", Graph(), None, db=vault))
    assert {e["document_id"] for e in evidence} == {"DOC-REAL"}

    engine = object.__new__(brief_module.BriefEngine)
    engine.graph, engine.db = Graph(), vault
    elements = asyncio.run(engine._asset_pid_topology("V-247"))
    assert [e["element"] for e in elements] == ["XV-2"]


def test_failed_fixture_lookup_admits_no_topology(monkeypatch):
    """A DSQL blip used to return an empty fixture set, letting a stand-in drawing's isolation
    points into permit briefs and answers. Unknown now means none."""
    from api.routers import search as search_router
    from api.services import brief_engine as brief_module

    class Graph:
        async def get_verified_topology_for_asset(self, _tag, limit=20, aliases=(), documents=()):
            return [{"element_id": "XV-1", "label": "XV-1", "element_type": "valve", "document_id": "DOC-FIX", "authority_level": 3, "confidence": 0.9}]

    async def failed(_sb):
        return None

    monkeypatch.setattr("api.services.topology.fixture_document_ids", failed)

    assert asyncio.run(search_router._verified_topology_evidence("isolation boundary for V-247", Graph(), None, db=object())) == []
    engine = object.__new__(brief_module.BriefEngine)
    engine.graph, engine.db = Graph(), _Vault([])
    # The brief path raises, so the tag-out brief says the topology was not checked (see
    # tests/test_brief_lookups.py) instead of listing no isolation devices as if there were none.
    with pytest.raises(RuntimeError):
        asyncio.run(engine._asset_pid_topology("V-247"))


@pytest.mark.parametrize("tag, drawing, trusted", [
    ("V-247", _drawing(), True),
    ("V-247", _drawing(site=None), True),  # filed by an account with no site: nothing says it is another's
    ("V-247", _drawing(site="SITE_DEMO"), False),  # a visitor's drawing that prints a real tag
    ("V-247", _drawing(site="SITE_B"), False),  # another site's V-247
    ("V-247", _drawing(status="superseded"), False),
    ("DEMO-V-247", _drawing(site="SITE_DEMO"), True),
    ("DEMO-V-247", _drawing(site="SITE_DEMO_B"), False),  # the other showcase site's
    ("DEMO-V-247", _drawing(), False),
])
async def test_a_drawing_speaks_only_for_its_own_plants_equipment(monkeypatch, tag, drawing, trusted):
    """The graph finds drawings by the tag printed on them. A public demo drawing naming V-247, verified
    in the demo, was gate-clearing evidence and a permit's isolation list for the real V-247."""
    from api.services import topology

    async def none(_sb):
        return set()

    monkeypatch.setattr(topology, "fixture_document_ids", none)
    rows = await topology.trusted_topology(_Vault([drawing], asset_site="SITE_DEMO" if tag.startswith("DEMO-") else "SITE_A"), tag, [_element("XV-203", "isolation_valves")])
    assert bool(rows) is trusted


async def test_a_site_pinned_reader_gets_no_other_sites_topology():
    from api.routers.search import _verified_topology_evidence

    graph = _FakeGraph({"V-247": [_element("XV-203", "isolation_valves")]})
    for site, expected in (("SITE_A", 1), ("SITE_B", 0)):
        ev = await _verified_topology_evidence(
            "isolate V-247", graph, None, db=_Vault([_drawing()]),
            user={"user_id": "u", "role": "engineer", "site_id": site},
        )
        assert len(ev) == expected, site


def test_a_drawings_elements_keep_their_own_ids():
    """Two valves the model numbered alike were stored as one, so the second was never reviewed."""
    from api.services.pid import with_unique_ids

    out = with_unique_ids({"isolation_valves": [
        {"id": "V1", "tag": "XV-1"}, {"id": "V1", "tag": "XV-2"}, {"tag": "XV-3"}, {}, "XV-9", None,
    ]})
    assert [v["id"] for v in out["isolation_valves"]] == ["V1", "V1-2", "XV-3", "TOPO-isolation_valves", "XV-9"]
    assert out["equipment_nodes"] == []
    # A valve the reader returned in a shape nobody asked for is still a valve, and goes to review.
    for shape in ("XV-9", {"tag": "XV-9"}, {"XV-9": {"type": "gate"}}, {"XV-9": "gate"}, [["XV-9"]]):
        assert "XV-9" in with_unique_ids({"isolation_valves": shape})["isolation_valves"][0]["tag"]


def test_a_retried_drawing_keeps_its_edges_and_reading(monkeypatch):
    """The activity runs whole on every retry. The clock was part of each edge's id and the model was
    asked again, so one drawing left several sets of edges, and a fixed level 3 made any upload OEM-grade."""
    from workflows import document_pipeline as pipeline

    edges, readings = [], []
    store = {"quarantine_items": [], "extraction_jobs": [],
             "documents": [{"authority_level": 4, "ingested_at": "2026-12-01T00:00:00+00:00", "access_tags": {}}]}

    class SB:
        vault = type("B", (), {"download": lambda self, _p: b"img"})()

        def table(self, name):
            self.name, self.filters, self.row = name, {}, None
            q = object.__new__(SB)
            q.__dict__.update(self.__dict__)
            return q

        def select(self, *_a):
            return self

        def eq(self, column, value):
            self.filters[column] = value
            return self

        def limit(self, _n):
            return self

        def update(self, _values):
            return self

        def insert(self, row):
            self.row = row
            return self

        def execute(self):
            if self.row:
                store[self.name].append(self.row)
            found = [r for r in store[self.name] if "content" not in self.filters or r.get("content") == self.filters["content"]]
            return type("R", (), {"data": found})()

    class Graph:
        topology_node_id = staticmethod(lambda d, e: f"{d}:{e}")

        def __init__(self, _driver):
            pass

        async def merge_document_node(self, *_a):
            pass

        async def merge_concept_node(self, *_a):
            pass

        async def create_knowledge_edge(self, **edge):
            edges.append(edge)

    class Model:
        async def extract_topology(self, *_a):
            readings.append(1)
            return {"isolation_valves": [{"id": f"V{len(readings)}", "tag": "XV-1"}]}

    monkeypatch.setattr(pipeline, "_get_db", SB)
    monkeypatch.setattr(pipeline, "_get_neo4j_driver", lambda: None)
    monkeypatch.setattr("api.services.graph.GraphService", Graph)
    monkeypatch.setattr("api.services.pid.PIDService", Model)
    for _ in range(2):
        asyncio.run(pipeline.run_ocr("DOC-1", "p", "image/png", "job", "pid_drawing"))

    assert len(readings) == 1
    assert edges[0] == edges[1]
    assert edges[0]["authority_level"] == 4
    assert len(store["quarantine_items"]) == 2  # the manifest and one valve


def test_a_fixture_drawing_blast_radius_reads_unverified():
    """The fixture's edges say `verified` in the graph; its blast radius must not show them so."""
    from api.services.topology import mark_fixture_blast_radius

    def report(doc):
        return {"document_id": doc, "affected": [
            {"edge": {"relationship_type": "CONTAINS_TOPOLOGY_ELEMENT", "verification_status": "verified"}},
            {"edge": {"relationship_type": "DOCUMENTED_BY", "verification_status": "verified"}},
        ]}

    def states(r):
        return [a["edge"]["verification_status"] for a in r["affected"]]

    assert states(mark_fixture_blast_radius(report("DOC-FIX"), {"DOC-FIX"})) == ["unverified", "verified"]
    assert states(mark_fixture_blast_radius(report("DOC-REAL"), {"DOC-FIX"})) == ["verified", "verified"]
    # A failed lookup cannot tell a fixture apart, so every drawing's elements read unverified.
    assert states(mark_fixture_blast_radius(report("DOC-REAL"), None)) == ["unverified", "verified"]


async def test_a_drawing_that_prints_the_assets_alias_is_found(monkeypatch):
    """A drawing prints the plant's own tag. Only the canonical id was looked up, so a tag-out brief and
    the Copilot both missed the isolation points of an asset registered under another id."""
    from api.routers.search import _verified_topology_evidence
    from api.services import brief_engine
    from api.services.graph import GraphService

    asked = []

    class Graph:
        async def get_verified_topology_for_asset(self, tag, limit=500, aliases=(), documents=()):
            asked.append((tag, list(aliases)))
            return []

    engine = object.__new__(brief_engine.BriefEngine)
    engine.graph, engine.db = Graph(), _Vault([])
    engine.db.tables["asset_alias_map"] = [{"alias": "P-101", "canonical_asset_id": "EQ-101", "confirmed": True}]
    await engine._asset_pid_topology("EQ-101")
    known = [{"alias": "P-101", "canonical_asset_id": "EQ-101"}, {"alias": "P-9", "canonical_asset_id": "EQ-9"}]
    await _verified_topology_evidence("isolation boundary for EQ-101?", Graph(), known, db=_Vault([]))
    assert asked == [("EQ-101", ["P-101"])] * 2

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return False

        async def run(self, cypher, **params):
            async def rows(found):
                for row in found:
                    yield row
            if "wanted" in params:
                return rows([{"document_id": d, "printed": said, "statuses": states} for d, said, *states in (
                    ("D1", "P-101/102", "unverified", "verified"), ("D2", "EQ 101", "verified"), ("D3", "20-P-102", "verified"), ("D4", "P-103", "verified"),
                    ("D5", "P-102", "disputed"), ("D6", "P-102", "unverified"))])
            read.extend(params["documents"])
            return rows([])

    read = []
    await GraphService(type("D", (), {"session": lambda self, **_k: Session()})(), "neo4j").get_verified_topology_for_asset("EQ-101", aliases=["p-102"])
    assert read == ["D1", "D2"]  # what isolates it is read only from a drawing that surely names it


def test_an_unread_drawing_is_tried_again_before_the_stand_in_is_used(monkeypatch):
    """One bad moment of the vision model filed the demo drawing for good: a stored reading is reused."""
    from types import SimpleNamespace

    from temporalio.exceptions import ApplicationError

    from workflows import document_pipeline as pipeline

    inserted = []

    class DB:
        vault = SimpleNamespace(download=lambda _p: b"img")

        def table(self, name):
            self.name = name
            return self

        def insert(self, row):
            inserted.append(row)
            raise RuntimeError("stop here")

        def execute(self):
            rows = [{"authority_level": 4, "ingested_at": "2026-12-01T00:00:00+00:00", "access_tags": {}}]
            return SimpleNamespace(data=rows if self.name == "documents" else [])

        def __getattr__(self, _name):
            return lambda *_a, **_k: self

    async def unread(*_a):
        return None

    monkeypatch.setattr(pipeline, "_get_db", DB)
    monkeypatch.setattr("api.services.pid.PIDService.extract_topology", unread)
    monkeypatch.setattr(pipeline.activity, "in_activity", lambda: True)
    for attempt, error in ((1, ApplicationError), (2, ApplicationError), (3, RuntimeError)):
        monkeypatch.setattr(pipeline.activity, "info", lambda a=attempt: SimpleNamespace(attempt=a))
        with pytest.raises(error) as exc:
            asyncio.run(pipeline.run_ocr("DOC-1", "p", "image/png", "job", "pid_drawing"))
        assert not getattr(exc.value, "non_retryable", False)
        assert len(inserted) == (attempt == 3)
    assert inserted[0]["session_context"]["topology_source"] == "demo_fixture"


def test_the_demo_loader_confirms_only_its_own_drawing(monkeypatch):
    """It took every drawing in the store, so one that waited for an engineer was marked as verified."""
    from unittest.mock import AsyncMock, MagicMock

    import neo4j

    from scripts import load_demo_dataset as loader

    stored = {
        "documents": [{"document_id": "DOC-OWN", "file_name": "pid_line3_isolation_boundary.png"},
                      {"document_id": "DOC-PLANT", "file_name": "unit-4-pid.pdf"}],
        "quarantine_items": [{"content": f"PID_TOPOLOGY_MANIFEST:{d}", "session_context": {}} for d in ("DOC-OWN", "DOC-PLANT")],
    }

    class Table:
        def __init__(self, name):
            self.rows = stored[name]

        def select(self, *_a):
            return self

        def like(self, *_a):
            return self

        def in_(self, column, values):
            self.rows = [r for r in self.rows if r[column] in values]
            return self

        def execute(self):
            return type("Result", (), {"data": self.rows})()

    confirmed = []

    async def statuses(_self, _document_id):
        return {"XV-203": {}}

    async def verify(_self, document_id, _decisions, reviewer_id):
        confirmed.append(document_id)

    monkeypatch.setattr(loader, "connect", lambda: MagicMock(table=Table))
    monkeypatch.setattr(neo4j.AsyncGraphDatabase, "driver", lambda *_a, **_k: AsyncMock())
    monkeypatch.setattr(TopologyVerificationService, "element_statuses", statuses)
    monkeypatch.setattr(TopologyVerificationService, "verify_elements", verify)

    loader._verify_demo_topology()
    assert confirmed == ["DOC-OWN"]
