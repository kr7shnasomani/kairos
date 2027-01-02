"""A deviation flag that waited on a phone, and its photo: filed once, dated, and without where it was taken.

Service-free: fakes only. No stack, no secrets, no network.
"""

import io
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from api.routers import events, governance
from api.s3_storage import StorageApiError
from api.services.image_utils import clean_photo
from fastapi import HTTPException
from PIL import Image
from postgrest.exceptions import APIError

FIELD = {"user_id": "u-1", "role": "field_worker"}
FLAG_ID = "0b6f7c1e-5a5e-4b8e-9b63-0a6f3f0f3a11"


class Store:
    """Tables that keep what is inserted and refuse the same item_id twice, and a bucket that never overwrites."""

    def __init__(self):
        self.tables, self.files, self.fail_audit, self.vault = {}, {}, False, self

    def table(self, name):
        self.name, self.op, self.payload, self.tests = name, "select", None, []
        return self

    def select(self, *_a):
        return self

    def limit(self, *_a):
        return self

    def eq(self, column, value):
        base, _, key = column.partition("->>")
        self.tests.append(lambda row: str((row.get(base) or {}).get(key)) == value if key else row.get(column) == value)
        return self

    def in_(self, column, values):
        self.tests.append(lambda row: row.get(column) in values)
        return self

    def neq(self, column, value):
        self.tests.append(lambda row: row.get(column) != value)
        return self

    def is_(self, column, _null):
        base, _, key = column.partition("->")
        self.tests.append(lambda row: not ((row.get(base) or {}).get(key) if key else row.get(base)))
        return self

    def insert(self, row):
        self.op, self.payload = "insert", row
        return self

    def update(self, values):
        self.op, self.payload = "update", values
        return self

    def execute(self):
        rows = self.tables.setdefault(self.name, [])
        if self.op == "insert":
            if self.name == "audit_log" and self.fail_audit:
                raise RuntimeError("database away")
            row = {"item_id": "made-by-the-table", "review_status": "pending", **self.payload}
            if self.name == "quarantine_items" and any(r["item_id"] == row["item_id"] for r in rows):
                raise APIError({"code": "23505", "message": "duplicate key"})
            rows.append(row)
            return SimpleNamespace(data=[row])
        found = [r for r in rows if all(test(r) for test in self.tests)]
        if self.op == "update":
            for row in found:
                row.update(self.payload)
        return SimpleNamespace(data=[dict(r) for r in found])

    def upload(self, path, data, _options=None):
        if path in self.files:
            raise StorageApiError("The resource already exists")
        self.files[path] = data

    def create_signed_url(self, path, _seconds, _options=None):
        return f"https://files.example/{path}"


@pytest.fixture
def db(monkeypatch):
    async def canonical(asset_id, *_a, **_k):
        return asset_id

    class Bus:
        def __init__(self, *_a):
            pass

        async def publish(self, *_a, **_k):
            return "1-0"

    monkeypatch.setattr(events, "_canonical_asset", canonical)
    monkeypatch.setattr(events, "EventBusService", Bus)
    store = Store()
    monkeypatch.setattr(events, "briefs_about", lambda db, asset, *_c: [b for b in db.tables["briefs"] if b["asset_id"] == asset and not b["acknowledged_at"]])
    store.tables["briefs"] = [{"brief_id": "b-1", "asset_id": "P-1", "acknowledged_at": None, "delivery_frozen": False}]
    return store


async def _flag(db, user=FIELD, **fields):
    from api.models.event import DeviationFlagEvent

    payload = DeviationFlagEvent(**{"asset_id": "P-1", "description": "Bypass line not on the drawing", "flag_id": FLAG_ID, **fields})
    return await events.flag_deviation(payload, user, db, None, SimpleNamespace(REDIS_STREAM_ALARMS="alarms"), None)


def _photo(size=(60, 40), fmt="JPEG", **save) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, "white").save(out, format=fmt, **save)
    return out.getvalue()


async def _attach(db, item_id, data, user=FIELD):
    async def read(limit):
        return data[:limit]

    return await events.attach_deviation_photo(item_id, SimpleNamespace(read=read), user, db)


async def test_a_flag_sent_twice_is_one_item_and_gets_the_same_answer(db):
    first, again = await _flag(db), await _flag(db)
    assert len(db.tables["quarantine_items"]) == 1 and len(db.tables["audit_log"]) == 1
    assert again["status"] == "duplicate" != first["status"]
    assert {k: v for k, v in again.items() if k != "status"} == {k: first[k] for k in again if k != "status"}


async def test_a_flag_whose_first_send_stopped_halfway_still_holds_the_briefs(db):
    """The row was written and the rest was not: "already filed" would have left the briefs readable."""
    db.fail_audit = True
    with pytest.raises(RuntimeError):
        await _flag(db)
    db.fail_audit, db.tables["briefs"][0]["delivery_frozen"] = False, False
    out = await _flag(db)
    assert len(db.tables["quarantine_items"]) == 1 and out["briefs_frozen"] == 1
    assert db.tables["briefs"][0]["delivery_frozen"] is True and len(db.tables["audit_log"]) == 1


