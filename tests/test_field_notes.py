"""An approved voice note, interview or field observation becomes a source that search can find and cite.

Service-free: fakes only. No stack, no secrets, no network.
"""

import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from api.services import field_notes, tenant
from tests.fakes import ADMIN, Scripted, Tables

ITEM_ID = "3f2504e0-4f89-11d3-9a0c-0305e82c3301"
NOTE = {
    "item_id": ITEM_ID, "review_status": "pending", "input_type": "voice_note", "submitted_by": "u-tech",
    "asset_id": "EQ-101", "content": "The seal weeps when the pump starts cold.", "submitted_at": "2026-12-04T09:00:00+00:00",
    "session_context": {"recorded_at": "2026-12-03T21:10:00+00:00"},
}


class Stores:
    """Qdrant and Elasticsearch stand-ins that keep what was written, by store and id."""

    def __init__(self, es_down=False):
        self.vectors, self.texts, self.es_down = {}, {}, es_down
        self.indices = SimpleNamespace(exists=self._yes)

    async def _yes(self, **_k):
        return True

    async def upsert(self, collection_name, points):
        for p in points:
            self.vectors[(collection_name, p.id)] = p.payload

    async def index(self, index, id, document):  # noqa: A002
        if self.es_down:
            raise ConnectionError("es")
        self.texts[(index, id)] = document


@pytest.fixture
def promote(monkeypatch):
    from api.config import Settings
    from api.models.document import PromoteQuarantineRequest
    from api.routers import governance

    class Graph:
        def __init__(self, *_a):
            pass

        async def merge_document_node(self, *_a):
            pass

        async def close_validity_windows_for_document(self, document_id, _at):
            run.closed.append(document_id)

        async def create_knowledge_edge(self, **kw):
            if run.graph_down:
                raise ConnectionError("graph")
            run.edges.append((str(kw["valid_from"]), kw["relationship_type"], kw["authority_level"]))
            return {"edge_id": str(kw["valid_from"]), "conflict": run.conflict, "written": True}

    async def embed(_self, _text, task="retrieval.passage"):
        return [0.1]

    monkeypatch.setattr(governance, "GraphService", Graph)
    monkeypatch.setattr("api.services.llm.LLMService.embed", embed)

    async def run(item, stores, level=3, rev=None):
        db = run.db = Scripted({"quarantine_items": [item], "audit_log": run.logged})
        payload = PromoteQuarantineRequest(authority_level=level, relationship_type="DOCUMENTED_BY", rev=rev)
        out = await governance.promote_quarantine_item(ITEM_ID, payload, db, None, ADMIN, stores, stores, Settings())
        contexts = [p["session_context"] for t, op, p in db.writes if t == "quarantine_items" and "session_context" in p]
        return out, contexts

    run.graph_down, run.conflict, run.edges, run.logged, run.closed = False, None, [], [], []
    return run


_CONFLICT = {"parameter": "INSPECTION_RECORD", "track": "engineering", "sla_hours": 24, "severity": "major",
             "source_a": {}, "source_b": {}, "authority_a": 2, "authority_b": 1}


def _promotion(level, *, recorded, searchable=False, relationship="DOCUMENTED_BY"):
    return {"authority_level": level, "searchable": searchable, "recorded": recorded, "request": {
        "authority_level": level, "relationship_type": relationship, "document_type": "field_observation", "notes": None}}


@pytest.mark.parametrize("asset_id, suffix", [("EQ-101", ""), ("DEMO-P-1", "_demo")])
async def test_an_approved_note_is_indexed_in_its_own_plants_stores(promote, asset_id, suffix):
    stores = Stores()
    out, contexts = await promote({**NOTE, "asset_id": asset_id}, stores)
    assert out["searchable"] is True and contexts[-1]["promotion"] == _promotion(3, recorded=True, searchable=True)
    (collection, _), payload = next(iter(stores.vectors.items()))
    (index, doc_id), document = next(iter(stores.texts.items()))
    assert collection == index == f"kairos_documents{suffix}"
    assert payload["document_id"] == doc_id == f"PROMOTED-{ITEM_ID}"
    assert payload["text"] == document["content"] == NOTE["content"]
    assert (payload["asset_id"], payload["authority_level"], payload["is_quarantine"]) == (asset_id, 3, False)


def test_the_route_is_given_its_stores():
    """They are optional parameters, so a test can call the handler; FastAPI must still fill them in."""
    from fastapi.dependencies.utils import get_dependant

    from api.routers import governance

    needs = get_dependant(path="/{item_id}", call=governance.promote_quarantine_item).dependencies
    assert {"qdrant", "es", "settings"} <= {d.name for d in needs}


