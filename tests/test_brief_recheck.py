"""A brief reported as incorrect puts one item in front of a reviewer, whose answer changes what the cited
facts count for; and a reviewer's question reaches the person who sent an item, and comes back answered.

Service-free: fakes only. No stack, no secrets, no network.
"""

import copy
import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from api.models.document import AnswerInfoRequest, RequestQuarantineInfoRequest, SettleRecheckRequest
from api.routers import elicitation, governance
from api.services import brief_engine, brief_recheck, info_requests, tenant
from api.services.brief_recheck import queue_recheck
from api.utils import undo
from tests.fakes import ADMIN, Tables, TableQuery


BRIEF = {
    "brief_id": "B-1", "headline": "P-101: 2 knowledge records on file", "asset_id": "P-101", "work_order_id": "WO-1",
    "sources": [{"document_id": "DOC-A", "title": "Seal bulletin.pdf"}, {"document_id": "DOC-A"}, {"document_id": "DOC-B"}],
}
REVIEWER = {"user_id": "u-rel", "role": "reliability"}


class Graph:
    calls: list = []
    restored: list = []
    down: tuple = ()

    def __init__(self, _driver):
        pass

    async def dispute_document_facts(self, document_id, asset_ids, user_id, *, why, **_k):
        Graph.calls.append((document_id, asset_ids, user_id))
        if document_id in Graph.down:
            raise ConnectionError("graph")
        return [{"edge_id": f"e-{document_id}", "was": "verified"}]

    async def limits_in_force(self, _asset_id):
        return []

    async def restore_document_facts(self, asset_ids, *, why, still_wrong):
        Graph.restored.append((asset_ids, why, still_wrong))


@pytest.fixture
def graph(monkeypatch):
    Graph.calls, Graph.restored, Graph.down = [], [], ()
    monkeypatch.setattr(governance, "GraphService", Graph)
    monkeypatch.setattr(undo, "WAITS_S", (0, 0, 0, 0))
    return Graph


async def test_reports_on_one_brief_share_one_item():
    db = Tables()
    first = await queue_recheck(db, BRIEF, "u-1", "Wrong seal")
    assert await queue_recheck(db, BRIEF, "u-2", "Torque is out of date") == first
    assert await queue_recheck(db, BRIEF, "u-2", "Torque is out of date") == first  # sent twice

    [item] = db.tables["quarantine_items"]
    context = item["session_context"]
    assert item["submitted_by"] == "u-1" and item["asset_id"] == "P-101"
    assert "P-101: 2 knowledge records on file" in item["content"] and "Torque is out of date" in item["content"]
    assert [r["note"] for r in context["reports"]] == ["Wrong seal", "Torque is out of date"]
    assert context["sources"] == [
        {"document_id": "DOC-A", "title": "Seal bulletin.pdf"}, {"document_id": "DOC-B", "title": "DOC-B"}]


async def test_a_recheck_without_equipment_belongs_to_the_site_of_its_brief():
    """A shift handover's report went to every plant's reviewers, who could settle it."""
    handover = {**BRIEF, "asset_id": None, "ptw_id": None}
    db = Tables(operational_events=[{"event_id": "ev-9", "site_id": "SITE_001"}])
    await queue_recheck(db, {**handover, "trigger_event_id": "ev-9"}, "u-1", "Wrong")
    await queue_recheck(db, {**handover, "brief_id": "B-2", "trigger_event_id": None, "recipient_user_id": "site-SITE_002"}, "u-1", "Wrong")
    assert [i["session_context"]["site_id"] for i in db.tables["quarantine_items"]] == ["SITE_001", "SITE_002"]


async def test_a_report_after_the_check_opens_a_new_item(graph):
    db = Tables()
    first = await queue_recheck(db, BRIEF, "u-1", None)
    await governance.settle_brief_recheck(first, SettleRecheckRequest(), db, None, REVIEWER)
    second = await queue_recheck(db, BRIEF, "u-1", None)
    assert second != first and len(db.tables["quarantine_items"]) == 2


