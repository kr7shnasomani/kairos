"""Decisions on quarantine items, changes (MoC), conflicts and aliases: made once, and finished or undone.

Service-free: fakes only. No stack, no secrets, no network.
"""

import asyncio
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from tests.fakes import ADMIN, RAISED, OneRow, Scripted, Table


async def test_the_feedback_recheck_is_written_before_the_reply(monkeypatch):
    """It ran after the reply, which loses it on a host that freezes the process between requests."""
    from api.models.brief import BriefFeedback
    from api.routers import briefs

    written = []

    async def slow_recheck(_db, brief, *_a):
        await asyncio.sleep(0.01)
        written.append(brief["brief_id"])
        return "item-1"

    monkeypatch.setattr(briefs, "queue_recheck", slow_recheck)
    monkeypatch.setattr(briefs, "_may_read", lambda *_a: True)
    db = SimpleNamespace(table=lambda _n: Table([{"brief_id": "B-1"}]))
    out = await briefs.submit_feedback("B-1", BriefFeedback(rating="incorrect"), {"user_id": "u1"}, db)
    assert out["status"] == "received" and written == ["B-1"]


def test_a_pipeline_review_row_still_takes_the_generic_promote():
    """The pipeline files its own checks as deviation flags; they froze nothing and promote as before."""
    from api.models.document import PromoteQuarantineRequest
    from api.routers import governance

    row = {**RAISED, "submitted_by": governance.tenant.PIPELINE_SUBMITTER, "asset_id": None}
    payload = PromoteQuarantineRequest(authority_level=4, relationship_type="DOCUMENTED_BY")
    with pytest.raises(HTTPException) as exc:
        asyncio.run(governance.promote_quarantine_item("i-1", payload, OneRow(row), None, ADMIN))
    assert exc.value.status_code == 400  # past the guard, stopped only by the missing asset


def test_a_dispute_records_its_reason():
    from api.routers import governance

    sb = OneRow({**RAISED, "input_type": "field_observation"})
    asyncio.run(governance.dispute_quarantine_item("i-1", {"user_id": "u-rel", "role": "reliability"}, sb, {"reason": "wrong pump"}))
    audit = [w for w in sb.writes if w.get("action") == "quarantine_disputed"]
    assert audit and audit[0]["details"]["reason"] == "wrong pump"


def test_real_assets_hides_every_test_prefix_and_keeps_rows_with_no_asset():
    from api.services.corpus import TEST_ASSET_PREFIXES, real_assets

    seen = []
    real_assets(SimpleNamespace(or_=lambda f: seen.append(f)), "asset_id")
    assert seen[0].startswith("asset_id.is.null,and(")
    for prefix in TEST_ASSET_PREFIXES:
        assert f"asset_id.not.like.{prefix}*" in seen[0]


def test_a_moc_traces_the_document_its_approval_retires():
    """Approval closes source A's edge, so source A's blast radius is the one to show; a supersession
    MoC has no conflict and retires its old document."""
    from api.routers.governance import _moc_blast_document, _supersession

    conflict = {"source_a": {"document_id": "DOC-A"}, "source_b": {"document_id": "DOC-B"}}
    assert _moc_blast_document({}, conflict) == "DOC-A"
    swap = {"conflicting_sources": [{"old": "DOC-OLD", "new": "DOC-NEW"}]}
    assert _supersession(swap) == {"old": "DOC-OLD", "new": "DOC-NEW"}
    assert _moc_blast_document(swap, None) == "DOC-OLD"
    assert _moc_blast_document({"conflicting_sources": []}, None) is None


_PENDING = {"item_id": "i-2", "review_status": "pending", "input_type": "field_observation",
            "submitted_by": "u-tech", "asset_id": "P-1", "session_context": {}}


def test_a_promote_that_loses_the_claim_writes_no_edge(monkeypatch):
    """The pending check is a read: two promotes, or a promote racing a dispute, each wrote an edge."""
    from api.models.document import PromoteQuarantineRequest
    from api.routers import governance

    edges = []

    class Graph:
        def __init__(self, *_a):
            pass

        async def merge_document_node(self, *_a):
            pass

        async def create_knowledge_edge(self, **kw):
            edges.append(kw)
            return {"edge_id": "e", "conflict": None, "written": True}

    monkeypatch.setattr(governance, "GraphService", Graph)
    payload = PromoteQuarantineRequest(authority_level=4, relationship_type="DOCUMENTED_BY")
    sb = Scripted({"quarantine_items": [dict(_PENDING)]}, claim_lost=True)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(governance.promote_quarantine_item("i-2", payload, sb, None, ADMIN))
    assert exc.value.status_code == 409 and edges == []


