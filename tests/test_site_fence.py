"""Another plant's records, and text no table can hold, are refused before any handler runs.

Service-free: fakes only. No stack, no secrets, no network.
"""

from types import SimpleNamespace

import pytest
from fastapi import Body, Depends, FastAPI, Form, HTTPException, UploadFile
from fastapi.testclient import TestClient

from api import dependencies as deps
from api.main import create_app
from api.routers import annotations, elicitation, events
from api.services import tenant
from tests.fakes import Tables

PEOPLE = {
    "own": {"user_id": "u-1", "role": "engineer", "site_id": "SITE_001"},
    "other": {"user_id": "u-2", "role": "engineer", "site_id": "SITE_002"},
    "auditor": {"user_id": "u-3", "role": "compliance", "site_id": "SITE_002"},
    "admin": {"user_id": "u-4", "role": "admin"},
    "demo": {"user_id": "u-5", "role": "demo"},
    "nowhere": {"user_id": "u-6", "role": "engineer"},
}
ID = "0b1f3a52-6a53-4a5e-9c7e-0a4d6f3c2b1{}"
RECORDS = {
    "/documents/D-1": 404, "/documents/PROMOTED-" + ID.format(1): 404, "/conflicts/" + ID.format(1): 404, "/moc/M-1": 404, "/items/" + ID.format(1): 404,
    # No equipment of their own: the document they are about decides.
    "/moc/MOC-SUP-1": 404, "/items/" + ID.format(2): 404,
    "/items/" + ID.format(4): 404,  # a part of a drawing
    "/items/" + ID.format(5): 404,  # a shift handover reported as wrong, or an interview: no equipment, the item names the site
    "/documents/D-LINKED": 404,  # filed by an account with no site: the plant of the one asset it is about
    # Nothing on it names a site, it is about two plants, or there is no such record: the handler answers.
    "/items/" + ID.format(3): 200, "/documents/D-NONE": 200, "/documents/D-BOTH": 200, "/documents/D-GONE": 200, "/conflicts/not-a-uuid": 200, "/moc/M-GONE": 200,
}


@pytest.fixture
def client(monkeypatch):
    async def resolve(token, _settings):
        return PEOPLE.get(token)

    monkeypatch.setattr(deps, "resolve_token", resolve)
    db = Tables(
        assets=[{"asset_id": "P-1", "site_id": "SITE_001"}, {"asset_id": "P-2", "site_id": "SITE_002"}],
        documents=[{"document_id": "D-1", "access_tags": {"site_id": "SITE_001"}}, {"document_id": "D-NONE", "access_tags": None},
                   {"document_id": "D-LINKED", "access_tags": {"site_id": None}}, {"document_id": "D-BOTH", "access_tags": {"site_id": None}}],
        document_asset_links=[{"document_id": "D-LINKED", "asset_id": "P-1"}, {"document_id": "D-BOTH", "asset_id": "P-1"}, {"document_id": "D-BOTH", "asset_id": "P-2"}],
        knowledge_conflicts=[{"conflict_id": ID.format(1), "asset_id": "P-1"}],
        moc_items=[{"moc_id": "M-1", "asset_id": "P-1"}, {"moc_id": "MOC-SUP-1", "asset_id": None, "conflicting_sources": [{"old": "D-1", "new": "D-2"}]}],
        quarantine_items=[{"item_id": ID.format(1), "asset_id": "P-1"}, {"item_id": ID.format(2), "asset_id": None, "session_context": {"document_id": "D-1"}},
                          {"item_id": ID.format(3), "asset_id": None, "session_context": None},
                          {"item_id": ID.format(4), "asset_id": None, "session_context": {"source_document_id": "D-1", "tag": "XV-1"}},
                          {"item_id": ID.format(5), "asset_id": None, "session_context": {"kind": "brief_recheck", "site_id": "SITE_001"}}],
    )
    app = FastAPI(dependencies=[Depends(deps.site_fence), Depends(deps.storable_text)])
    app.dependency_overrides[deps.get_settings] = lambda: None
    app.dependency_overrides[deps.get_db] = lambda: db
    for path in ("/documents/{document_id}", "/conflicts/{conflict_id}", "/moc/{moc_id}", "/items/{item_id}"):
        app.add_api_route(path, lambda: "ok", methods=["GET", "POST"])

    async def note(body: dict = Body(default={})):
        return body

    async def form(text: str = Form("")):
        return text

    app.add_api_route("/note", note, methods=["POST"])
    app.add_api_route("/form", form, methods=["POST"])
    return TestClient(app)