async def test_two_first_reports_at_once_still_make_one_item(monkeypatch):
    from postgrest.exceptions import APIError

    db = Tables()
    insert = TableQuery.insert

    def taken_meanwhile(query, row):
        monkeypatch.setattr(TableQuery, "insert", insert)
        insert(query, {**row, "session_context": {**row["session_context"], "reports": [{"by": "u-1", "note": "First", "at": ""}]}}).execute()
        raise APIError({"code": "23505", "message": "duplicate key"})

    monkeypatch.setattr(TableQuery, "insert", taken_meanwhile)
    await queue_recheck(db, BRIEF, "u-2", "Second")
    [item] = db.tables["quarantine_items"]
    assert [r["note"] for r in item["session_context"]["reports"]] == ["First", "Second"]


async def test_a_permit_recheck_covers_the_whole_boundary():
    db = Tables(operational_events=[{"event_id": "E-1", "payload": {"asset_ids": ["P-101", "V-247"]}}])
    await queue_recheck(db, {**BRIEF, "ptw_id": "PTW-1", "trigger_event_id": "E-1"}, "u-1", None)
    assert db.tables["quarantine_items"][0]["session_context"]["asset_ids"] == ["P-101", "V-247"]


async def test_naming_a_wrong_document_disputes_its_facts_and_only_its(graph):
    db = Tables()
    item_id = await queue_recheck(db, BRIEF, "u-1", "Wrong seal")
    out = await governance.settle_brief_recheck(
        item_id, SettleRecheckRequest(wrong_document_ids=["DOC-A"], note="Superseded seal"), db, None, REVIEWER)

    assert out["facts_disputed"] == 1 and graph.calls == [("DOC-A", ["P-101"], "u-rel")]
    [item] = db.tables["quarantine_items"]
    assert item["review_status"] == "archived" and item["session_context"]["outcome"] == {
        "wrong_document_ids": ["DOC-A"], "note": "Superseded seal", "facts_disputed": 1, "limits_kept": 0}  # what the page says about it
    audit = db.tables["audit_log"][0]
    assert audit["action"] == "brief_recheck_settled" and audit["details"]["facts"] == [{"edge_id": "e-DOC-A", "was": "verified"}]


async def test_a_brief_that_was_right_changes_no_fact(graph):
    db = Tables()
    item_id = await queue_recheck(db, BRIEF, "u-1", None)
    out = await governance.settle_brief_recheck(item_id, SettleRecheckRequest(), db, None, REVIEWER)
    assert out["facts_disputed"] == 0 and graph.calls == []


async def test_a_wrong_approved_note_is_taken_out_of_search(graph):
    """Its item stayed approved, so search and the Copilot went on citing what a reviewer had called wrong."""
    notes = [str(uuid.uuid4()), str(uuid.uuid4())]
    db = Tables(quarantine_items=[{"item_id": n, "review_status": "promoted"} for n in notes])
    item_id = await queue_recheck(db, {**BRIEF, "sources": [{"document_id": f"PROMOTED-{notes[0]}"}]}, "u-1", None)
    await governance.settle_brief_recheck(item_id, SettleRecheckRequest(wrong_document_ids=[f"PROMOTED-{notes[0]}"]), db, None, REVIEWER)
    assert [r["review_status"] for r in db.tables["quarantine_items"]] == ["disputed", "promoted", "archived"]


