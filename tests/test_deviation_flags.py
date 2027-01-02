"""Physical deviation flags: who may resolve one, and what happens to the briefs it holds.

Service-free: fakes only. No stack, no secrets, no network.
"""

import asyncio
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from api.utils import undo
from tests.fakes import ADMIN, RAISED, OneRow, Scripted


def _deviation_payload(resolution):
    from api.models.event import DeviationFlagResolveRequest

    return DeviationFlagResolveRequest(resolution=resolution)


@pytest.fixture(autouse=True)
def _one_held_brief(monkeypatch):
    """The brief b-1 about P-1, for the routes that hold and release; the look-up itself is tested below."""
    from api.routers import events

    monkeypatch.setattr(events, "briefs_about", lambda db, asset, *_columns: [
        {"brief_id": "b-1", "asset_id": asset, "delivery_frozen": True}] if asset == "P-1" and "briefs" in db.rows else [])


class _NoFlag:
    """A DSQL stand-in whose deviation-flag lookup finds nothing (the route then answers 404)."""

    def table(self, _name):
        return self

    def select(self, *_a):
        return self

    def eq(self, *_a):
        return self

    def limit(self, *_a):
        return self

    def execute(self):
        return SimpleNamespace(data=[])


def test_an_engineer_cannot_promote_through_the_deviation_resolve_route():
    """Confirming a deviation marks its quarantine item `promoted`, and promotion is
    reliability/admin only. The route allowed an engineer to do it."""
    from api.routers import events

    engineer = {"user_id": "u-eng", "role": "engineer"}
    with pytest.raises(HTTPException) as exc:
        asyncio.run(events.resolve_deviation_flag("3f2504e0-4f89-11d3-9a0c-0305e82c3301",
                                                  _deviation_payload("promoted"), _NoFlag(), engineer))
    assert exc.value.status_code == 403


@pytest.mark.parametrize("user,resolution", [
    ({"user_id": "u-eng", "role": "engineer"}, "disputed"),     # an engineer can still dismiss
    ({"user_id": "u-rel", "role": "reliability"}, "promoted"),  # reliability can now confirm
    ({"user_id": "u-adm", "role": "admin"}, "promoted"),
])
def test_allowed_deviation_resolutions_reach_the_lookup(user, resolution):
    from api.routers import events

    with pytest.raises(HTTPException) as exc:
        asyncio.run(events.resolve_deviation_flag("3f2504e0-4f89-11d3-9a0c-0305e82c3301",
                                                  _deviation_payload(resolution), _NoFlag(), user))
    assert exc.value.status_code == 404  # past the role check, stopped only by the empty fake


@pytest.mark.parametrize("failing", [None, "audit_log", "moc_items"])
def test_a_deviation_moc_never_exists_without_the_row_that_says_who_asked(monkeypatch, failing):
    from api.models.event import DeviationFlagResolveRequest
    from api.routers import events

    class Db(Scripted):
        def execute(self):
            if self._table == failing and self._op == "insert":
                raise RuntimeError("store unreachable")
            return super().execute()

    flag = {"item_id": "i-1", "review_status": "pending", "asset_id": "P-1", "content": "valve moved"}
    db = Db({"quarantine_items": [flag], "briefs": [{"brief_id": "b-1"}]})
    # Open again once the undo has put it back.
    monkeypatch.setattr(events, "raised_deviation_open", lambda db, _a: db.writes[-1:] == [_REOPEN])
    call = events.resolve_deviation_flag(
        "i-1", DeviationFlagResolveRequest(resolution="promoted", moc_warranted=True), db, {"user_id": "u", "role": "admin"})
    if failing is None:
        out = asyncio.run(call)
        assert [t for t, op, _ in db.writes if op == "insert"] == ["audit_log", "moc_items"] and out["briefs_unfrozen"] == 1
        assert ("briefs", "update", {"delivery_frozen": False}) in db.writes
        return
    with pytest.raises(RuntimeError):
        asyncio.run(call)
    # Back in the queue with its briefs still held, so the person can try again.
    assert db.writes[-2:] == [_REOPEN, _HOLD]
    assert not [w for w in db.writes if w[0] == "moc_items"]
    assert [w[2]["delivery_frozen"] for w in db.writes if w[0] == "briefs"] == ([True] if failing == "audit_log" else [False, True])


