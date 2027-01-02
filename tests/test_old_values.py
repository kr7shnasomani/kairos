"""What still uses a value that a change replaces: listed on the change, and said on the document's own page.

Service-free: fakes only. No stack, no secrets, no network.
"""

import json
from functools import partial

import pytest

from api.config import Settings
from api.routers import governance
from api.services import moc_draft, old_values
from api.services.graph import GraphService
from api.services.limits import states
from api.services.old_values import still_stated
from api.services.search_engine import SearchEngineService
from tests.fakes import ADMIN
from tests.test_limits import BULLETIN, SOP, Db, Graph, store

old_values_in = partial(old_values.old_values_in, user=ADMIN, pinned=None)
quoted_old_values = partial(old_values.quoted_old_values, user=ADMIN, pinned=None)

HYDROTEST = """Equipment: HE-301. Test pressure is 110% of the operating pressure.
Reference operating pressure
18.5 bar (per SOP-HE-GEN-11)
Calculated hydrotest pressure
20.35 bar"""
INSPECTION = "Findings for HE-301. Design/operating pressure reference 18.5 bar (per SOP on file)."
TEXTS = {
    "D-SOP": SOP, "D-OEM": BULLETIN, "D-HYDRO": HYDROTEST, "D-INSP": INSPECTION, "D-OLD": SOP,
    "D-OTHER": "HE-301 was pumped out at a flow of 18.5 m3/h. Pump seal checked at 18.5 bar.",
}


class Engine:
    def __init__(self, texts=TEXTS):
        self.held = texts

    async def texts(self, ids, _group):
        return {d: self.held[d] for d in ids if d in self.held}


class Linked(Graph):
    """The limits graph, with every document linked to HE-301."""

    async def documents_about(self, _asset):
        return [*TEXTS, "PROMOTED-1"]

    async def assets_of(self, _document):
        return ["HE-301"]


@pytest.fixture
async def change():
    graph, db = Linked(), Db(documents=[
        {"document_id": d, "file_name": f"{d.lower()}.pdf", "document_type": "procedure", "status": "superseded" if d == "D-OLD" else "active"}
        for d in TEXTS])
    await store(graph, db, "D-SOP", "18.5 bar", day="2023-09-01")
    await store(graph, db, "D-OEM", "16.2 bar", day="2026-06-01", level=3)
    return graph, db, db.rows("knowledge_conflicts")[0]


async def listed(graph, db, engine=None):
    found = await still_stated(db, graph, engine or Engine(), db.rows("knowledge_conflicts")[0])
    return found and sorted(d["document_id"] for d in found["documents"])


async def test_a_change_lists_every_current_paper_that_still_gives_the_old_value(change):
    """The test procedure sets no limit and the report only repeats one: a list of stored limits would miss both."""
    graph, db, conflict = change
    found = await still_stated(db, graph, Engine(), conflict)
    assert sorted(d["document_id"] for d in found["documents"]) == ["D-HYDRO", "D-INSP", "D-SOP"]
    assert found["value"] == "18.5 bar" and all("18.5 bar" in d["quote"] for d in found["documents"])


async def test_the_list_outlives_the_approval_and_ends_with_the_paper(change):
    graph, db, conflict = change
    conflict["status"] = "resolved"
    graph.edges[0]["open"] = False
    assert await listed(graph, db) == ["D-HYDRO", "D-INSP", "D-SOP"]
    next(d for d in db.rows("documents") if d["document_id"] == "D-SOP")["status"] = "superseded"
    assert await listed(graph, db) == ["D-HYDRO", "D-INSP"]


async def test_a_change_turned_down_or_undone_since_lists_nothing(change):
    graph, db, conflict = change
    db.rows("moc_items")[0]["status"] = "rejected"
    assert await listed(graph, db) is None
    db.rows("moc_items")[0]["status"], conflict["status"] = "approved", "resolved"
    graph.edges[1]["open"] = False  # a later change went back to 18.5 bar, which the procedure still sets
    assert await listed(graph, db) is None


async def test_a_search_index_that_is_down_is_never_an_empty_list(change):
    graph, db, conflict = change

    class Down:
        async def texts(self, *_a):
            raise ConnectionError("elasticsearch")

    assert (await still_stated(db, graph, Down(), conflict))["documents"] is None
    held = {k: v for k, v in TEXTS.items() if k != "D-INSP"}
    assert (await still_stated(db, graph, Engine(held), conflict))["unread"] == ["d-insp.pdf"]
    assert await old_values_in(db, graph, Engine({}), "D-SOP") is None


