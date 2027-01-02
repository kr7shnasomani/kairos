"""
PTW dual sign-off (Layer 8, architecture Flow B) — pure logic, no network, no DSQL.

Guards the bug this endpoint was written to fix: `ack` deliberately withholds
`acknowledged_at` for PTW briefs, so without a working countersign path a
safety-critical brief could never reach acknowledged state at all.
"""

import pytest
from fastapi import HTTPException

from api.routers.briefs import countersign_brief

ENGINEER = {"user_id": "eng-1", "role": "engineer", "site_id": "SITE_001"}
RELIABILITY = {"user_id": "rel-1", "role": "reliability", "site_id": "SITE_001"}


class _Query:
    """Chainable stand-in for the query builder."""

    def __init__(self, table: str, rows: list[dict], sink: dict, lost_race: bool = False):
        self._table, self._rows, self._sink, self._lost_race = table, rows, sink, lost_race
        self._updating = False

    def select(self, *_a, **_kw):
        return self

    def eq(self, *_a):
        return self

    def in_(self, *_a):
        return self

    def is_(self, *_a):
        return self

    def order(self, *_a, **_k):
        return self

    def range(self, *_a):
        return self

    def neq(self, *_a):
        return self

    def limit(self, _n):
        return self

    def update(self, payload):
        self._sink.setdefault("updates", []).append((self._table, payload))
        self._updating = True
        return self

    def insert(self, payload):
        self._sink.setdefault("inserts", []).append((self._table, payload))
        return self

    def execute(self):
        # `lost_race`: another signer's conditional update landed first, so this one matches no row.
        rows = [] if self._table == "quarantine_items" or self._updating and self._lost_race else self._rows
        return type("Result", (), {"data": rows})()


class FakeDb:
    def __init__(self, brief_row: dict | None, lost_race: bool = False):
        self._brief_row, self._lost_race = brief_row, lost_race
        self.sink: dict = {}

    def table(self, name: str):
        rows = [self._brief_row] if (name == "briefs" and self._brief_row) else []
        if name == "assets":
            # The permit's asset sits on the countersigner's site (the site check since 2026-11-30).
            rows = [{"site_id": "SITE_001"}]
        return _Query(name, rows, self.sink, self._lost_race)


def _brief(**overrides) -> dict:
    row = {
        "brief_id": "b-1",
        "asset_id": "EQ-101",
        "recipient_user_id": ENGINEER["user_id"],
        "requires_countersignature": True,
        "acknowledged_by": ENGINEER["user_id"],
        "acknowledged_at": None,
        "countersigned_by": None,
        "delivery_frozen": False,
    }
    row.update(overrides)
    return row


async def test_second_authority_completes_the_signature():
    sb = FakeDb(_brief())
    result = await countersign_brief("b-1", sb, RELIABILITY)

    assert result["status"] == "acknowledged"
    assert result["countersigned_by"] == RELIABILITY["user_id"]
    assert result["acknowledged_by"] == ENGINEER["user_id"]

    # acknowledged_at is set HERE, not at ack time — that is the whole fix.
    table, payload = sb.sink["updates"][0]
    assert table == "briefs"
    assert payload["acknowledged_at"] is not None
    assert payload["countersigned_at"] is not None

    audit_table, audit = sb.sink["inserts"][0]
    assert audit_table == "audit_log"
    assert audit["action"] == "brief_countersigned"


async def test_acknowledger_cannot_countersign_their_own_brief():
    """Two distinct humans is the point of Flow B; one user cannot supply both."""
    sb = FakeDb(_brief(acknowledged_by=RELIABILITY["user_id"]))
    with pytest.raises(HTTPException) as exc:
        await countersign_brief("b-1", sb, RELIABILITY)
    assert exc.value.status_code == 403
    assert "updates" not in sb.sink


async def test_cannot_countersign_before_acknowledgement():
    sb = FakeDb(_brief(acknowledged_by=None))
    with pytest.raises(HTTPException) as exc:
        await countersign_brief("b-1", sb, RELIABILITY)
    assert exc.value.status_code == 409
    assert "updates" not in sb.sink


async def test_countersigning_twice_is_rejected():
    sb = FakeDb(_brief(countersigned_by="rel-2"))
    with pytest.raises(HTTPException) as exc:
        await countersign_brief("b-1", sb, RELIABILITY)
    assert exc.value.status_code == 409


async def test_a_concurrent_countersign_that_lost_the_race_is_409_and_unsigned():
    sb = FakeDb(_brief(), lost_race=True)
    with pytest.raises(HTTPException) as exc:
        await countersign_brief("b-1", sb, RELIABILITY)
    assert exc.value.status_code == 409
    assert "inserts" not in sb.sink  # no signed audit row for the loser


async def test_a_concurrent_ack_that_lost_the_race_is_409_and_unsigned():
    from api.routers.briefs import ack_brief

    sb = FakeDb(_brief(acknowledged_by=None), lost_race=True)
    with pytest.raises(HTTPException) as exc:
        await ack_brief("b-1", ENGINEER, sb)
    assert exc.value.status_code == 409
    assert "inserts" not in sb.sink


async def test_non_ptw_brief_has_nothing_to_countersign():
    sb = FakeDb(_brief(requires_countersignature=False))
    with pytest.raises(HTTPException) as exc:
        await countersign_brief("b-1", sb, RELIABILITY)
    assert exc.value.status_code == 400


