"""Writes and reads on the knowledge graph: edges, time travel, node ids and Neo4j values.

Service-free: fakes only. No stack, no secrets, no network.
"""

import asyncio
from datetime import datetime, UTC
from types import SimpleNamespace

import pytest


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
                  graph.merge_organisation_node("O"), graph.verify_limit("E"), graph.restore_document_facts([], why="W", still_wrong=[])):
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


def test_graph_service_no_longer_claims_event_nodes_are_never_written():
    import inspect

    from api.services import graph

    src = inspect.getsource(graph)
    assert "No `Event` node is ever written" not in src
    assert "merge_event_node" in src


def test_blast_radius_serialises_neo4j_temporal_values():
    """Visual pass 2026-12-01: the P&ID document's blast radius answered 500 because an edge
    carried a `neo4j.time.DateTime`, which the JSON encoder cannot serialise."""
    import json

    from neo4j.time import DateTime

    from api.services.graph import _plain

    edge = _plain({"edge_id": "E1", "valid_from": DateTime(2026, 11, 30, 10, 0, 0), "confidence": 0.9})
    assert edge["valid_from"].startswith("2026-11-30T10:00:00")
    json.dumps(edge)  # would raise on the raw DateTime