async def test_the_documents_own_page_agrees_with_the_list(change):
    graph, db, conflict = change
    flagged = [d for d in TEXTS if await old_values_in(db, graph, Engine(), d)]
    assert sorted(flagged) == await listed(graph, db)
    [said] = await old_values_in(db, graph, Engine(), "D-INSP")
    assert (said["old_value"], said["new_value"], said["conflict_id"], said["decided"]) == ("18.5 bar", "16.2 bar", conflict["conflict_id"], False)


async def test_a_paper_about_two_plants_tells_a_reader_nothing_about_the_other_plants_limits(change):
    graph, db, conflict = change
    db.tables["assets"] = [{"asset_id": "HE-301", "site_id": "SITE_B"}]
    conflict["status"] = "resolved"
    sources = [{"document_id": "D-INSP"}]
    for pinned, told in (("SITE_A", 0), ("", 0), ("SITE_B", 1), (None, 1)):
        reader = {"user": {"role": "engineer", "site_id": pinned}, "pinned": pinned}
        assert len(await old_values.old_values_in(db, graph, Engine(), "D-INSP", **reader)) == told
        assert len(await old_values.quoted_old_values(db, graph, Engine(), sources, **reader)) == told


async def test_an_answer_that_quotes_a_replaced_paper_carries_a_warning(change):
    graph, db, conflict = change
    sources = [{"document_id": "D-SOP", "title": "sop.pdf"}, {"document_id": "D-OEM", "title": "oem.pdf"}, {"document_id": None}]
    assert await quoted_old_values(db, graph, Engine(), sources) == []  # still open: the conflict notice covers it
    conflict["status"] = "resolved"
    graph.edges[0]["open"] = False
    [said] = await quoted_old_values(db, graph, Engine(), sources)
    assert (said["title"], said["old_value"], said["new_value"]) == ("sop.pdf", "18.5 bar", "16.2 bar")
    assert await quoted_old_values(db, graph, Engine({}), sources) is None  # not checked is not "none"
    assert await quoted_old_values(db, None, Engine(), sources) is None


async def test_on_the_administrative_track_the_side_that_loses_is_the_old_one():
    graph, db = Linked(), Db(documents=[{"document_id": d, "file_name": d, "status": "active"} for d in ("D-SOP", "D-OEM")])
    await store(graph, db, "D-OEM", "6 months", level=3, day="2025-01-01", parameter="CLEANING_INTERVAL")
    await store(graph, db, "D-SOP", "12 months", day="2026-01-01", parameter="CLEANING_INTERVAL")
    engine = Engine({"D-OEM": "Cleaning interval is 6 months.", "D-SOP": "Schedule cleaning every 12 months."})
    assert await listed(graph, db, engine) == ["D-SOP"]


@pytest.mark.parametrize("text, name, value, found", [
    ("Stroke test every 12 months.", "STROKE_TEST_INTERVAL", "1 year", True),
    ("Bench test every 12 months.", "STROKE_TEST_INTERVAL", "12 months", False),
    ("Discharge temperature trip 130 degC.", "DISCHARGE_TEMPERATURE_TRIP", "125 degC", False),
    ("Limit the loading rate to 180 m3/h.", "max_loading_rate", "180 m3/h", True),
    ("Working range 12 - 18.5 bar, operating pressure.", "MAX_OPERATING_PRESSURE", "18.5 bar", True),
])
def test_a_value_counts_only_beside_the_name_of_its_limit(text, name, value, found):
    assert bool(states(text, name, value)) is found


# --- where it shows ------------------------------------------------------------------------------


@pytest.fixture
def served(change, monkeypatch):
    graph, db, conflict = change

    async def blast(_document):
        return {"document_id": _document, "affected_count": 0, "affected": []}

    graph.get_blast_radius = blast
    monkeypatch.setattr(governance, "GraphService", lambda _driver: graph)
    monkeypatch.setattr(governance, "SearchEngineService", lambda *_a: Engine())
    return graph, db, conflict


async def test_the_conflict_and_its_change_show_the_same_list(served):
    graph, db, conflict = served
    await store(graph, db, "D-NOTE", "18.5 bar")  # an approved field note: no file to replace, so not in the list
    seen = await governance.get_conflict(conflict["conflict_id"], ADMIN, db, None, None, Settings())
    moc = await governance.get_moc_item(db.rows("moc_items")[0]["moc_id"], ADMIN, db, None, None, Settings())
    assert seen["still_stated"] == moc["still_stated"] and len(moc["still_stated"]["documents"]) == 3
    # Said once: a document in the list is not repeated beside the value.
    assert [d["document_id"] for d in seen["conflict"]["source_a"]["also"]] == ["D-NOTE"]


