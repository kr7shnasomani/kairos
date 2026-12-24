"""Rejecting a change (MoC) in the app: a reason is required, the decision is final, and the conflict it
was raised for can move again.

Service-free: fakes only. No stack, no secrets, no network.
"""

import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from api.models.document import RejectMocRequest
from api.routers import governance
from api.services.conflicts import conflict_id_of, file_conflict
from api.utils import undo
from tests.fakes import ADMIN, Scripted, Tables

MOC = {"moc_id": "MOC-1", "status": "pending_approval", "conflict_id": "c-1"}
REASON = RejectMocRequest(reason=" Bulletin is for another model ")


class Db(Scripted):
    """`asker` is the person the audit log says asked for the change."""

    asker = None
    asked = ("details->>moc_id", "MOC-1")

    def execute(self):
        if self._table == "audit_log" and self._op == "select":
            asked = self.asker and ("performed_by", self.asker) in self._eqs and self.asked in self._eqs
            return SimpleNamespace(data=[{"performed_by": self.asker}] if asked else [])
        return super().execute()


def _writes(db, table):
    return [(p, f) for (t, _op, p), f in zip(db.writes, db.filters, strict=True) if t == table]


async def test_a_rejection_is_final_reasoned_and_reopens_the_conflict():
    db = Db({"moc_items": [dict(MOC)]})
    assert await governance.reject_moc_item("MOC-1", db, REASON, ADMIN) == {"status": "rejected", "moc_id": "MOC-1"}

    [(moc, claimed)] = _writes(db, "moc_items")
    assert moc == {"status": "rejected"} and ("status", "pending_approval") in claimed
    [(conflict, only)] = _writes(db, "knowledge_conflicts")
    assert conflict == {"status": "open"} and ("status", "pending_moc") in only
    [(audit, _)] = _writes(db, "audit_log")
    assert audit["action"] == "moc_rejected" and audit["performed_by"] == "u-adm"
    assert audit["details"] == {"reason": "Bulletin is for another model", "withdrawn": False, "conflict_id": "c-1"}


@pytest.mark.parametrize("reason", ["", "   ", "x" * 2001])
def test_a_reason_is_required_and_bounded(reason):
    with pytest.raises(ValidationError):
        RejectMocRequest(reason=reason)


@pytest.mark.parametrize("status", ["approved", "rejected"])
async def test_a_decided_moc_cannot_be_rejected(status):
    db = Db({"moc_items": [{**MOC, "status": status}]})
    with pytest.raises(HTTPException) as exc:
        await governance.reject_moc_item("MOC-1", db, REASON, ADMIN)
    assert exc.value.status_code == 409 and db.writes == []


async def test_a_rejection_that_loses_to_another_decision_is_refused():
    db = Db({"moc_items": [{**MOC, "conflict_id": None}]}, claim_lost=True)
    with pytest.raises(HTTPException) as exc:
        await governance.reject_moc_item("MOC-1", db, REASON, ADMIN)
    assert exc.value.status_code == 409 and _writes(db, "audit_log") == []


async def test_a_reliability_engineer_withdraws_only_their_own_change():
    me = {"user_id": "u-rel", "role": "reliability"}
    db = Db({"moc_items": [dict(MOC)]})
    with pytest.raises(HTTPException) as exc:
        await governance.reject_moc_item("MOC-1", db, REASON, me)
    assert exc.value.status_code == 403 and db.writes == []

    db.asker = "u-rel"
    await governance.reject_moc_item("MOC-1", db, REASON, me)
    assert _writes(db, "audit_log")[0][0]["details"]["withdrawn"] is True


async def test_the_plant_system_rejection_reopens_the_conflict_too():
    db = Db({"moc_items": [dict(MOC)]})

    async def body():
        return json.dumps({"moc_id": "MOC-1", "status": "rejected", "reason": "Not needed"}).encode()

    settings = SimpleNamespace(MOC_WEBHOOK_SECRET=None, dev_bypass_allowed=True)
    await governance.receive_moc_webhook(SimpleNamespace(body=body), db, None, settings, None, None)
    assert _writes(db, "knowledge_conflicts")[0][0] == {"status": "open"}
    assert _writes(db, "audit_log")[0][0]["details"]["reason"] == "Not needed"