@pytest.mark.parametrize("path", RECORDS)
@pytest.mark.parametrize("method", ["get", "post"])
def test_a_record_of_another_plant_is_not_there(client, method, path):
    def status(person):
        return getattr(client, method)(path, headers={"Authorization": f"Bearer {person}"}).status_code

    assert [status(p) for p in ("other", "auditor")] == [RECORDS[path]] * 2
    assert [status(p) for p in ("own", "admin", "demo")] == [200] * 3
    assert status("nowhere") == 403  # an account without a site has none, not all
    assert status("forged") == 200  # the route's own sign-in check answers


def test_the_fence_is_installed_and_covers_every_route_of_these_records():
    installed = [d.dependency for d in create_app().router.dependencies]
    assert deps.site_fence in installed
    assert installed[0] is deps.storable_text  # the others look the id in the address up


@pytest.mark.parametrize("bad", ['{"note": "a\\u0000b"}', '{"note": {"x": ["\\ud800"]}}', '{"a\\u0000": 1}', '{"note": NaN}', '{"note": [1, -Infinity]}'])
def test_text_no_table_can_hold_is_refused_before_anything_is_written(client, bad):
    assert client.post("/note", content=bad, headers={"Content-Type": "application/json"}).status_code == 422


def test_the_address_and_a_form_are_checked_too_and_ordinary_text_passes(client):
    assert client.post("/note?asset_id=a%00b").status_code == 422
    assert client.get("/documents/D%00").status_code == 422
    assert client.post("/form", data={"text": "a\x00b"}).status_code == 422
    assert client.post("/form", data={"text": "ठीक है 😀"}).json() == "ठीक है 😀"
    good = {"note": "16.2 bar, µ, ठीक, 😀, \\u0000 written out", "n": [1.5, None, True]}
    assert client.post("/note", json=good).json() == good


def test_a_body_nested_too_deep_to_read_is_left_to_the_handler(client):
    assert client.post("/documents/D-NONE", content="[" * 200_000, headers={"Content-Type": "application/json"}).status_code == 200


def test_the_name_of_a_file_is_checked_too(client):
    async def name_of(file: UploadFile):
        return file.filename

    client.app.add_api_route("/file", name_of, methods=["POST"])
    assert client.post("/file", files={"file": ("a.txt", b"x")}).json() == "a.txt"
    raw = b'--b\r\nContent-Disposition: form-data; name="file"; filename="a\x00b.txt"\r\n\r\nx\r\n--b--\r\n'
    assert client.post("/file", content=raw, headers={"Content-Type": "multipart/form-data; boundary=b"}).status_code == 422


async def test_a_correction_names_a_document_of_the_callers_own_plant():
    db = Tables(documents=[{"document_id": "D-1", "access_tags": {"site_id": "SITE_001"}}])
    for who, allowed in {"own": True, "other": False, "admin": True}.items():
        if allowed:
            assert (await annotations.list_annotations(PEOPLE[who], db, "D-1", 10, 0))["items"] == []
            continue
        for call in (annotations.list_annotations(PEOPLE[who], db, "D-1", 10, 0),
                     annotations.create_annotation(SimpleNamespace(document_id="D-1"), PEOPLE[who], db)):
            with pytest.raises(HTTPException) as refused:
                await call
            assert refused.value.status_code == 404


async def test_another_plants_interview_programmes_are_not_there():
    programmes = [{"id": n, "personnel_id": p, "personnel_email": f"{p}@x", "status": "scheduled", "total_sessions": 1, "created_at": "2026-06-01T00:00:00Z"} for n, p in (("s-1", "A"), ("s-2", "B"), ("s-3", "C"), ("s-4", "u-6"))]
    db = Tables(
        offboarding_sessions=programmes,
        audit_log=[{"action": "offboarding_programme_created", "entity_id": "s-1", "details": {"site_id": "SITE_001"}},
                   {"action": "offboarding_programme_created", "entity_id": "s-2", "details": {}}],
        operational_events=[
            {"event_type": "work_order_created", "site_id": site, "received_at": f"2026-{month}-01T00:00:00Z", "payload": {"assigned_technician_id": p}}
            for site, month, p in (("SITE_001", "05", "B"), ("SITE_002", "05", "A"), ("SITE_002", "07", "B"))],  # the last one came after the programme
    )

    async def seen(who):
        return [i["id"] for i in (await elicitation.list_offboarding_programmes(PEOPLE[who], db))["items"]]

    assert await seen("own") == await seen("admin") == ["s-1", "s-2", "s-3", "s-4"]
    assert await seen("other") == ["s-3", "s-4"]  # nothing on them names a site
    assert await seen("nowhere") == ["s-4"]  # their own
    with pytest.raises(HTTPException) as refused:
        await elicitation._guard_session(db, "s-2", PEOPLE["other"])
    assert refused.value.status_code == 404