async def test_a_recheck_the_graph_could_not_finish_goes_back_to_the_queue(graph):
    db = Tables()
    item_id = await queue_recheck(db, BRIEF, "u-1", "Wrong seal")
    answer = SettleRecheckRequest(wrong_document_ids=["DOC-A"])
    graph.down = ("DOC-A",)
    with pytest.raises(ConnectionError):
        await governance.settle_brief_recheck(item_id, answer, db, None, REVIEWER)
    [item] = db.tables["quarantine_items"]
    assert item["review_status"] == "pending" and not item["session_context"]["outcome"]
    graph.down = ()
    with pytest.raises(HTTPException) as exc:
        await governance.settle_brief_recheck(item_id, answer, db, None, REVIEWER)
    assert exc.value.status_code == 409  # the item moved on since this reviewer opened it
    answer.rev = item["session_context"]["rev"]
    assert (await governance.settle_brief_recheck(item_id, answer, db, None, REVIEWER))["facts_disputed"] == 1


async def test_a_second_answer_puts_back_what_a_failed_first_one_had_marked(graph):
    """The first answer marked a note and stopped at the next document. "The brief was right" then left it disputed."""
    note, other = str(uuid.uuid4()), str(uuid.uuid4())
    db = Tables(quarantine_items=[{"item_id": note, "review_status": "promoted"},
                              {"item_id": other, "review_status": "disputed", "session_context": {"withdrawn_for": "another review"}}])
    cited = [f"PROMOTED-{note}", f"PROMOTED-{other}", "DOC-B"]
    item_id = await queue_recheck(db, {**BRIEF, "sources": [{"document_id": d} for d in cited]}, "u-1", None)
    graph.down = ("DOC-B",)
    with pytest.raises(ConnectionError):
        await governance.settle_brief_recheck(item_id, SettleRecheckRequest(wrong_document_ids=[cited[0], "DOC-B"]), db, None, REVIEWER)
    assert db.tables["quarantine_items"][0]["review_status"] == "disputed" and graph.restored == []

    shown = db.tables["quarantine_items"][-1]["session_context"]["rev"]
    await governance.settle_brief_recheck(item_id, SettleRecheckRequest(rev=shown), db, None, REVIEWER)
    assert graph.restored == [(["P-101"], item_id, [])]
    assert [r["review_status"] for r in db.tables["quarantine_items"]] == ["promoted", "disputed", "archived"]


async def test_a_settle_that_cannot_be_logged_goes_back_even_when_the_first_undo_fails(graph, monkeypatch):
    db, failing = Tables(), ["audit_log", "undo"]
    item_id = await queue_recheck(db, BRIEF, "u-1", None)
    execute = TableQuery.execute

    def flaky(query):
        step = "audit_log" if query.op == "insert" else "undo" if (query.values or {}).get("review_status") == "pending" else None
        if step in failing:
            failing.remove(step)
            raise ConnectionError(step)
        return execute(query)

    monkeypatch.setattr(TableQuery, "execute", flaky)
    with pytest.raises(ConnectionError, match="audit_log"):
        await governance.settle_brief_recheck(item_id, SettleRecheckRequest(), db, None, REVIEWER)
    assert db.tables["quarantine_items"][0]["review_status"] == "pending" and failing == []


def _meanwhile(monkeypatch, module, act):
    """Run `act` once, between a writer's read of the item and its write."""
    changed, left = module.changed, [act]

    def late(*args, **values):
        if left:
            left.pop()()
        return changed(*args, **values)

    monkeypatch.setattr(module, "changed", late)


def _answered(db):
    def act():
        row = db.tables["quarantine_items"][0]
        row["session_context"] = {**row["session_context"], "info_requests": [{"answer": "The standby one"}], "rev": 9}
    return act


async def test_a_settle_does_not_overwrite_an_answer_that_lands_first(graph, monkeypatch):
    db = Tables()
    item_id = await queue_recheck(db, BRIEF, "u-1", None)
    _meanwhile(monkeypatch, brief_recheck, _answered(db))
    with pytest.raises(HTTPException) as exc:
        await governance.settle_brief_recheck(item_id, SettleRecheckRequest(wrong_document_ids=["DOC-A"]), db, None, REVIEWER)
    [item] = db.tables["quarantine_items"]
    assert exc.value.status_code == 409 and item["session_context"]["info_requests"] and graph.calls == []