@pytest.mark.parametrize("changes, closes", [([], False), (["rejected"], True), (["rejected", "pending_approval"], False)])
async def test_an_engineering_conflict_closes_here_only_after_its_change_was_rejected(monkeypatch, changes, closes):
    disputed = []

    class Graph:
        def __init__(self, _driver):
            pass

        async def dispute_document_facts(self, *args, **why):
            disputed.append((*args, why))
            return [{"edge_id": "e", "was": "verified"}]

    monkeypatch.setattr(governance, "GraphService", Graph)
    db = Db({
        "knowledge_conflicts": [{"conflict_id": "c-1", "track": "engineering", "status": "pending_moc", "asset_id": "P-1",
                                 "parameter": "HAS_LIMIT", "source_a": {"document_id": "D-OLD"}, "source_b": {"document_id": "D-NEW"}}],
        "moc_items": [{"status": s} for s in changes],
    })
    if closes:
        out = await governance.resolve_conflict("c-1", ADMIN, db, {"decision": "change_rejected"})
        assert out["status"] == "resolved"
        details = _writes(db, "audit_log")[0][0]["details"]
        assert details["track"] == "engineering" and details["facts"] == [{"edge_id": "e", "was": "verified"}]
        # The old value stands: only what the rejected source says about this parameter stops counting.
        assert disputed == [("D-NEW", ["P-1"], "u-adm", {"why": "c-1", "relationship_type": "HAS_LIMIT", "take_over": True})]
    else:
        with pytest.raises(HTTPException) as exc:
            await governance.resolve_conflict("c-1", ADMIN, db, {})
        assert exc.value.status_code == 400 and db.writes == [] and disputed == []


async def test_a_rejected_field_note_stops_being_a_source(monkeypatch):
    """Its fact was disputed and the note itself stayed approved, so search and the Copilot went on citing it."""
    note = "3f2504e0-4f89-11d3-9a0c-0305e82c3301"

    class Graph:
        def __init__(self, _driver):
            pass

        async def dispute_document_facts(self, *_a, **_k):
            return []

    monkeypatch.setattr(governance, "GraphService", Graph)
    monkeypatch.setattr(Scripted, "in_", lambda self, *_a: self, raising=False)
    db = Db({
        "knowledge_conflicts": [{"conflict_id": "c-1", "track": "engineering", "status": "open", "asset_id": "P-1",
                                 "parameter": "INSPECTION_RECORD", "source_b": {"document_id": f"PROMOTED-{note}"}}],
        "moc_items": [{"status": "rejected"}],
        "quarantine_items": [{"item_id": note, "review_status": "promoted", "session_context": {"rev": 2}}],
    })
    await governance.resolve_conflict("c-1", ADMIN, db, {})
    [(item, only)] = _writes(db, "quarantine_items")
    assert item == {"review_status": "disputed", "session_context": {"rev": 3, "withdrawn_for": "c-1"}}
    assert only == [("item_id", note), ("review_status", "promoted")]


async def test_whoever_promoted_the_source_of_a_conflict_cannot_approve_the_change():
    db = Db({"moc_items": [dict(MOC)]})
    db.asker, db.asked = "u-adm", ("details->>conflict_id", "c-1")
    with pytest.raises(HTTPException) as exc:
        await governance.approve_moc_item("MOC-1", db, None, ADMIN, {})
    assert exc.value.status_code == 403 and db.writes == []


class Graph:
    """The old fact, what the new one's reviewer said, and something to do before the old one is closed."""

    closed: list = []
    disputed = down = False
    before = None

    def __init__(self, _driver):
        pass

    async def is_fact_disputed(self, *_a):
        return Graph.disputed

    async def close_validity_window(self, edge_id, _at):
        if Graph.before:
            await Graph.before()
        if Graph.down:
            raise ConnectionError("graph")
        Graph.closed.append(edge_id)


@pytest.fixture
def change(monkeypatch):
    """An undecided change over a conflict, in tables that keep what is written."""
    Graph.closed, Graph.disputed, Graph.down, Graph.before = [], False, False, None
    monkeypatch.setattr(governance, "GraphService", Graph)
    return Tables(moc_items=[{**MOC, "approved_by": None}], knowledge_conflicts=[{
        "conflict_id": "c-1", "status": "pending_moc", "asset_id": "P-1", "parameter": "HAS_LIMIT",
        "source_a": {"edge_id": "e-1"}, "source_b": {"document_id": "D-NEW"}}])


async def test_an_approval_that_stopped_halfway_can_only_be_finished(change):
    """The old value was closed and the MoC still undecided. Rejecting it then said that the old value stands."""
    Graph.down = True
    with pytest.raises(ConnectionError):
        await governance.approve_moc_item("MOC-1", change, None, ADMIN, {})
    with pytest.raises(HTTPException) as exc:
        await governance.reject_moc_item("MOC-1", change, REASON, ADMIN)
    [moc], [conflict] = change.tables["moc_items"], change.tables["knowledge_conflicts"]
    assert exc.value.status_code == 409 and moc["status"] == "pending_approval" and conflict["status"] == "resolved"
    Graph.down = False
    await governance.approve_moc_item("MOC-1", change, None, ADMIN, {})
    assert moc["status"] == "approved" and Graph.closed == ["e-1"]