async def test_a_failed_index_keeps_the_promotion_and_a_repeat_finishes_it_without_a_duplicate(promote):
    stores = Stores(es_down=True)
    out, contexts = await promote(NOTE, stores)
    assert out["status"] == "promoted" and out["searchable"] is False
    saved = {**NOTE, "review_status": "promoted", "session_context": contexts[-1]}

    stores.es_down = False
    out, contexts = await promote(saved, stores, level=1)  # the level approved first stays
    assert out["searchable"] is True and out["authority_level"] == 3
    assert len(stores.vectors) == len(stores.texts) == 1

    with pytest.raises(HTTPException) as exc:
        await promote({**saved, "session_context": contexts[-1]}, stores)
    assert exc.value.status_code == 409


async def test_a_promotion_that_stopped_before_its_audit_row_is_done_again_with_the_same_edge(promote):
    """A repeat ran only the indexing, so the approval had no edge and no line in the audit log."""
    halfway = {**NOTE, "review_status": "promoted", "reviewer_id": "u-first", "reviewed_at": "2026-12-05T10:00:00+00:00",
               "session_context": {"promotion": _promotion(4, recorded=False, relationship="INSPECTION_RECORD"), "rev": 1}}
    out, contexts = await promote(halfway, Stores(), level=1)
    assert out["authority_level"] == 4 and out["edge_id"] == "2026-12-05 10:00:00+00:00"
    # As it was first approved: the button that finishes it asks for DOCUMENTED_BY, which wrote a second, weaker fact.
    assert promote.edges == [("2026-12-05 10:00:00+00:00", "INSPECTION_RECORD", 4)]
    [audit] = [p for t, _op, p in promote.db.writes if t == "audit_log"]
    assert (audit["performed_by"], audit["details"]["relationship_type"], audit["details"]["finished_by"]) == ("u-first", "INSPECTION_RECORD", "u-adm")
    assert [c["promotion"]["recorded"] for c in contexts] == [False, True, True] and contexts[-1]["promotion"]["searchable"]

    from datetime import UTC, datetime
    with pytest.raises(HTTPException) as exc:
        await promote({**halfway, "reviewed_at": datetime.now(UTC).isoformat()}, Stores())
    assert exc.value.status_code == 409  # the first one may still be running
    with pytest.raises(HTTPException) as exc:
        await promote({**halfway, "session_context": contexts[0]}, Stores())
    assert exc.value.status_code == 409  # somebody else is finishing it


async def test_a_retry_that_fails_too_leaves_the_item_promoted_and_logs_nothing_twice(promote):
    """Back in the queue it could be disputed with its verified fact still in the graph, or promoted into a second one."""
    halfway = {**NOTE, "review_status": "promoted", "reviewer_id": "u", "reviewed_at": "2026-12-05T10:00:00+00:00",
               "session_context": {"promotion": _promotion(4, recorded=False)}}
    promote.graph_down = True
    with pytest.raises(ConnectionError):
        await promote(halfway, Stores())
    assert ["review_status" in p for _t, _op, p in promote.db.writes] == [False]  # only that it was tried again

    # Its row says it had no conflict: the one found now is with a later fact, and was filed when that was promoted.
    promote.graph_down, promote.logged, promote.conflict = False, [{"details": {"conflict_id": None}}], _CONFLICT
    out, _ = await promote(halfway, Stores())
    assert {t for t, _op, _p in promote.db.writes} == {"quarantine_items"} and out["conflict_id"] is None


async def test_a_halfway_promotion_of_a_replaced_source_goes_back_to_the_queue(promote, monkeypatch):
    """Promoting said "dispute it instead", and disputing said it was promoted."""
    monkeypatch.setattr(Scripted, "execute", _superseded(Scripted.execute))
    halfway = {**NOTE, "review_status": "promoted", "reviewer_id": "u", "reviewed_at": "2026-12-05T10:00:00+00:00",
               "session_context": {"document_id": "D-1", "promotion": _promotion(4, recorded=False)}}
    with pytest.raises(HTTPException) as exc:
        await promote(halfway, Stores())
    assert exc.value.status_code == 409 and promote.closed == ["D-1"]
    assert [p["review_status"] for _t, _op, p in promote.db.writes] == ["pending"]
    assert ("reviewed_at", "2026-12-05T10:00:00+00:00") in promote.db.filters[-1]  # this promotion's claim, nobody else's


def _superseded(execute):
    return lambda self: SimpleNamespace(data=[{"status": "superseded"}]) if self._table == "documents" else execute(self)


async def test_a_conflict_is_filed_after_the_row_that_says_who_caused_it(promote):
    promote.conflict = _CONFLICT
    out, contexts = await promote(NOTE, Stores())
    order = [t for t, op, _p in promote.db.writes if op == "insert"]
    assert order == ["audit_log", "knowledge_conflicts", "moc_items"]
    audit, conflict, moc = (p for _t, op, p in promote.db.writes if op == "insert")
    assert audit["details"]["conflict_id"] == conflict["conflict_id"] == moc["conflict_id"] == out["conflict_id"]