async def test_a_second_report_does_not_overwrite_an_answer_that_lands_first(monkeypatch):
    db = Tables()
    await queue_recheck(db, BRIEF, "u-1", "First")
    _meanwhile(monkeypatch, brief_recheck, _answered(db))
    await queue_recheck(db, BRIEF, "u-2", "Second")
    context = db.tables["quarantine_items"][0]["session_context"]
    assert [r["note"] for r in context["reports"]] == ["First", "Second"] and context["info_requests"]


async def test_a_promotion_does_not_approve_an_answer_nobody_read(monkeypatch):
    from api.models.document import PromoteQuarantineRequest

    db = Tables(quarantine_items=[ITEM])
    _meanwhile(monkeypatch, governance, _answered(db))
    with pytest.raises(HTTPException) as exc:
        await governance.promote_quarantine_item(
            "i-1", PromoteQuarantineRequest(authority_level=4, relationship_type="DOCUMENTED_BY"), db, None, ADMIN)
    [item] = db.tables["quarantine_items"]
    assert exc.value.status_code == 409 and item["review_status"] == "pending" and item["session_context"]["info_requests"]


async def test_only_a_document_the_brief_cites_can_be_named(graph):
    db = Tables()
    item_id = await queue_recheck(db, BRIEF, "u-1", None)
    with pytest.raises(HTTPException) as exc:
        await governance.settle_brief_recheck(item_id, SettleRecheckRequest(wrong_document_ids=["DOC-Z"]), db, None, REVIEWER)
    assert exc.value.status_code == 422 and graph.calls == []


async def test_a_recheck_is_never_promoted_or_disputed_as_a_field_input():
    """Promoting it would write the complaint into the graph as a verified fact."""
    from api.models.document import PromoteQuarantineRequest

    db = Tables()
    item_id = await queue_recheck(db, BRIEF, "u-1", None)
    payload = PromoteQuarantineRequest(authority_level=4, relationship_type="DOCUMENTED_BY")
    for act in (governance.promote_quarantine_item(item_id, payload, db, None, ADMIN),
                governance.dispute_quarantine_item(item_id, ADMIN, db, {"reason": "x"})):
        with pytest.raises(HTTPException) as exc:
            await act
        assert exc.value.status_code == 409


def test_a_brief_says_when_a_cited_fact_is_disputed():
    edge = {"edge": {"document_id": "DOC-A", "relationship_type": "HAS_LIMIT", "verification_status": "disputed"}}
    [source] = brief_engine._sources_from_graph([edge])
    assert "disputed" in source.relevant_excerpt


# --- a reviewer's question ------------------------------------------------------------------------

ITEM = {"item_id": "i-1", "asset_id": "P-101", "content": "Smell near the pump", "input_type": "field_observation",
        "submitted_by": "u-tech", "review_status": "pending", "session_context": {}}
TECH = {"user_id": "u-tech", "role": "field_worker"}


async def test_the_submitter_sees_the_question_and_the_reviewer_gets_the_answer():
    db = Tables(quarantine_items=[ITEM])
    await governance.request_quarantine_info("i-1", RequestQuarantineInfoRequest(note="Which pump?"), ADMIN, db)

    [waiting] = await info_requests.waiting_for(db, TECH)
    assert waiting["item_id"] == "i-1" and waiting["questions"] == ["Which pump?"]
    assert await info_requests.waiting_for(db, {"user_id": "someone-else", "role": "engineer"}) == []

    await elicitation.answer_info_request("i-1", AnswerInfoRequest(answer="The standby one"), TECH, db)
    [stored] = db.tables["quarantine_items"][0]["session_context"]["info_requests"]
    assert (stored["question"], stored["answer"], stored["answered_by"]) == ("Which pump?", "The standby one", "u-tech")
    assert db.tables["quarantine_items"][0]["review_status"] == "pending"
    assert await info_requests.waiting_for(db, TECH) == []