async def test_a_change_approved_and_rejected_at_once_gets_one_answer(change, monkeypatch):
    """Each passed its own check. The rejection was recorded, and the approval had closed the old value."""
    reopen, answers = governance._reopen_moc_conflict, []

    async def reject():
        try:
            answers.append(await governance.reject_moc_item("MOC-1", change, REASON, {"user_id": "u-2", "role": "admin"}))
        except HTTPException as exc:
            answers.append(exc.status_code)

    async def approve_meanwhile(db, moc):
        await reopen(db, moc)
        await governance.approve_moc_item("MOC-1", change, None, ADMIN, {})

    monkeypatch.setattr(governance, "_reopen_moc_conflict", approve_meanwhile)
    await reject()
    assert answers == [409] and change.tables["moc_items"][0]["status"] == "approved" and Graph.closed == ["e-1"]


async def test_a_rejection_that_lands_first_leaves_the_old_value_alone(change):
    disputed = Graph.is_fact_disputed

    async def reject_meanwhile(self, *args):
        await governance.reject_moc_item("MOC-1", change, REASON, {"user_id": "u-2", "role": "admin"})
        return await disputed(self, *args)

    with pytest.MonkeyPatch.context() as patch, pytest.raises(HTTPException) as exc:
        patch.setattr(Graph, "is_fact_disputed", reject_meanwhile)
        await governance.approve_moc_item("MOC-1", change, None, ADMIN, {})
    assert exc.value.status_code == 409 and Graph.closed == []
    assert change.tables["moc_items"][0]["status"] == "rejected" and change.tables["knowledge_conflicts"][0]["status"] == "open"


async def test_a_change_to_a_fact_marked_wrong_since_cannot_be_approved(change):
    """It would close the old value and leave the asset with none that counts."""
    Graph.disputed = True
    with pytest.raises(HTTPException) as exc:
        await governance.approve_moc_item("MOC-1", change, None, ADMIN, {})
    assert exc.value.status_code == 409 and Graph.closed == [] and change.tables["moc_items"][0]["approved_by"] is None
    await governance.reject_moc_item("MOC-1", change, REASON, ADMIN)  # and is still free to be rejected


async def test_a_rejection_whose_reason_cannot_be_saved_is_undone(monkeypatch):
    """The reason is kept only in the audit row, so the change stayed rejected with nobody and no reason on it."""
    class NoAudit(Db):
        def execute(self):
            if self._table == "audit_log" and self._op == "insert":
                raise ConnectionError("audit")
            return super().execute()

    monkeypatch.setattr(undo, "WAITS_S", (0,))
    db = NoAudit({"moc_items": [dict(MOC)]})
    with pytest.raises(ConnectionError):
        await governance.reject_moc_item("MOC-1", db, REASON, ADMIN)
    assert [m["status"] for m, _ in _writes(db, "moc_items")] == ["rejected", "pending_approval"]


async def test_an_engineering_conflict_opens_with_a_change_to_decide():
    """Without one there was nothing to approve or reject, so the conflict could never be closed."""
    from datetime import UTC, datetime

    from postgrest.exceptions import APIError

    class Stored(Scripted):
        """Refuses the same id twice, and `down` once."""
        down = None

        def execute(self):
            if self.down == self._table:
                self.down = None
                raise ConnectionError(self._table)
            if self._op == "insert" and any(self._payload == p for _t, _op, p in self.writes):
                raise APIError({"code": "23505", "message": "duplicate key"})
            return super().execute()

    now = datetime.now(UTC)
    found = {"parameter": "HAS_LIMIT", "track": "engineering", "sla_hours": 24, "severity": "major",
             "source_a": {"document_id": "D-OLD"}, "source_b": {"document_id": "D-NEW"}, "authority_a": 2, "authority_b": 1}
    db = Stored({})
    db.down = "moc_items"
    with pytest.raises(ConnectionError):
        await file_conflict(db, found, "P-1", now, edge_id="e-9")
    # Tried again: the conflict is found, and the change it was left without is opened.
    assert await file_conflict(db, found, "P-1", now, edge_id="e-9") == conflict_id_of("e-9")
    assert len(_writes(db, "knowledge_conflicts")) == 1
    [(moc, _)] = _writes(db, "moc_items")
    assert (moc["conflict_id"], moc["status"]) == (conflict_id_of("e-9"), "draft") and "D-NEW disagrees with D-OLD" in moc["description"]

    db = Stored({})
    await file_conflict(db, {**found, "track": "administrative"}, "P-1", now, edge_id="e-9")
    assert _writes(db, "moc_items") == [] and _writes(db, "knowledge_conflicts")[0][0]["status"] == "open"


async def test_the_moc_shows_who_decided_and_why():
    class Log(Scripted):
        def in_(self, *_a):
            return self

    row = {"action": "moc_rejected", "performed_by": "Priya Rao", "timestamp": "2026-12-24T08:00:00+00:00",
           "details": {"reason": "Wrong model", "withdrawn": False}}
    assert await governance._moc_decision(Log({"audit_log": [row]}), "MOC-1") == {
        "by": "Priya Rao", "at": "2026-12-24T08:00:00+00:00", "reason": "Wrong model", "withdrawn": False,
    }
    assert await governance._moc_decision(Log({}), "MOC-1") is None