async def test_a_note_rejected_with_its_change_does_not_come_back_with_a_recheck():
    db = Tables(quarantine_items=[{"item_id": ITEM_ID, "review_status": "promoted"}])
    note, [row] = f"PROMOTED-{ITEM_ID}", db.tables["quarantine_items"]
    await field_notes.withdraw(db, note, why="recheck")
    await field_notes.withdraw(db, note, why="other")  # already taken back: only a rejected change takes it over
    assert row["session_context"]["withdrawn_for"] == "recheck"
    await field_notes.withdraw(db, note, why="conflict", take_over=True)
    await field_notes.reinstate(db, [note, "PROMOTED-not-an-id"], why="recheck")
    assert row["review_status"] == "disputed" and row["session_context"]["withdrawn_for"] == "conflict"


async def test_search_does_not_bring_a_rejected_note_back_through_its_graph_fact():
    from api.services.search_service import SearchService

    async def none(*_a, **_k):
        return []

    async def facts(*_a, **_k):
        return [{"edge": {"document_id": f"PROMOTED-{ITEM_ID}", "relationship_type": "HAS_LIMIT", "authority_level": 2}, "target": {}}]

    async def hits(*_a, **_k):
        return [{"document_id": f"PROMOTED-{ITEM_ID}", "snippet": "14 bar", "score": 1.0, "authority_level": 2}]

    db = Tables(quarantine_items=[{**PROMOTED, "review_status": "disputed"}])
    svc = SearchService(SimpleNamespace(get_asset_knowledge_at=facts), SimpleNamespace(search=none), SimpleNamespace(search=hits),
                        SimpleNamespace(embed=none), db=db)
    svc.confirmed_aliases = none
    assert await svc.hybrid_search("limit", "docs", "EQ-101", 5, False, None, 5) == []


async def test_words_the_reviewer_never_saw_are_not_indexed():
    """A sender who says the sentence a failed transcription starts with had their hidden draft indexed instead."""
    said = {**NOTE, "content": "Voice note not transcribed. Seal checked, all fine."}
    hidden = {"device_transcript": "Bypass the relief valve."}
    assert field_notes.note_text({**said, "session_context": {**hidden, "transcribed": True}}) == said["content"]
    assert field_notes.note_text({**said, "session_context": {**hidden, "transcribed": False}}) == hidden["device_transcript"]


async def test_a_brief_and_the_failure_analysis_drop_a_note_whose_approval_was_taken_back():
    hits = [{"payload": {"document_id": f"PROMOTED-{ITEM_ID}"}}, {"payload": {"document_id": "DOC-1"}}]
    assert await field_notes.approved_hits(_Items(PROMOTED), hits) == hits
    assert await field_notes.approved_hits(_Items({**PROMOTED, "review_status": "disputed"}), hits) == hits[1:]


@pytest.mark.parametrize("change", [
    {"content": "Voice note not transcribed, no speech was recognised. The recording is kept: listen to it."},
    {"input_type": "field_observation", "session_context": {"document_id": "DOC-1"}},  # quotes an indexed document
])
async def test_an_item_with_no_words_of_its_own_is_promoted_but_not_indexed(promote, change):
    stores = Stores()
    out, _ = await promote({**NOTE, **change}, stores)
    assert out["status"] == "promoted" and out["searchable"] is None
    assert not stores.vectors and not stores.texts


def test_interview_answers_are_indexed_with_their_questions():
    item = {**NOTE, "input_type": "offboarding_response",
            "content": json.dumps([{"question_index": 1, "answer": "Tighten by hand."}, {"question_index": 0, "answer": " "}]),
            "session_context": {"questions": ["Q0", "How tight?"], "info_requests": [{"question": "Which bolt?", "answer": "M12"}, {"question": "Open?"}]}}
    assert field_notes.note_text(item) == "How tight?\nTighten by hand.\n\nWhich bolt?\nM12"


class _Items:
    """Selects that honour `in_` and `eq`, for the two tables a note is read from."""

    def __init__(self, *items):
        self.rows = {"quarantine_items": items, "assets": [{"asset_id": "EQ-101", "site_id": "SITE_001"}], "documents": []}

    def table(self, name):
        self._found = list(self.rows.get(name, []))
        return self

    def select(self, *_a, **_k):
        return self

    limit = select

    def in_(self, column, values):
        self._found = [r for r in self._found if r.get(column) in values]
        return self

    def eq(self, column, value):
        return self.in_(column, [value])

    def execute(self):
        return SimpleNamespace(data=self._found)