def test_a_promote_with_no_asset_node_goes_back_to_the_queue(monkeypatch):
    """MATCH found no asset node, so no edge existed, yet the item read promoted."""
    from api.models.document import PromoteQuarantineRequest
    from api.routers import governance

    class Graph:
        def __init__(self, *_a):
            pass

        async def merge_document_node(self, *_a):
            pass

        async def create_knowledge_edge(self, **_kw):
            return {"edge_id": "e", "conflict": None, "written": False}

    monkeypatch.setattr(governance, "GraphService", Graph)
    payload = PromoteQuarantineRequest(authority_level=4, relationship_type="DOCUMENTED_BY")
    sb = Scripted({"quarantine_items": [dict(_PENDING)]})
    with pytest.raises(HTTPException) as exc:
        asyncio.run(governance.promote_quarantine_item("i-2", payload, sb, None, ADMIN))
    assert exc.value.status_code == 409
    statuses = [p.get("review_status") for t, op, p in sb.writes if t == "quarantine_items"]
    assert statuses == ["promoted", "pending"]
    assert not [p for t, op, p in sb.writes if t == "audit_log"]


@pytest.mark.parametrize("role, kept", [("demo", 4), ("reliability", 1), ("admin", 1)])
def test_only_a_role_that_may_assert_authority_promotes_above_level_4(monkeypatch, role, kept):
    """Uploads were capped, promotion was not: the demo account could file a level 1 fact, which clears the
    safety gate for everyone reading the showcase."""
    from api.models.document import PromoteQuarantineRequest
    from api.routers import governance

    levels = []

    class Graph:
        def __init__(self, *_a):
            pass

        async def merge_document_node(self, _id, props):
            levels.append(props["authority_level"])

        async def create_knowledge_edge(self, **kw):
            levels.append(kw["authority_level"])
            return {"edge_id": "e", "conflict": None, "written": True}

    monkeypatch.setattr(governance, "GraphService", Graph)
    sb = Scripted({"quarantine_items": [{**_PENDING, "asset_id": "DEMO-P-1"}]})
    payload = PromoteQuarantineRequest(authority_level=1, relationship_type="DOCUMENTED_BY")
    out = asyncio.run(governance.promote_quarantine_item("i-2", payload, sb, None, {"user_id": "u", "role": role}))
    audit = next(p for t, _op, p in sb.writes if t == "audit_log")
    assert levels == [kept, kept] and out["authority_level"] == kept
    assert audit["details"]["authority_level"] == kept and audit["details"]["requested_authority_level"] == 1


def test_a_moc_decided_meanwhile_is_not_overwritten():
    from api.routers import governance

    moc = {"moc_id": "m-1", "status": "pending_approval"}
    with pytest.raises(HTTPException) as exc:
        asyncio.run(governance._decide_moc(Scripted({}, claim_lost=True), moc, {"status": "approved"}))
    assert exc.value.status_code == 409
    asyncio.run(governance._decide_moc(Scripted({}), moc, {"status": "approved"}))


async def test_a_real_event_is_not_filed_on_a_showcase_asset_by_its_alias(monkeypatch):
    from api.routers import events

    async def canonical(*_a, **_k):
        return "DEMO-P-1101A"

    monkeypatch.setattr("api.routers.assets.resolve_canonical_asset_id", canonical)
    with pytest.raises(HTTPException) as exc:
        await events._canonical_asset("P-1101A", None, Scripted({}), {"user_id": "e", "role": "engineer"})
    assert exc.value.status_code == 404


def test_a_dispute_that_loses_the_claim_is_refused():
    from api.routers import governance

    sb = Scripted({"quarantine_items": [dict(_PENDING)]}, claim_lost=True)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(governance.dispute_quarantine_item("i-2", ADMIN, sb, {"reason": "x"}))
    assert exc.value.status_code == 409


def test_an_moc_approval_whose_graph_step_fails_stays_open_for_a_retry(monkeypatch):
    """Approved first, a graph failure left the old edge open and the retry refused as already approved."""
    from api.routers import governance

    async def broken(*_a, **_k):
        raise RuntimeError("neo4j unreachable")

    monkeypatch.setattr(governance, "_resolve_moc_conflict", broken)
    sb = Scripted({"moc_items": [{"moc_id": "MOC-1", "status": "pending_approval", "conflict_id": "c-1"}]})
    with pytest.raises(RuntimeError):
        asyncio.run(governance.approve_moc_item("MOC-1", sb, None, ADMIN, {}))
    assert not [p for t, op, p in sb.writes if t == "moc_items"]


def test_a_rejected_moc_cannot_be_approved():
    from api.routers import governance

    sb = Scripted({"moc_items": [{"moc_id": "MOC-1", "status": "rejected", "conflict_id": None}]})
    with pytest.raises(HTTPException) as exc:
        asyncio.run(governance.approve_moc_item("MOC-1", sb, None, ADMIN, {}))
    assert exc.value.status_code == 409 and sb.writes == []