async def test_a_question_and_an_answer_sent_together_are_both_kept():
    db = Tables(quarantine_items=[ITEM])
    await governance.request_quarantine_info("i-1", RequestQuarantineInfoRequest(note="Which pump?"), ADMIN, db)
    read_before = copy.deepcopy(db.tables["quarantine_items"][0])
    await governance.request_quarantine_info("i-1", RequestQuarantineInfoRequest(note="Which side?"), ADMIN, db)
    await info_requests.save_answer(db, read_before, "u-tech", "The standby one")

    context = db.tables["quarantine_items"][0]["session_context"]
    assert [(r["question"], r.get("answer")) for r in context["info_requests"]] == [
        ("Which pump?", "The standby one"), ("Which side?", None)]
    assert context["info_waiting"] is True


async def test_nobody_else_can_answer():
    db = Tables(quarantine_items=[ITEM])
    await governance.request_quarantine_info("i-1", RequestQuarantineInfoRequest(note="Which pump?"), ADMIN, db)
    with pytest.raises(HTTPException) as exc:
        await elicitation.answer_info_request("i-1", AnswerInfoRequest(answer="x"), {"user_id": "u-2", "role": "engineer"}, db)
    assert exc.value.status_code == 404


@pytest.mark.parametrize("sender", [tenant.PIPELINE_SUBMITTER, "service-kairos-connector"])
async def test_there_is_nobody_to_ask_when_no_person_sent_the_item(sender):
    db = Tables(quarantine_items=[{**ITEM, "submitted_by": sender}])
    with pytest.raises(HTTPException) as exc:
        await governance.request_quarantine_info("i-1", RequestQuarantineInfoRequest(note="?"), ADMIN, db)
    assert exc.value.status_code == 409


async def test_a_demo_visitor_answers_on_showcase_items_only():
    demo = {"user_id": "u-demo", "role": "demo"}
    asked = {"info_requests": [{"question": "Which pump?", "asked_at": "t1"}], "info_waiting": True}
    db = Tables(quarantine_items=[
        {**ITEM, "session_context": asked},
        {**ITEM, "item_id": "i-2", "asset_id": "DEMO-P-1101A", "submitted_by": "Suresh Yadav", "session_context": asked},
    ])
    assert [w["item_id"] for w in await info_requests.waiting_for(db, demo)] == ["i-2"]
    await elicitation.answer_info_request("i-2", AnswerInfoRequest(answer="x"), demo, db)
    with pytest.raises(HTTPException) as exc:
        await elicitation.answer_info_request("i-1", AnswerInfoRequest(answer="x"), demo, db)
    assert exc.value.status_code == 403


async def test_an_interview_waits_for_the_person_who_did_the_job():
    db = Tables(elicitation_sessions=[
        {"work_order_id": "WO-1", "asset_id": "P-101", "status": "questions_ready", "triggered_by": "u-tech", "questions": ["a?", "b?"]},
        {"work_order_id": "WO-2", "asset_id": "P-101", "status": "questions_ready", "triggered_by": "site-SITE_001", "questions": ["a?"]},
        {"work_order_id": "WO-3", "asset_id": "P-101", "status": "completed", "triggered_by": "u-tech", "questions": ["a?"]},
        {"work_order_id": "WO-4", "asset_id": "DEMO-P-1", "status": "questions_ready", "triggered_by": "Kiran", "questions": ["a?"]},
    ])

    async def offered(user):
        return [(i["work_order_id"], i["question_count"]) for i in (await elicitation.list_waiting(user, db))["interviews"]]

    assert await offered({**TECH, "site_id": "SITE_001"}) == [("WO-1", 2), ("WO-2", 1)]
    assert await offered({"user_id": "u-2", "role": "engineer", "site_id": ""}) == []
    assert await offered({"user_id": "u-demo", "role": "demo"}) == [("WO-4", 1)]