async def test_a_limit_to_check_is_not_settled_as_a_deviation():
    """An engineer could dismiss it there, and confirming it marked it promoted without storing the limit."""
    db = Tables(quarantine_items=[{"item_id": ID.format(1), "input_type": "deviation_flag", "review_status": "pending", "submitted_by": tenant.PIPELINE_SUBMITTER, "asset_id": "P-1"}])
    with pytest.raises(HTTPException) as refused:
        await events.resolve_deviation_flag(ID.format(1), SimpleNamespace(resolution="disputed"), db, PEOPLE["own"])
    assert refused.value.status_code == 409 and db.tables["quarantine_items"][0]["review_status"] == "pending"


async def test_nobody_takes_a_fact_out_of_force_at_a_plant_they_do_not_belong_to():
    """A paper that names no plant can set limits at two: an engineer of one replaced it for both."""
    from api.routers.documents import _refuse_for_another_plant

    db = Tables(assets=[{"asset_id": "P-1", "site_id": "SITE_001"}, {"asset_id": "P-2", "site_id": "SITE_002"}])
    class Graph:
        async def assets_of(self, document):
            return ["P-1", "P-2"] if document == "D-BOTH" else ["P-1"]

    await _refuse_for_another_plant(db, Graph(), PEOPLE["own"], "D-1")
    await _refuse_for_another_plant(db, Graph(), PEOPLE["admin"], "D-BOTH")
    with pytest.raises(HTTPException) as refused:
        await _refuse_for_another_plant(db, Graph(), PEOPLE["own"], "D-BOTH")
    assert refused.value.status_code == 403


TWINS = [  # P-101 at two plants, P-7 on two machines of one plant, P-9 is a tag and another machine's id
    {"asset_id": "A-1", "site_id": "SITE_001", "tag_number": "P-101"}, {"asset_id": "B-1", "site_id": "SITE_002", "tag_number": "P-101"},
    {"asset_id": "A-7", "site_id": "SITE_001", "tag_number": "P-7"}, {"asset_id": "A-8", "site_id": "SITE_001", "tag_number": "P-7"},
    {"asset_id": "P-9", "site_id": "SITE_001", "tag_number": "P-9"}, {"asset_id": "A-9", "site_id": "SITE_001", "tag_number": "P-9"},
    {"asset_id": "DEMO-P-11", "site_id": "SITE_DEMO", "tag_number": "DEMO-P-11"}, {"asset_id": "B-5", "site_id": "SITE_002", "tag_number": "P-5"}]
NAMES = [{"alias": "P-101", "canonical_asset_id": "A-1", "confirmed": True}, {"alias": "P-7", "canonical_asset_id": "A-7", "confirmed": True}, {"alias": "P-11", "canonical_asset_id": "DEMO-P-11", "confirmed": True}]


@pytest.mark.parametrize("who, name, site, report, meant", [
    ("own", "P-101", "SITE_001", False, "A-1"), ("other", "P-101", "SITE_002", False, "B-1"), ("admin", "P-101", "SITE_002", False, "B-1"),
    ("admin", "P-101", "Plant 1", False, 409), ("admin", "P-101", "", False, 409),  # a site nobody knows decides nothing
    ("admin", "P-5", "site_002", False, "B-5"), ("admin", "P-5", "SITE_001", False, 404), ("own", "P-5", "SITE_001", True, 404), ("own", "B-5", "SITE_001", True, 404),
    ("own", "P-7", "SITE_001", False, 409), ("own", "P-7", "SITE_001", True, 409), ("own", "A-8", "SITE_001", True, "A-8"), ("own", "P-9", "SITE_001", True, "P-9"),
    ("admin", "B-1", "SITE_001", True, "B-1"), ("own", "DEMO-P-11", "SITE_001", True, "DEMO-P-11"),  # what a person saw is never lost to their home site
    ("own", " p-101 ", "SITE_001", False, "A-1"), ("own", "P 101", "SITE_001", True, "A-1"),
    ("own", "P-11", "SITE_001", True, 404)])  # a real event is not filed on a showcase asset by its alias