def _failing_resolve(monkeypatch, fails, answers=(False, False)):
    """Confirm a deviation with a MoC while each step in `fails` errors as many times as it is listed."""
    from api.models.event import DeviationFlagResolveRequest
    from api.routers import events

    left = list(fails)

    def fail(step):
        if step in left:
            left.remove(step)
            raise RuntimeError(step)

    class Db(Scripted):
        def execute(self):
            if self._op != "select":
                fail({"briefs": "hold" if self._payload.get("delivery_frozen") else "release", "moc_items": "moc",
                      "quarantine_items": "reopen" if self._payload.get("review_status") == "pending" else "claim"}.get(self._table))
            return super().execute()

    def still_open(*_a, answers=iter(answers)):
        answer = next(answers, True)  # past the list: the undo looks, with this flag open again
        if answer is None:
            raise RuntimeError("recheck")
        return answer

    db, logged = Db({"quarantine_items": [{"item_id": "i-1", "review_status": "pending", "asset_id": "P-1"}],
                     "briefs": [{"brief_id": "b-1"}]}), []
    monkeypatch.setattr(events, "raised_deviation_open", still_open)
    monkeypatch.setattr(undo, "WAITS_S", (0, 0, 0, 0))
    monkeypatch.setattr(undo, "log", SimpleNamespace(error=lambda event, **_k: logged.append(event)))
    with pytest.raises(RuntimeError) as exc:
        asyncio.run(events.resolve_deviation_flag(
            "i-1", DeviationFlagResolveRequest(resolution="promoted", moc_warranted=True), db, {"user_id": "u", "role": "admin"}))
    return db, str(exc.value), logged


_HOLD = ("briefs", "update", {"delivery_frozen": True})
_REOPEN = ("quarantine_items", "update", {"review_status": "pending", "reviewer_id": None, "reviewed_at": None})


@pytest.mark.parametrize(("fails", "answers", "error"), [
    (["claim"], (), "claim"),  # it may have been saved: only the answer was lost
    (["release"], (False,), "release"),
    ([], (False, None), "recheck"),
    (["hold"], (False, True), "hold"),
    (["moc"], (False, False), "moc"),
])
def test_a_resolve_that_fails_leaves_the_briefs_held_and_the_flag_open(monkeypatch, fails, answers, error):
    """A failed release left the flag resolved: the retry got 409 and nothing else ever let the briefs go."""
    db, raised, logged = _failing_resolve(monkeypatch, fails, answers)
    assert raised == error and logged == []
    # The flag first: another resolver that looks in between must see it open, or it releases the briefs.
    assert db.writes[-2:] == [_REOPEN, _HOLD]
    assert [column for column, _ in db.filters[-2]] == ["item_id", "reviewed_at"]  # this request's claim, nobody else's
    assert not [w for w in db.writes if w[0] == "moc_items"]


@pytest.mark.parametrize("steps", [["hold"], ["reopen"], ["reopen", "hold", "reopen"]])
def test_the_undo_is_tried_again_while_the_database_is_away(monkeypatch, steps):
    """Tried once, it failed in the same outage: the flag stayed resolved and its briefs held for good."""
    db, raised, logged = _failing_resolve(monkeypatch, ["moc", *steps])
    assert raised == "moc" and logged == ["undo.failed"] * len(steps)
    assert db.writes[-2:] == [_REOPEN, _HOLD]


@pytest.mark.parametrize("held_before", [False, True])
def test_a_brief_written_while_a_flag_changes_ends_with_the_right_hold(monkeypatch, held_before):
    """A flag raised, or resolved, between the check and the insert could not reach the new brief."""
    from api.models.brief import Brief
    from api.services import brief_engine

    stored = {}

    class Db(Scripted):
        def execute(self):
            if self._op == "insert":
                stored.update({"delivery_frozen": False, **self._payload})
            elif self._op == "update" and stored["delivery_frozen"] == dict(self._eqs)["delivery_frozen"]:
                stored.update(self._payload)
                return SimpleNamespace(data=[stored])
            return SimpleNamespace(data=[])

    monkeypatch.setattr(brief_engine, "raised_deviation_open",
                        lambda *_a, answers=iter([held_before]): next(answers, not held_before))
    engine = object.__new__(brief_engine.BriefEngine)
    engine.db, engine.settings = Db({}), SimpleNamespace(KAIROS_PHASE=2)  # stores the brief, skips the Redis push
    asyncio.run(engine.deliver(Brief(
        brief_id="b", trigger_event_id="e", trigger_event_type="ptw", asset_id="P-1", recipient_user_id="u",
        priority="critical", headline="h", body="b", confidence=0.8), None))
    assert stored["delivery_frozen"] is not held_before


