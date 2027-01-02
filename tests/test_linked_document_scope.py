"""Service-free: an asset-scoped search also reaches documents the graph links to that asset."""

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from qdrant_client.models import FieldCondition, Filter

from api.services.search_engine import SearchEngineService
from api.services.search_service import SearchService
from api.services.vector_store import VectorStoreService


class _Settings:
    ELASTICSEARCH_INDEX_DOCUMENTS = "docs"
    ELASTICSEARCH_INDEX_ASSETS = "assets"


async def test_es_scope_is_primary_asset_or_linked_document():
    captured = {}

    class FakeES:
        async def search(self, index, body, **kwargs):
            captured["body"] = body
            return {"hits": {"hits": []}}

    await SearchEngineService(FakeES(), _Settings()).search("seal failures", asset_id="EQ-101", document_ids=["DOC-CSV"])

    scope = captured["body"]["query"]["bool"]["must"][1]["bool"]
    assert scope["minimum_should_match"] == 1
    assert scope["should"] == [{"term": {"asset_id": "EQ-101"}}, {"terms": {"document_id": ["DOC-CSV"]}}]


class _FakeQdrant:
    def __init__(self):
        self.kwargs = {}

    async def query_points(self, **kwargs):
        self.kwargs = kwargs
        return SimpleNamespace(points=[])


def test_every_qdrant_method_the_service_calls_exists_on_the_installed_client():
    """The fakes above stand in for the client, so they cannot notice an upgrade that removes a
    method: qdrant-client 1.20 dropped `search`, and every vector search would have raised."""
    import inspect
    import re

    from qdrant_client import AsyncQdrantClient

    import api.services.vector_store as vs

    called = set(re.findall(r"self\.client\.(\w+)\(", inspect.getsource(vs)))
    assert called, "no client calls found; the pattern no longer matches the service"
    assert sorted(m for m in called if not hasattr(AsyncQdrantClient, m)) == []


async def test_qdrant_scope_is_primary_asset_or_linked_document():
    client = _FakeQdrant()
    await VectorStoreService(client, None).search("c", [0.1], asset_id="EQ-101", document_ids=["DOC-CSV"])

    scope = client.kwargs["query_filter"].must[0]
    assert isinstance(scope, Filter)
    assert [c.key for c in scope.should] == ["asset_id", "document_id"]


async def test_qdrant_without_links_keeps_the_plain_asset_filter():
    client = _FakeQdrant()
    await VectorStoreService(client, None).search("c", [0.1], asset_id="EQ-101")

    scope = client.kwargs["query_filter"].must[0]
    assert isinstance(scope, FieldCondition) and scope.key == "asset_id"


def _service(graph):
    calls = {}

    class Engine:
        async def search(self, query, **kw):
            calls["es"] = kw
            return []

    class Vector:
        async def search(self, collection, vector, **kw):
            calls.setdefault("qdrant", kw)
            return []

    class LLM:
        async def embed(self, text, task=None):
            return [0.1]

    svc = SearchService.__new__(SearchService)
    svc.engine, svc.vector, svc.graph, svc.llm, svc.db = Engine(), Vector(), graph, LLM(), None
    return svc, calls


async def test_hybrid_search_hands_graph_linked_documents_to_both_text_searches():
    class Graph:
        async def get_asset_knowledge_at(self, asset_id, **kw):
            return [
                {"edge": {"document_id": "DOC-SOP"}, "target": {}},
                {"edge": {"document_id": "DOC-CSV"}, "target": {}},
                {"edge": {"document_id": "DOC-CSV"}, "target": {}},
            ]

    svc, calls = _service(Graph())
    await svc.hybrid_search("seal failures", "docs", "EQ-101", 5, False, None, 5)

    assert calls["es"]["document_ids"] == ["DOC-CSV", "DOC-SOP"]
    assert calls["qdrant"]["document_ids"] == ["DOC-CSV", "DOC-SOP"]


def test_own_documents_rank_ahead_of_linked_ones_within_an_authority_level():
    from api.models.document import SearchResult

    def r(doc_id, asset, authority=5):
        return SearchResult(
            document_id=doc_id, asset_id=asset, document_type="shift_log", title="", snippet="",
            authority_level=authority, status="active", relevance_score=0.0, retrieval_method="exact",
        )

    svc = SearchService.__new__(SearchService)
    # The linked shift log ranks first in its source; the asset's own closeout form ranks second.
    out = svc._fuse([[r("DOC-SHIFT-LOG", None), r("DOC-CLOSEOUT", "EQ-101"), r("DOC-SOP", None, authority=4)]], 2, asset_id="EQ-101")

    # Relevance keeps the two best; within level 5 the asset's own document is listed ahead of the linked one.
    assert [x.document_id for x in out] == ["DOC-CLOSEOUT", "DOC-SHIFT-LOG"]