@pytest.mark.parametrize("action, key", [
    ("document_supersede_requested", "moc_id"), ("document_superseded", "moc_created"), ("deviation_flag_resolved", "moc_id"),
])
def test_whoever_asked_for_a_change_cannot_approve_it(monkeypatch, action, key):
    from api.routers import governance

    async def effects(*_a, **_k):
        return None

    async def showcase(*_a, **_k):
        return True

    monkeypatch.setattr(governance, "_resolve_moc_conflict", effects)
    monkeypatch.setattr("api.services.tenant.is_showcase_row", showcase)

    class Db(Scripted):
        """The audit log holds one request, by u-asker."""

        def execute(self):
            if self._table == "audit_log" and self._op == "select":
                wanted = {("action", action), ("performed_by", "u-asker"), (f"details->>{key}", "MOC-1")}
                return SimpleNamespace(data=[{"performed_by": "u-asker"}] if set(self._eqs) == wanted else [])
            return super().execute()

    def approve(user_id, role):
        sb = Db({"moc_items": [{"moc_id": "MOC-1", "status": "pending_approval", "conflict_id": None}]})
        out = asyncio.run(governance.approve_moc_item("MOC-1", sb, None, {"user_id": user_id, "role": role}, {}))
        return out["status"]

    with pytest.raises(HTTPException) as exc:
        approve("u-asker", "admin")
    assert exc.value.status_code == 403
    assert approve("u-other", "engineer") == "approved"
    assert approve("u-asker", "demo") == "approved"  # one shared login, on showcase records only


def test_a_second_resolve_of_an_administrative_conflict_is_refused():
    """A second resolve overwrote who resolved it and when, and logged a second resolution."""
    from api.routers import governance

    cid = "7c9e6679-7425-40de-944b-e07fc1f90ae7"
    sb = Scripted({"knowledge_conflicts": [{"conflict_id": cid, "track": "administrative", "status": "resolved"}]})
    with pytest.raises(HTTPException) as exc:
        asyncio.run(governance.resolve_conflict(cid, ADMIN, sb, {"note": "x"}))
    assert exc.value.status_code == 409 and sb.writes == []


def test_an_oversized_conflict_resolution_is_refused():
    from api.routers import governance

    with pytest.raises(HTTPException) as exc:
        asyncio.run(governance.resolve_conflict("c", ADMIN, Scripted({}), {"note": "x" * 5000}))
    assert exc.value.status_code == 422


def test_an_ocr_decision_another_reviewer_took_first_is_refused():
    """Release and reject each read the job held; a release racing a reject started extraction on a
    rejected scan."""
    from api.routers import documents

    held = {"job_id": "j-1", "document_id": "D", "pipeline_stage": "review_required", "review_pending": 1}
    sb = Scripted({"extraction_jobs": [held]}, claim_lost=True)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(documents.reject_held_document("D", sb, None, ADMIN))
    assert exc.value.status_code == 409
    with pytest.raises(HTTPException) as exc:
        asyncio.run(documents._claim_held(sb, held))
    assert exc.value.status_code == 409


def test_an_alias_decided_by_someone_else_first_is_not_audited(monkeypatch):
    """Confirm read the alias open, a reject deleted it, and confirm still logged `asset_alias_confirmed`."""
    from api.routers import assets

    async def ok(*_a, **_k):
        return {}

    monkeypatch.setattr(assets, "scoped_asset", ok)
    monkeypatch.setattr(assets, "GraphService", lambda *_a: None)
    sb = Scripted({"asset_alias_map": [{"alias": "P/101", "canonical_asset_id": "P-1", "confirmed": False}]}, claim_lost=True)
    for decide in (assets.confirm_asset_alias, assets.reject_asset_alias):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(decide("P-1", "P/101", None, sb, ADMIN))
        assert exc.value.status_code == 409
    assert not [t for t, op, _ in sb.writes if t == "audit_log"]


async def test_a_confirmed_alias_is_not_registered_as_a_second_asset():
    from api.routers.assets import confirmed_alias_targets

    class Aliases:
        def table(self, _n):
            return self

        def __getattr__(self, _f):
            return lambda *_a, **_k: self

        def execute(self):
            return SimpleNamespace(data=[{"alias": "P-101", "canonical_asset_id": "EQ-101"}, {"alias": "EQ-7", "canonical_asset_id": "EQ-7"},
                                         {"alias": "P-1101A", "canonical_asset_id": "DEMO-P-1101A"}])

    assert await confirmed_alias_targets(Aliases(), ["P-101", "EQ-7"]) == {"P-101": "EQ-101"}
    assert await confirmed_alias_targets(Aliases(), []) == {}