def test_dismissing_a_deviation_never_drafts_a_moc(monkeypatch):
    """An engineer, who may not confirm a deviation, got a MoC that read "Physical deviation confirmed"."""
    from api.models.event import DeviationFlagResolveRequest
    from api.routers import events

    db = Scripted({"quarantine_items": [{"item_id": "i-1", "review_status": "pending", "asset_id": "P-1"}]})
    monkeypatch.setattr(events, "raised_deviation_open", lambda *_a: False)
    out = asyncio.run(events.resolve_deviation_flag(
        "i-1", DeviationFlagResolveRequest(resolution="disputed", moc_warranted=True), db, {"user_id": "u", "role": "engineer"}))
    assert out["moc_id"] is None and not [w for w in db.writes if w[0] == "moc_items"]


def test_a_flag_raised_while_another_is_being_resolved_keeps_the_briefs_held(monkeypatch):
    """The release undid the hold of a flag raised between its check and its write."""
    from api.models.event import DeviationFlagResolveRequest
    from api.routers import events

    db = Scripted({"quarantine_items": [{"item_id": "i-1", "review_status": "pending", "asset_id": "P-1"}],
                    "briefs": [{"brief_id": "b-1"}]})
    monkeypatch.setattr(events, "raised_deviation_open", lambda *_a, answers=iter([False, True]): next(answers))
    out = asyncio.run(events.resolve_deviation_flag(
        "i-1", DeviationFlagResolveRequest(resolution="disputed"), db, {"user_id": "u", "role": "engineer"}))
    assert db.writes[-1] == ("briefs", "update", {"delivery_frozen": True}) and out["briefs_unfrozen"] == 0


def test_reliability_may_open_the_deviation_resolve_route():
    """The route's role gate names reliability; it used to stop at engineer and admin, so the role
    allowed to promote could not resolve a deviation flag at all."""
    import inspect

    from api.routers import events

    gate = inspect.signature(events.resolve_deviation_flag).parameters["current_user"].default.dependency
    asyncio.run(gate({"role": "reliability"}))


def test_a_raised_deviation_flag_cannot_be_promoted_or_disputed_past_its_brief_freeze():
    """Promote or Dispute closed a person's deviation flag but never unfroze the asset's briefs, and the
    resolve route then refuses a non-pending flag, so the briefs stayed frozen for good."""
    from api.models.document import PromoteQuarantineRequest
    from api.routers import governance

    sb = OneRow(dict(RAISED))
    payload = PromoteQuarantineRequest(authority_level=4, relationship_type="DOCUMENTED_BY")
    with pytest.raises(HTTPException) as exc:
        asyncio.run(governance.promote_quarantine_item("i-1", payload, sb, None, ADMIN))
    assert exc.value.status_code == 409
    with pytest.raises(HTTPException) as exc:
        asyncio.run(governance.dispute_quarantine_item("i-1", ADMIN, sb, {"reason": "x"}))
    assert exc.value.status_code == 409
    assert sb.writes == []


def test_a_deviation_note_cannot_pose_as_a_stored_drawing():
    from api.models.event import DeviationFlagEvent
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        DeviationFlagEvent(asset_id="P-1", description="PID_TOPOLOGY_MANIFEST:DOC-1")
    assert DeviationFlagEvent(asset_id="P-1", description="Valve moved, see PID_TOPOLOGY_MANIFEST: in the list").description


def _permit_world(flags=()):
    from tests.fakes import Tables

    return Tables(**{
        "operational_events": [{"event_id": "e-1", "event_type": "ptw_generated", "payload": {"asset_ids": ["V-1", "V-2"]}}],
        "asset_alias_map": [{"alias": "XV-9", "canonical_asset_id": "RPC-XV-9", "confirmed": True}],
        "briefs": [{"brief_id": "b-ptw", "asset_id": "V-1", "ptw_id": "PTW-1", "trigger_event_id": "e-1", "trigger_event_type": "ptw_generated", "acknowledged_at": None, "delivery_frozen": False,
                    "sources": [{"document_id": "DOC-PID", "document_type": "pid_drawing"}, {"document_id": "DOC-REG", "document_type": "regulation"}]},
                   {"brief_id": "b-done", "asset_id": "V-2", "ptw_id": None, "trigger_event_id": "e-0", "trigger_event_type": "work_order_created", "sources": [], "acknowledged_at": "2026-01-01", "delivery_frozen": False}],
        "quarantine_items": [{"item_id": "m", "content": "PID_TOPOLOGY_MANIFEST:DOC-PID", "session_context": {"topology": {
            "equipment_nodes": [{"tag": "V-7"}], "isolation_valves": [{"tag": "XV-9"}, {"tag": "Xv-10a"}],
            "isolation_boundaries": [{"boundary_id": "ISO-1", "description": "Between V-1 and V-7", "primary_isolations": ["XV-9"], "bleed_valve": "VV-11"}]}}}] + [{"item_id": f"f{n}", "asset_id": a, "input_type": "deviation_flag", "review_status": "pending", "submitted_by": "u"} for n, a in enumerate(flags)],
    })