def test_a_relevant_low_authority_record_is_not_cut_by_better_ranked_but_less_relevant_ones():
    from api.models.document import SearchResult

    def r(doc_id, authority):
        return SearchResult(
            document_id=doc_id, asset_id="P-1", document_type="manual", title="", snippet="",
            authority_level=authority, status="active", relevance_score=0.0, retrieval_method="exact",
        )

    svc = SearchService.__new__(SearchService)
    # The failure-history card (L5) is the second most relevant of five; the limit is three.
    ranked_by_relevance = [r("DOC-MANUAL", 3), r("DOC-FAILURES", 5), r("DOC-SOP-A", 4), r("DOC-SOP-B", 4), r("DOC-SOP-C", 4)]
    out = svc._fuse([ranked_by_relevance], 3, asset_id="P-1")

    assert [x.document_id for x in out] == ["DOC-MANUAL", "DOC-SOP-A", "DOC-FAILURES"]  # kept, listed after the higher levels


def test_a_provenance_stub_never_takes_a_slot_on_its_own():
    graph = [
        {"edge": {"document_id": "DOC-REGULATION", "relationship_type": "DOCUMENTED_BY"}},   # no text hit
        {"edge": {"document_id": "DOC-CLOSEOUT", "relationship_type": "DOCUMENTED_BY"}},     # text also found it
        {"edge": {"document_id": "DOC-BULLETIN", "relationship_type": "SUPERSEDES"}},        # asserts a fact
    ]
    es = [{"document_id": "DOC-CLOSEOUT"}]

    kept = SearchService._rankable_graph_hits(graph, es, [])

    assert [h["edge"]["document_id"] for h in kept] == ["DOC-CLOSEOUT", "DOC-BULLETIN"]


async def test_graph_outage_degrades_to_primary_asset_scope():
    class DownGraph:
        async def get_asset_knowledge_at(self, asset_id, **kw):
            raise ConnectionError("aura unreachable")

    svc, calls = _service(DownGraph())
    results = await svc.hybrid_search("seal failures", "docs", "EQ-101", 5, False, None, 5)

    assert results == []
    assert calls["es"]["document_ids"] == []


# --- Time-travel: documents dated after `as_of` leave the text-search arms ------------

class _DocsTable:
    """`documents` rows by id for `corpus.document_rows`; `asset_alias_map` answers empty."""

    def __init__(self, rows):
        self.rows, self.col, self.ids, self.name = rows, None, None, None

    def table(self, name):
        self.name = name
        return self

    def select(self, *_a):
        return self

    def eq(self, *_a):
        return self

    def in_(self, col, ids):
        self.col, self.ids = col, ids
        return self

    def execute(self):
        from types import SimpleNamespace

        if self.name != "documents":
            return SimpleNamespace(data=[])
        return SimpleNamespace(data=[r for r in self.rows if r.get(self.col) in (self.ids or [])])


def _dated_service(rows):
    calls = {}
    es_hits = [{"document_id": d, "score": 1.0} for d in ("DOC-OLD", "DOC-NEW", "DOC-UNDATED")]
    qdrant_hits = [{"payload": {"document_id": d}, "score": 0.9} for d in ("DOC-OLD", "DOC-NEW", "DOC-UNDATED")]

    class Engine:
        async def search(self, query, **kw):
            calls["es_limit"] = kw["limit"]
            return list(es_hits)

    class Vector:
        async def search(self, collection, vector, **kw):
            calls["qdrant_limit"] = kw["limit"]
            return list(qdrant_hits)

    class LLM:
        async def embed(self, text, task=None):
            return [0.1]

    svc = SearchService.__new__(SearchService)
    svc.engine, svc.vector, svc.graph, svc.llm, svc.db = Engine(), Vector(), None, LLM(), _DocsTable(rows)
    return svc, calls


_ROWS = [
    {"document_id": "DOC-OLD", "file_name": "old.pdf", "occurred_at": "2024-06-01T00:00:00+00:00"},
    {"document_id": "DOC-NEW", "file_name": "new.pdf", "occurred_at": "2025-01-15T00:00:00+00:00"},
    {"document_id": "DOC-UNDATED", "file_name": "undated.pdf", "occurred_at": None},
]