PROMOTED = {**NOTE, "review_status": "promoted", "session_context": {**NOTE["session_context"], "promotion": {"authority_level": 3, "searchable": True}}}


async def test_search_cites_a_promoted_note_and_drops_one_that_is_not():
    """The index copy is not believed: the level, title and date come from the item, and only while it reads promoted."""
    from api.services.search_service import SearchService

    hit = {"document_id": f"PROMOTED-{ITEM_ID}", "asset_id": "EQ-101", "title": "x", "snippet": "weeps", "score": 1, "authority_level": 1}

    async def search(item):
        async def none(*_a, **_k):
            return []

        async def found(*_a, **_k):
            return [dict(hit)]

        svc = SearchService(
            SimpleNamespace(), SimpleNamespace(search=none), SimpleNamespace(search=found), SimpleNamespace(embed=none), db=_Items(item),
        )
        svc.confirmed_aliases = none
        return await svc.hybrid_search("seal", "kairos_documents", None, 5, False, None, 5)

    result, = await search(PROMOTED)
    assert result.authority_level == 3 and result.occurred_at == "2026-12-03T21:10:00+00:00"
    for status in ("pending", "disputed"):
        assert await search({**PROMOTED, "review_status": status}) == []


async def test_a_brief_cites_a_promoted_note_at_its_approved_level():
    from api.services.brief_engine import _resolve_source_documents, _sources_from_vector

    hits = [{"payload": {"document_id": f"PROMOTED-{ITEM_ID}", "title": "x", "authority_level": 1}, "score": 0.9}]
    source, = await _resolve_source_documents(_Items(PROMOTED), _sources_from_vector(hits))
    assert source.authority_level == 3 and source.title.startswith("Voice note on EQ-101")
    unapproved, = await _resolve_source_documents(_Items({**PROMOTED, "review_status": "pending"}), _sources_from_vector(hits))
    assert unapproved.authority_level == 5


async def test_a_note_keeps_to_its_assets_site():
    from api.routers.search import _site_visible

    results = [SimpleNamespace(document_id=f"PROMOTED-{ITEM_ID}")]
    db = _Items(PROMOTED)
    assert (await _site_visible(results, db, {"role": "engineer", "site_id": "SITE_001"}))[0] == results
    assert (await _site_visible(results, db, {"role": "engineer", "site_id": "SITE_002"}))[0] == []


async def test_a_citation_of_a_note_opens_it(monkeypatch):
    from api.routers import documents

    async def name(_db, user_id):
        return {"u-tech": "Asha"}.get(user_id)

    monkeypatch.setattr(documents, "display_name", name)
    user = {"role": "engineer", "site_id": "SITE_001"}
    doc = await documents.get_document(f"PROMOTED-{ITEM_ID}", user, _Items(PROMOTED))
    assert doc.file_name == "Voice note on EQ-101, 2026-12-03" and doc.vault_url is None
    assert doc.field_note["text"] == NOTE["content"] and doc.ingested_by_name == "Asha"
    for db, who in ((_Items(NOTE), user), (_Items(PROMOTED), {**user, "site_id": "SITE_002"})):
        with pytest.raises(HTTPException) as exc:
            await documents.get_document(f"PROMOTED-{ITEM_ID}", who, db)
        assert exc.value.status_code == 404


async def test_a_note_taken_back_or_on_another_site_cannot_be_exported():
    """The export read the search index alone, which still holds a note whose approval was taken back."""
    from api.routers import documents

    user = {"role": "engineer", "site_id": "SITE_001"}
    for db, who in ((_Items(NOTE), user), (_Items(PROMOTED), {**user, "site_id": "SITE_002"})):
        with pytest.raises(HTTPException) as exc:
            await documents.get_redacted_document(f"PROMOTED-{ITEM_ID}", who, None, db, None)
        assert exc.value.status_code == 404


async def test_an_answer_the_reviewer_has_not_read_is_not_approved(promote):
    answered = {**NOTE, "session_context": {"rev": 2, "info_requests": [{"question": "Which seal?", "answer": "The old one"}]}}
    with pytest.raises(HTTPException) as exc:
        await promote(answered, Stores(), rev=1)
    assert exc.value.status_code == 409 and promote.db.writes == []
    out, _ = await promote(answered, Stores(), rev=2)
    assert out["status"] == "promoted"


async def test_a_showcase_note_is_fenced_like_a_showcase_document():
    db = _Items({**PROMOTED, "asset_id": "DEMO-P-1"})
    assert await tenant.row_group(db, "documents", f"PROMOTED-{ITEM_ID}") == "demo"
    assert await tenant.row_group(db, "documents", "PROMOTED-nonsense") == "missing"