async def test_unknown_brief_is_404():
    sb = FakeDb(None)
    with pytest.raises(HTTPException) as exc:
        await countersign_brief("nope", sb, RELIABILITY)
    assert exc.value.status_code == 404


async def test_countersigner_is_not_the_recipient_and_must_still_succeed():
    """
    Regression, found only by running the flow against a real database.

    `countersign_brief` originally scoped its read with
    `.in_("recipient_user_id", _brief_recipients(current_user))`, copying `ack`. But Flow B's
    countersigner is *by definition* someone other than the person the brief was delivered to —
    so that filter matched nothing and every real countersign returned 404. The whole feature was
    unreachable in production while these tests passed, because the fake's `.in_()` is a
    passthrough and cannot reproduce a filter whose bug is its filtering.

    Authorisation is by role, not by delivery address.
    """
    sb = FakeDb(_brief(acknowledged_by=ENGINEER["user_id"]))
    # Recipient is a third party entirely — neither signer.
    sb._brief_row["recipient_user_id"] = "Rohit Menon"

    result = await countersign_brief("b-1", sb, RELIABILITY)

    assert result["status"] == "acknowledged"
    assert result["countersigned_by"] == RELIABILITY["user_id"]


async def test_a_permit_on_another_site_cannot_be_countersigned():
    """The countersign route was role-scoped only, so a reliability engineer on
    one site could sign another site's permit."""
    import pytest
    from fastapi import HTTPException

    class OtherSite(FakeDb):
        def table(self, name: str):
            if name == "assets":
                return _Query(name, [{"site_id": "SITE_002"}], self.sink)
            return super().table(name)

    sb = OtherSite(_brief(recipient_user_id="someone-on-site-2"))
    with pytest.raises(HTTPException) as exc:
        await countersign_brief("b-1", sb, RELIABILITY)
    assert exc.value.status_code == 404
    assert "updates" not in sb.sink



async def test_a_brief_of_a_permit_that_was_changed_cannot_be_signed():
    """Both signatures went onto the first brief after a second vessel had been added to the permit."""
    from api.routers.briefs import ack_brief, submit_feedback
    from api.models.brief import BriefFeedback
    from api.services.brief_facts import newer_permits
    from tests.fakes import Tables

    def row(brief, event, day, **more):
        return _brief(brief_id=brief, ptw_id="PTW-1", trigger_event_id=event, created_at=f"2026-06-0{day}T00:00:00Z", **more)

    briefs = [row("b-1", "e-1", 1), row("b-2", "e-2", 2, acknowledged_by=None), row("b-far", "e-far", 3)]  # the far plant uses the same number
    db = Tables(briefs=briefs, assets=[{"asset_id": "EQ-101", "site_id": "SITE_001"}], operational_events=[
        {"event_id": "e-1", "site_id": "SITE_001"}, {"event_id": "e-2", "site_id": "SITE_001"}, {"event_id": "e-far", "site_id": "SITE_002"}])
    db.tables["briefs"].sort(key=lambda b: b["created_at"], reverse=True)  # as the query asks
    assert await newer_permits(db, briefs) == {"b-1": "b-2"}
    with pytest.raises(HTTPException) as refused:
        await countersign_brief("b-1", db, RELIABILITY)
    assert refused.value.status_code == 409 and "newer brief" in refused.value.detail
    assert (await ack_brief("b-2", ENGINEER, db))["status"] == "pending_countersignature"
    # And another plant's staff cannot report it: they get the 404 that opening it gives.
    with pytest.raises(HTTPException) as refused:
        await submit_feedback("b-1", BriefFeedback(rating="incorrect"), {"user_id": "u-far", "role": "engineer", "site_id": "SITE_002"}, db)
    assert refused.value.status_code == 404


async def test_a_brief_held_by_a_deviation_flag_is_not_signed():
    """Someone reported that the equipment does not match its drawings; the permit could still be signed by both."""
    sb = FakeDb(_brief(delivery_frozen=True))
    with pytest.raises(HTTPException) as exc:
        await countersign_brief("b-1", sb, RELIABILITY)
    assert exc.value.status_code == 409 and "updates" not in sb.sink


async def test_a_permit_whose_drawing_was_replaced_cannot_be_signed_and_can_be_sent_again():
    from fastapi import HTTPException

    from api.routers.briefs import _refuse_held_or_changed
    from api.services.brief_facts import permit_drawn_again
    from tests.fakes import Tables

    brief = {"brief_id": "b-1", "ptw_id": "PTW-1", "asset_id": "P-1", "requires_countersignature": True, "created_at": "2026-12-01T00:00:00+00:00",
             "sources": [{"document_id": "D-1", "document_type": "pid_drawing"}, {"document_id": "D-2", "document_type": "procedure"}]}
    db = Tables(briefs=[brief], documents=[{"document_id": "D-1", "status": "active"}, {"document_id": "D-2", "status": "superseded"}], quarantine_items=[], assets=[],
                operational_events=[], asset_alias_map=[])
    await _refuse_held_or_changed(db, brief)
    assert not await permit_drawn_again(db, "PTW-1", "P-1")
    db.tables["documents"][0]["status"] = "superseded"
    assert await permit_drawn_again(db, "PTW-1", "P-1")
    with pytest.raises(HTTPException) as refused:
        await _refuse_held_or_changed(db, {k: v for k, v in brief.items() if k != "sources"})
    assert refused.value.status_code == 409 and "Send the permit again" in refused.value.detail