async def test_time_travel_drops_documents_dated_after_as_of():
    """A question "as of 2024" could cite a 2025 bulletin: ES and Qdrant ignored `as_of`."""
    svc, calls = _dated_service(_ROWS)
    results = await svc.hybrid_search("seal", "docs", None, 5, False, datetime(2024, 12, 31, tzinfo=UTC), 6)

    ids = {r.document_id for r in results}
    assert "DOC-NEW" not in ids
    assert {"DOC-OLD", "DOC-UNDATED"} <= ids  # earlier, and unknown date, both stay
    assert calls == {"es_limit": 18, "qdrant_limit": 18}  # over-fetch so the filter cannot starve


async def test_without_as_of_nothing_is_dropped_by_date_and_no_over_fetch():
    svc, calls = _dated_service(_ROWS)
    results = await svc.hybrid_search("seal", "docs", None, 5, False, None, 6)

    assert {r.document_id for r in results} == {"DOC-OLD", "DOC-NEW", "DOC-UNDATED"}
    assert calls == {"es_limit": 6, "qdrant_limit": 6}


def _replaced(**newer):
    """DOC-OLD replaced by DOC-NEW, whose dates are given; DOC-UNDATED is an ordinary active document."""
    return [
        {"document_id": "DOC-OLD", "file_name": "old.pdf", "occurred_at": "2020-06-01T00:00:00+00:00", "status": "superseded"},
        {"document_id": "DOC-NEW", "file_name": "new.pdf", "status": "active", "version_chain": "DOC-OLD", **newer},
        {"document_id": "DOC-UNDATED", "file_name": "undated.pdf", "occurred_at": None, "status": "active"},
    ]


@pytest.mark.parametrize("as_of, newer, expected", [
    # Replaced in 2024: current in 2022, no longer current in 2025.
    (2022, {"occurred_at": "2024-01-01T00:00:00+00:00"}, {"DOC-OLD", "DOC-UNDATED"}),
    (2025, {"occurred_at": "2024-01-01T00:00:00+00:00"}, {"DOC-NEW", "DOC-UNDATED"}),
    # A replacement with no date of its own counts from the day it was filed.
    (2025, {"occurred_at": None, "ingested_at": "2024-01-01T00:00:00+00:00"}, {"DOC-NEW", "DOC-UNDATED"}),
    # Today: never the old version, even when an index copy still calls it active.
    (None, {"occurred_at": "2024-01-01T00:00:00+00:00"}, {"DOC-NEW", "DOC-UNDATED"}),
    # Nothing says when it was replaced, so nothing says it was current.
    (2022, {"occurred_at": "2024-01-01T00:00:00+00:00", "version_chain": None}, {"DOC-UNDATED"}),
])
async def test_a_past_date_brings_back_only_the_version_current_on_it(as_of, newer, expected):
    """Any past date used to bring back every superseded document, so 2025 answered from the 2020 limit."""
    svc, _ = _dated_service(_replaced(**newer))
    when = datetime(as_of, 12, 31, tzinfo=UTC) if as_of else None
    results = {r.document_id: r for r in await svc.hybrid_search("seal", "docs", None, 5, False, when, 6)}

    assert set(results) == expected
    if "DOC-OLD" in results:  # the index copies say nothing: status and date are the vault row's
        assert results["DOC-OLD"].status == "superseded" and results["DOC-OLD"].occurred_at.startswith("2020-06-01")
    assert results["DOC-UNDATED"].occurred_at is None


async def test_a_failed_replacement_lookup_leaves_the_old_version_out():
    svc, _ = _dated_service(_replaced(occurred_at="2024-01-01T00:00:00+00:00"))
    real = svc.db.execute

    def execute():
        if svc.db.col == "version_chain":
            raise RuntimeError("table unavailable")
        return real()

    svc.db.execute = execute
    results = await svc.hybrid_search("seal", "docs", None, 5, False, datetime(2022, 12, 31, tzinfo=UTC), 6)
    assert {r.document_id for r in results} == {"DOC-UNDATED"}


def test_a_date_only_as_of_means_the_end_of_that_day():
    """The Copilot's picker sends YYYY-MM-DD, which parsed to midnight and dropped that day's documents."""
    from fastapi import HTTPException

    from api.routers.assets import parse_as_of

    assert parse_as_of("2025-01-15") == datetime(2025, 1, 15, 23, 59, 59, 999999, tzinfo=UTC)
    assert parse_as_of("2025-01-15T08:30:00+00:00") == datetime(2025, 1, 15, 8, 30, tzinfo=UTC)
    assert parse_as_of(None) is None and parse_as_of("") is None
    with pytest.raises(HTTPException) as exc:
        parse_as_of("15/01/2025")
    for edge in ("0001-01-01T00:00:00+05:30", "9999-12-31T23:59:59-05:30"):  # no such moment in UTC
        with pytest.raises(HTTPException):
            parse_as_of(edge)
    assert exc.value.status_code == 422