async def test_a_name_means_the_machine_of_its_own_plant_or_is_refused(monkeypatch, who, name, site, report, meant):
    from api.routers.events import _canonical_asset
    from api.services import tenant

    monkeypatch.setattr(tenant, "VISIBLE_TO_ALL", True)
    ask = _canonical_asset(name, Tables(assets=TWINS, asset_alias_map=NAMES), PEOPLE[who], site, report=report)
    if isinstance(meant, str):
        assert await ask == meant
        return
    with pytest.raises(HTTPException) as refused:
        await ask
    assert refused.value.status_code == meant
    assert who != "own" or "B-1" not in refused.value.detail and "B-5" not in refused.value.detail.replace(f"'{name}'", "")


async def test_an_event_is_filed_under_the_site_its_equipment_is_registered_at():
    from api.models.event import PTWEvent
    from api.routers.events import _at_its_plant

    db = Tables(assets=TWINS)
    sent = PTWEvent(source_system="PTW", site_id="Plant 1", ptw_id="1", work_area="x", asset_ids=["A-1"], ptw_type="hot", issuing_engineer_id="u")
    await _at_its_plant(sent, db, ["A-1", "A-7"])
    assert sent.site_id == "SITE_001" and sent.extra == {"site_id": "Plant 1"}
    with pytest.raises(HTTPException) as refused:
        await _at_its_plant(sent, db, ["A-1", "B-1"])
    assert refused.value.status_code == 422


async def test_a_new_asset_does_not_hang_under_another_plants_parent():
    from api.routers.assets import _parent_at

    db = Tables(assets=TWINS, asset_alias_map=NAMES)
    assert (await _parent_at(db, "P-101", "SITE_001"), await _parent_at(db, "P-101", "SITE_002")) == ("A-1", "B-1")
    for name, site in (("B-1", "SITE_001"), ("P-5", "SITE_001"), ("P-7", "SITE_001"), ("NOT-THERE", "SITE_001")):
        with pytest.raises(HTTPException) as refused:
            await _parent_at(db, name, site)
        assert refused.value.status_code == 422 and "B-5" not in refused.value.detail


@pytest.mark.parametrize("who, works_at, sent", [("own", "SITE_001", True), ("own", "SITE_002", False), ("own", None, True), ("admin", "SITE_002", True)])
async def test_a_brief_is_not_addressed_to_a_person_of_another_plant(who, works_at, sent):
    db = SimpleNamespace(auth=SimpleNamespace(get_user_by_id=lambda _id: SimpleNamespace(user=SimpleNamespace(app_metadata={"site_id": works_at}))))
    ask = deps.same_site_recipient(db, PEOPLE[who], ID.format(9), "SITE_001")
    if sent:
        return await ask
    with pytest.raises(HTTPException) as refused:
        await ask
    assert refused.value.status_code == 422


@pytest.mark.parametrize("address, sent", [("site-SITE_001", True), ("site-SITE_002", False), ("site-", False), ("site-SITE_DEMO", False)])
async def test_a_permit_is_not_sent_to_everyone_of_another_plant(address, sent):
    """That plant's people signed it, and the plant that works under it could not open it."""
    ask = deps.same_site_recipient(None, PEOPLE["own"], address, "SITE_001")
    if sent:
        return await ask
    with pytest.raises(HTTPException) as refused:
        await ask
    assert refused.value.status_code == 422


def test_a_request_nested_without_end_is_refused_before_it_is_stored(client):
    """Stored in the audit log, it could not be read again: the log answered 500 to everyone from then on."""
    def sent(depth):
        return client.post("/note", content='{"reason": ' + "[" * depth + "]" * depth + "}", headers={"Content-Type": "application/json"}).status_code
    assert [sent(n) for n in (5, 30, 900)] == [200, 422, 422]


def test_a_permit_number_has_one_spelling():
    from api.models.event import PTWEvent
    assert {PTWEvent._one_spelling(n) for n in ("PTW-X1", " ptw-x1 ", "PTW\u2013X1", "PTW\u2011X1\u200b", "PTW\u2212X1", "PTW\u2043X1", "PTW\u2500X1", "PTW -X1", "PTW-\uff38\uff11")} == {"PTW-X1"} and PTWEvent._one_spelling("PTW-X\u00b2") != "PTW-X2"


def test_a_paper_belongs_to_the_plant_of_its_equipment():
    from api.routers.documents import _access_tags

    assert _access_tags(PEOPLE["admin"], 4, "SITE_002")["site_id"] == "SITE_002"
    assert _access_tags(PEOPLE["own"], 4)["site_id"] == "SITE_001"
