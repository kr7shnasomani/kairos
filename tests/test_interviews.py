"""Guided interviews: questions, answers and starting again after a failure.

Service-free: fakes only. No stack, no secrets, no network.
"""

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from tests.fakes import ADMIN, Scripted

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

    sb = Scripted({}, claim_lost=True)
    monkeypatch.setattr(elicitation_workflow, "_get_db", lambda: sb)
    out = asyncio.run(elicitation_workflow.store_elicitation_response(
        {"work_order_id": "WO-1", "responses": [], "session_id": "s"}))
    assert out["status"] == "already_answered"
    assert not [t for t, op, _ in sb.writes if t == "quarantine_items"]


def test_an_interview_never_joins_one_of_another_plant_with_the_same_job_number(monkeypatch):
    from workflows import elicitation_workflow

    class Stop(Exception):
        pass

    def stop():
        raise Stop

    sb = Scripted({"elicitation_sessions": [{"session_id": "s"}]})
    monkeypatch.setattr(elicitation_workflow, "_get_db", lambda: sb)
    monkeypatch.setattr(elicitation_workflow, "_get_neo4j", stop)
    with pytest.raises(Stop):
        asyncio.run(elicitation_workflow.generate_interview_questions({"work_order_id": "WO-1", "asset_id": "P-1"}))
    assert ("asset_id", "P-1") in sb._eqs and ("work_order_id", "WO-1") in sb._eqs


def test_a_new_interview_cannot_replace_an_open_one(monkeypatch):
    from api.routers import elicitation

    async def ok(*_a, **_k):
        return None

    monkeypatch.setattr(elicitation.tenant, "guard_work_order", ok)
    body = elicitation.ElicitationTriggerRequest(work_order_id="WO-1", asset_id="P-1", failure_code="F1", equipment_class="PUMP")
    sb = Scripted({"elicitation_sessions": [{"session_id": "s"}]})
    with pytest.raises(HTTPException) as exc:
        asyncio.run(elicitation.trigger_elicitation(body, sb, _Temporal(), ADMIN))
    assert exc.value.status_code == 409


def test_an_interview_is_judged_and_allowed_by_the_plant_of_its_equipment(monkeypatch):
    """Any engineer could ask about another plant's equipment, and was told how rare and slow its failures are."""
    from api.routers import elicitation

    asked = []

    async def reasons(_db, *, site_id, **_k):
        asked.append(site_id)
        return [], None

    monkeypatch.setattr(elicitation, "interview_reasons", reasons)
    body = elicitation.ElicitationTriggerRequest(work_order_id="WO-1", asset_id="P-1", failure_code="F1", equipment_class="PUMP")

    def trigger(user):
        return asyncio.run(elicitation.trigger_elicitation(body, Scripted({"assets": [{"site_id": "SITE_001"}]}), _Temporal(), user))

    with pytest.raises(HTTPException) as exc:
        trigger({"user_id": "u", "role": "engineer", "site_id": "SITE_002"})
    assert exc.value.status_code == 404 and asked == []
    trigger({"user_id": "u", "role": "engineer", "site_id": "SITE_001"})
    trigger(ADMIN)
    assert asked == ["SITE_001", "SITE_001"]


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
        sb = Scripted({"elicitation_sessions": [session]})
        sb.filter = sb.gte = sb.is_ = sb.or_ = sb.in_ = sb.like = lambda *_a: sb
        sb.not_ = sb
        try:
            asyncio.run(elicitation.trigger_elicitation(body, sb, _Temporal(), ADMIN))
        except HTTPException as exc:
            return exc.status_code != 409
        return True

    now = datetime.now(UTC)
    old, fresh = (now - timedelta(hours=1)).isoformat(), now.isoformat()
    assert trigger({"status": "pending", "created_at": old})
    assert not trigger({"status": "pending", "created_at": fresh})
    assert not trigger({"status": "questions_ready", "created_at": old})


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