# --- Authority comes from the vault row, never the index copy (Qdrant Cloud breach notice, 2026-12) ----

_FORGED = [
    {"document_id": "DOC-FIELD", "file_name": "field-note.pdf", "authority_level": 4},
    # DOC-ORPHAN has no row: an indexed point nothing in the vault vouches for.
]


async def test_search_ranks_and_gates_on_the_vault_level_not_the_index_copy():
    """A point whose payload was rewritten to L1 would clear the safety gate; the vault says L4."""
    svc, _ = _dated_service(_FORGED)

    async def forged(*_a, **_kw):
        return [{"payload": {"document_id": d, "authority_level": 1}, "score": 0.9} for d in ("DOC-FIELD", "DOC-ORPHAN")]

    async def forged_es(*_a, **_kw):
        return [{"document_id": "DOC-ORPHAN", "authority_level": 1, "score": 1.0}]

    svc.vector.search, svc.engine.search = forged, forged_es
    levels = {r.document_id: r.authority_level for r in await svc.hybrid_search("seal", "docs", None, 5, False, None, 6)}
    assert levels == {"DOC-FIELD": 4, "DOC-ORPHAN": 5}

    # Asking for L1 to L3 only: neither forged point may answer it, from Qdrant or from Elasticsearch.
    assert await svc.hybrid_search("seal", "docs", None, 3, False, None, 6) == []


async def test_brief_sources_take_the_vault_level():
    from api.services.brief_engine import _resolve_source_documents, _sources_from_vector

    hits = [{"payload": {"document_id": d, "authority_level": 1, "text": "x"}} for d in ("DOC-FIELD", "DOC-ORPHAN")]
    sources = await _resolve_source_documents(_DocsTable(_FORGED), _sources_from_vector(hits))
    assert {s.document_id: s.authority_level for s in sources} == {"DOC-FIELD": 4, "DOC-ORPHAN": 5}


async def test_rca_evidence_takes_the_vault_level_and_a_graph_level_survives_without_a_row(monkeypatch):
    from api.services import rca_agent
    from api.services.corpus import UNVERIFIED_AUTHORITY

    async def no_fixtures(_db):
        return set()

    monkeypatch.setattr(rca_agent, "fixture_document_ids", no_fixtures)
    agent = rca_agent.RcaAgent.__new__(rca_agent.RcaAgent)
    agent.db = _DocsTable(_FORGED)
    inv = SimpleNamespace(evidence=[])
    await agent._add_documents(inv, [
        {"document_id": "DOC-FIELD", "authority_level": UNVERIFIED_AUTHORITY},  # from Qdrant
        {"document_id": "PROMOTED-1", "authority_level": 2},  # from a graph edge: promoted knowledge has no row
    ])
    assert {e["document_id"]: e["authority_level"] for e in inv.evidence} == {"DOC-FIELD": 4, "PROMOTED-1": 2}


async def test_a_document_whose_facts_were_rejected_cannot_clear_the_safety_gate(monkeypatch):
    """The vault's level came back over the rejection, so a LOTO failure analysis could rest on it."""
    from api.services import rca_agent
    from api.services.search_service import SearchService

    def fact(doc, status):
        return {"edge": {"document_id": doc, "relationship_type": "HAS_LIMIT", "authority_level": 2, "verification_status": status}, "target": {}}

    facts = [fact("DOC-WRONG", "disputed"), fact("DOC-MIXED", "disputed"), fact("DOC-MIXED", "verified")]

    async def no_fixtures(_db):
        return set()

    async def known(_asset):
        return facts

    monkeypatch.setattr(rca_agent, "fixture_document_ids", no_fixtures)
    agent = rca_agent.RcaAgent.__new__(rca_agent.RcaAgent)
    agent.asset_id, agent.graph = "P-1", SimpleNamespace(get_asset_knowledge_at=known)
    agent.db = _DocsTable([{"document_id": d, "file_name": f"{d}.pdf", "authority_level": 2} for d in ("DOC-WRONG", "DOC-MIXED")])
    for found_first in ([], [{"document_id": "DOC-WRONG", "authority_level": 2}]):  # by a text search
        inv = SimpleNamespace(evidence=[dict(e) for e in found_first])
        await agent._tool_asset_knowledge(inv, "LOTO", None)
        assert {e["document_id"]: e["authority_level"] for e in inv.evidence} == {"DOC-WRONG": 5, "DOC-MIXED": 2}

    svc = SearchService.__new__(SearchService)
    assert [r.authority_level for r in svc._normalize_graph(facts, "P-1")] == [5, 5, 2]