async def test_the_drafted_change_covers_the_papers_on_the_list(served, monkeypatch):
    _, db, _ = served
    asked = []

    class Llm:
        def __init__(self, *_a):
            pass

        async def _synthesize_cascade(self, prompt, _context):
            asked.append(json.dumps(prompt, default=str))
            return {"answer": '{"summary": "s", "changes": [{"document_id": "D-HYDRO", "cited": ["D-OEM"]}]}', "model": "m"}

    class Store:
        def __init__(self, *_a, **_k):
            pass

        async def document_text(self, _collection, _document):
            return "opening"

    monkeypatch.setattr(governance, "LLMService", Llm)
    monkeypatch.setattr(governance, "VectorStoreService", Store)
    out = await governance.draft_moc(db.rows("moc_items")[0]["moc_id"], db, None, Settings(), None, None, ADMIN)
    assert [c["document_id"] for c in out["draft"]["changes"]] == ["D-HYDRO"]
    assert "Reference operating pressure 18.5 bar" in asked[0]


def test_one_prompt_never_takes_more_documents_than_it_can_hold():
    assert moc_draft._MOST_DRAFTED * 2000 <= 40_000


# --- the stores ----------------------------------------------------------------------------------


async def test_the_full_text_is_read_from_the_plants_own_index():
    class Client:
        async def search(self, **kw):
            self.asked = kw
            return {"hits": {"hits": [{"_id": "A", "_source": {"content": "text"}}]}}

    client = Client()
    engine = SearchEngineService(client, Settings())
    assert await engine.texts(["A", "B", "C"], "demo") == {"A": "text"} and client.asked["index"].endswith("_demo")
    assert client.asked["body"]["size"] == 3  # ten is the default, and the rest would read as "not in the index"
    assert await engine.texts([], None) == {}


async def test_a_link_a_reviewer_marked_wrong_does_not_count():
    seen = []

    class Rows:
        def __init__(self, rows):
            self.rows = iter(rows)

        def __aiter__(self):
            return self

        async def __anext__(self):
            try:
                return next(self.rows)
            except StopIteration:
                raise StopAsyncIteration from None

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_a):
            return None

        async def run(self, cypher, **_kw):
            seen.append(cypher)
            return Rows([{"document_id": "D", "asset_id": "HE-301"}])

    class Driver:
        def session(self, **_kw):
            return Session()

    graph = GraphService(Driver())
    assert await graph.documents_about("HE-301") == ["D"] and await graph.assets_of("D") == ["HE-301"]
    assert all("<> 'disputed'" in c for c in seen)


@pytest.mark.parametrize(("parameter", "value", "text"), [
    ("MAX_TEMPERATURE", "130 \u00b0C", "HE-301 must not get hotter than 130 \u00b0C."),
    ("MAX_CLOSING_TIME", "8 seconds", "XV-1102 must close within 8 seconds."),
])
def test_a_sentence_that_does_not_name_the_limit_still_gives_it(parameter, value, text):
    assert states(text, parameter, value)


async def test_a_value_replaced_twice_names_the_one_in_force_now(change):
    graph, db, conflict = change
    for e in graph.edges:
        e["open"] = False
    conflict["status"] = "resolved"
    await store(graph, db, "D-NEW", "12 bar", day="2026-08-01", level=2)
    found = await quoted_old_values(db, graph, Engine(), [{"document_id": "D-SOP"}])
    assert [(w["old_value"], w["new_value"]) for w in found] == [("18.5 bar", "12 bar")]


def test_a_memo_that_tells_what_the_value_was_does_not_still_give_it():
    assert not states("The maximum temperature of HE-301 was lowered from 150 \u00b0C to 130 \u00b0C.", "MAX_TEMPERATURE", "150 \u00b0C")


async def test_a_value_a_reviewer_refused_is_named_where_its_document_still_gives_it(change):
    """An answer gave a refused 88.8 bar with no warning: only replaced values were looked for."""
    graph, db, _ = change
    db.table("quarantine_items").insert({"item_id": "i-1", "asset_id": "HE-301", "review_status": "disputed", "session_context": {
        "document_id": "D-HYDRO", "limit": {"parameter": "MAX_OPERATING_PRESSURE", "value": "88.8 bar", "quote": "88.8 bar"}}}).execute()
    [refused] = [v for v in await old_values_in(db, graph, Engine(), "D-HYDRO") if v.get("refused")]
    assert (refused["old_value"], refused["conflict_id"], refused["decided"]) == ("88.8 bar", None, True) and refused["new_value"] == "16.2 bar"

    await graph.dispute_document_facts("D-OEM", ["HE-301"], "u-9")
    [marked] = [v for v in await old_values_in(db, graph, Engine(), "D-OEM") if v.get("refused")]
    assert (marked["old_value"], marked["new_value"], marked["decided"]) == ("16.2 bar", "18.5 bar", True)
    # Accepted from another paper since: nothing to warn about.
    await store(graph, db, "D-NEW", "16.2 bar", level=3)
    assert not [v for v in await old_values_in(db, graph, Engine(), "D-OEM") if v.get("refused")]