async def test_a_half_filed_flag_resolved_since_holds_nothing(db):
    db.fail_audit = True
    with pytest.raises(RuntimeError):
        await _flag(db)
    db.fail_audit, db.tables["briefs"][0]["delivery_frozen"] = False, False
    db.tables["quarantine_items"][0]["review_status"] = "disputed"
    assert (await _flag(db))["briefs_frozen"] == 0 and db.tables["briefs"][0]["delivery_frozen"] is False


async def test_another_person_or_another_tag_is_another_flag(db):
    await _flag(db)
    await _flag(db, user={"user_id": "u-2", "role": "field_worker"})
    await _flag(db, asset_id="P-2")
    assert len({r["item_id"] for r in db.tables["quarantine_items"]}) == 3


async def test_a_flag_carries_when_it_was_made_but_never_a_time_to_come(db):
    await _flag(db, flagged_at="2026-01-02T09:00:00+05:30")
    await _flag(db, asset_id="P-2", flagged_at="2999-01-01T00:00:00Z")
    await _flag(db, asset_id="P-3", flag_id=None)
    made = [r["session_context"]["flagged_at"] for r in db.tables["quarantine_items"]]
    assert made[0] == "2026-01-02T03:30:00+00:00" and made[2] is None
    assert datetime.fromisoformat(made[1]) <= datetime.now(UTC)


def test_a_photo_loses_where_it_was_taken_and_stands_upright():
    exif = Image.Exif()
    exif[0x0112] = 6  # on its side
    exif[0x010F] = "SomePhone"
    exif.get_ifd(0x8825)[2] = (12.0, 58.0, 30.0)
    raw = _photo(exif=exif.tobytes(), comment=b"at the north gate")
    assert Image.open(io.BytesIO(raw)).getexif()
    clean = Image.open(io.BytesIO(clean_photo(raw)))
    assert not clean.getexif() and "comment" not in clean.info and clean.size == (40, 60)


@pytest.mark.parametrize("raw", [b"", b"%PDF-1.7", b"<svg xmlns='x'/>", _photo()[:200], _photo((20, 20), "GIF")])
def test_what_is_not_a_photo_is_refused_by_its_bytes(raw):
    assert clean_photo(raw) is None


def test_a_picture_too_large_to_open_safely_is_refused(monkeypatch):
    monkeypatch.setattr("api.services.ocr.MAX_RASTER_PIXELS", 100)
    monkeypatch.setattr("api.services.image_utils.MAX_DECODED_PIXELS", 100)
    assert clean_photo(_photo()) is None


async def test_a_photo_is_stored_once_and_the_reviewer_gets_a_link(db):
    item_id = (await _flag(db))["item_id"]
    with pytest.raises(HTTPException) as none_yet:
        await governance.get_quarantine_photo(item_id, FIELD, db)
    assert none_yet.value.status_code == 404
    assert (await _attach(db, item_id, _photo()))["status"] == "accepted"
    assert (await _attach(db, item_id, _photo()))["status"] == "duplicate"
    assert len(db.files) == 1 and [a["action"] for a in db.tables["audit_log"]][1:] == ["deviation_photo_added"]
    assert db.tables["quarantine_items"][0]["session_context"]["reported_by"] == "u-1"  # the rest of the context stays
    link = await governance.get_quarantine_photo(item_id, {"role": "reliability"}, db)
    assert link["signed_url"].endswith(next(iter(db.files)))
    with pytest.raises(HTTPException) as second:
        await _attach(db, item_id, _photo((10, 10)))
    assert second.value.status_code == 409


async def test_a_photo_does_not_overwrite_a_question_that_lands_first(db, monkeypatch):
    item_id = (await _flag(db))["item_id"]
    row, changed, asked = db.tables["quarantine_items"][0], events.changed, []

    def late(context, **values):
        if not asked:
            asked.append(1)
            row["session_context"] = {**row["session_context"], "info_requests": [{"question": "Which side?"}], "rev": 9}
        return changed(context, **values)

    monkeypatch.setattr(events, "changed", late)
    await _attach(db, item_id, _photo())
    assert row["session_context"]["info_requests"] and row["session_context"]["photo"]


async def test_a_photo_stored_by_a_send_that_stopped_is_still_attached(db):
    item_id = (await _flag(db))["item_id"]
    await _attach(db, item_id, _photo())
    db.tables["quarantine_items"][0]["session_context"].pop("photo")
    assert (await _attach(db, item_id, _photo()))["status"] == "accepted"
    assert db.tables["quarantine_items"][0]["session_context"]["photo"]


async def test_only_the_person_who_raised_the_flag_adds_its_photo(db):
    item_id = (await _flag(db))["item_id"]
    for user, data, code in (({"user_id": "u-2", "role": "admin"}, _photo(), 404), (FIELD, b"not a photo", 415),
                             (FIELD, b"x" * (events.MAX_PHOTO_MB * 1024 * 1024 + 1), 413),
                             ({"user_id": "u-1", "role": "demo"}, _photo(), 403)):
        with pytest.raises(HTTPException) as refused:
            await _attach(db, item_id, data, user)
        assert refused.value.status_code == code
    assert db.files == {}