def test_a_flag_on_the_second_vessel_of_a_permit_holds_its_brief_until_every_flag_is_settled():
    """Only the first vessel is on the brief's row, so a flag on the second one held nothing and the permit was signed."""
    from api.routers import events
    from api.services import brief_facts

    db = _permit_world(flags=("V-2",))
    for asset in ("V-1", "V-2", "RPC-XV-9", "Xv-10a", "VV-11"):  # its own two vessels, and every valve of its drawing
        assert [b["brief_id"] for b in brief_facts.briefs_about(db, asset)] == ["b-ptw"]
    assert brief_facts.briefs_about(db, "V-7") == []  # a neighbour on the drawing isolates nothing
    for flag in ("V-1", "V-2", "RPC-XV-9"):
        assert brief_facts.raised_deviation_open(_permit_world(flags=(flag,)), {"brief_id": "b-ptw", "ptw_id": "PTW-1"})
    assert not brief_facts.raised_deviation_open(_permit_world(flags=("V-7",)), db.tables["briefs"][0])
    held = brief_facts.briefs_about(db, "V-1", "*")
    assert events._free_briefs(db, "V-1", held) == []  # the flag on V-2 still holds it
    assert events._free_briefs(_permit_world(), "V-1", held) == held


@pytest.mark.parametrize("drawn, flagged", [
    ({"isolation_valves": [{"tag": "XV 57"}]}, "XV-57"), ({"isolation_valves": [{"tag": "XV57"}]}, "XV-57"), ({"isolation_valves": [{"tag": "XV\u201357"}]}, "XV-57"),
    ({"isolation_valves": [{"tag": "XV-57 (bypass)"}]}, "XV-57"), ({"isolation_valves": [{"tag": "XV-57A/B"}]}, "XV-57B"), ({"isolation_valves": [{"tag": "XV-56/XV-57"}]}, "XV-57"),
    ({"isolation_valves": [{"tag": "XV-1", "bypass": "HV-57"}]}, "HV-57"), ({"isolation_boundaries": [{"description": "V-1, closed by XV 57"}]}, "XV-57"),
    ({"equipment_nodes": [{"tag": "HV-57", "type": "gate_valve"}]}, "HV-57"), ({"instrumentation_loops": [{"id": "FV-57"}]}, "FV-57"), ({"blinds": [{"tag": "BL-57"}]}, "BL-57"),
    ({"equipment_nodes": [{"tag": "V-57", "type": "vessel"}]}, None), ({"isolation_valves": [{"tag": "XV-571"}]}, None), ({"isolation_valves": [{"tag": "XV-9", "service": "to P-57"}]}, None),
])
def test_a_flag_on_a_valve_holds_the_permit_however_the_drawing_prints_it(drawn, flagged):
    """Compared letter for letter, the flag held nothing and the permit was signed."""
    from api.services import brief_facts

    db = _permit_world(flags=(flagged or "V-57", "P-57", "XV-57") if flagged is None else (flagged,))
    db.tables["quarantine_items"][0]["session_context"]["topology"] = drawn
    assert bool(brief_facts.briefs_about(db, flagged or "V-57")) is bool(flagged)
    assert brief_facts.raised_deviation_open(db, db.tables["briefs"][0]) is bool(flagged)


def test_a_valve_of_the_same_name_at_another_plant_holds_nothing_here():
    from api.services import brief_facts

    db = _permit_world()
    db.tables["asset_alias_map"] += [{"alias": "XV-9", "canonical_asset_id": "FAR-XV-9", "confirmed": True}]
    db.tables["assets"] = [{"asset_id": "V-1", "site_id": "SITE_001"}, {"asset_id": "RPC-XV-9", "site_id": "SITE_001"}, {"asset_id": "FAR-XV-9", "site_id": "SITE_002"}]
    assert brief_facts.briefs_about(db, "RPC-XV-9") and not brief_facts.briefs_about(db, "FAR-XV-9")
