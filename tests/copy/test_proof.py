"""The checks of docs/facts-plan.md, "Proving it", on the throwaway copy: real databases, the real API and workers,
and the free model reading. Each test says what must happen. Run: make test-copy.
"""

import json
import random
import re
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

import httpx
import pytest

from api.cloud import connect
from api.config import settings
from api.services import conflicts
from api.services.graph import GraphService
from tests.conftest import BASE_URL, seed_password

SITE = "SITE_001"
db = connect()
PROCEDURE = "Operating procedure for {asset}\n\n1. Purpose. This procedure covers normal running of {asset}.\n2. Limits. The maximum operating pressure of {asset} is {value}.\n3. Walk the line and report any leak.\nCopy {copy}\n"


@pytest.fixture(scope="session")
def people():
    """Four engineers who can decide, by name, each signed in through the API."""
    signed_in = {}
    for name in ("ann", "ben", "cy", "dee"):
        email, password = f"{name}-{uuid.uuid4().hex[:6]}@kairos.local", f"Copy-{uuid.uuid4().hex[:12]}-1A"
        user_id = db.auth.create_user(email, password, {"role": "engineer", "site_id": SITE, "name": name})
        signed_in[name] = _sign_in(email, password)
        signed_in[name].user_id = user_id
    for role in ("admin", "compliance", "field_worker", "demo"):
        signed_in[role] = _sign_in(f"{role}@kairos.local", seed_password(role))
    return signed_in


def _sign_in(email, password):
    answer = httpx.post(f"{BASE_URL}/auth/login", json={"email": email, "password": password}, timeout=30)
    assert answer.status_code == 200, answer.text
    return httpx.Client(base_url=BASE_URL, headers={"Authorization": f"Bearer {answer.json()['access_token']}"}, timeout=120)


def new_asset(people, prefix="HX", **over):
    while db.table("assets").select("asset_id").eq("asset_id", tag := f"{prefix}-{random.randint(10000, 99999)}").execute().data:
        pass  # a copy that was used for long has many
    made = people["admin"].post("/assets/", json={
        "asset_id": tag, "tag_number": tag, "name": f"Heat exchanger {tag}", "equipment_class": "HEAT_EXCHANGER", "criticality": "critical",
        "site_id": SITE, "facility_id": "RPC", "eam_source": "proof", "confirmed_by_user_id": "proof", **over})
    assert made.status_code == 201, made.text
    return tag


def upload(client, asset, value, day, *, kind="procedure", text=PROCEDURE, wait=True, level=4):
    body = text.format(asset=asset, value=value, copy=uuid.uuid4().hex)
    sent = client.post("/documents/ingest", files={"file": (f"{kind}_{asset}_{uuid.uuid4().hex[:4]}.txt", body.encode(), "text/plain")},
                       data={"document_type": kind, "authority_level": str(level), "source_system": "proof", "asset_id": asset, **({"occurred_at": day} if day else {})})
    assert sent.status_code == 202, sent.text
    return finished(client, sent.json()["document_id"]) if wait else sent.json()["document_id"]


def finished(client, document, within=240):
    until = time.time() + within
    while time.time() < until:
        stage = client.get(f"/documents/{document}/status").json()
        if stage["pipeline_stage"] in ("complete", "failed", "review_required"):
            assert stage["pipeline_stage"] == "complete", stage
            return document
        time.sleep(1)
    raise AssertionError(f"{document} did not finish: {stage}")


def filed(asset):
    return db.table("knowledge_conflicts").select("*").eq("asset_id", asset).execute().data


def moc_of(conflict):
    return db.table("moc_items").select("*").eq("conflict_id", conflict["conflict_id"]).execute().data


def graph_call(work):
    """Run `work(graph)` on the real Neo4j."""
    import asyncio

    from neo4j import AsyncGraphDatabase

    async def go():
        async with AsyncGraphDatabase.driver(settings.NEO4J_URI, auth=(settings.NEO4J_USERNAME, settings.NEO4J_PASSWORD)) as driver:
            return await work(GraphService(driver, settings.NEO4J_DATABASE))
    return asyncio.run(go())


def in_force(asset):
    facts = graph_call(lambda g: g.limits_in_force(asset))
    return sorted((f["document_id"], f["value"], f["verification_status"]) for f in facts)


def disagreement(people, old_by="ann", new_by="ben", interval=False):
    """An old and a new value stored by the product's own code, without the model: for checks about deciding."""
    asset, papers = new_asset(people), []
    parameter, values = ("CLEANING_INTERVAL", ("6 months", "12 months")) if interval else ("MAX_OPERATING_PRESSURE", ("18.5 bar", "16.2 bar"))
    for who, value, day in ((old_by, values[0], "2024-01-01"), (new_by, values[1], "2025-01-01")):
        papers.append(set_limit(people, asset, who, value, day, parameter))
    [conflict] = filed(asset)
    return asset, papers, conflict


def set_limit(people, asset, who, value, day, parameter="MAX_OPERATING_PRESSURE"):
    paper = f"DOC-{uuid.uuid4().hex[:12].upper()}"
    db.table("documents").insert({"document_id": paper, "sha256_hash": uuid.uuid4().hex, "file_name": f"{paper}.txt", "file_size_bytes": 1, "mime_type": "text/plain", "document_type": "procedure", "authority_level": 4,
                                  "source_system": "proof", "ingested_by": people[who].user_id, "vault_url": f"s3://vault/{paper}", "access_tags": {"site_id": SITE}}).execute()

    async def store(graph):
        await graph.merge_document_node(paper, {"document_type": "procedure", "authority_level": 4})
        made = await graph.record_limit(asset_id=asset, parameter=parameter, value=value, quote=f"It is {value}.", valid_from=datetime.fromisoformat(f"{day}T00:00:00+00:00"),
                                        authority_level=4, document_id=paper, confidence=0.8, restated=False)
        await conflicts.raise_conflicts(db, graph, asset, made["edge_id"], datetime.now(UTC))
    graph_call(store)
    return paper


def together(*calls):
    """Run the calls at the same moment and return their status codes."""
    gate = threading.Barrier(len(calls))

    def run(call):
        gate.wait()
        return call().status_code
    with ThreadPoolExecutor(len(calls)) as pool:
        return list(pool.map(run, calls))


# --- 1 to 3: finding a disagreement, read from real files by the real model -------------------------


def test_two_documents_that_disagree_raise_one_conflict_with_both_sentences_and_a_change_draft(people):
    asset = new_asset(people)
    old, new = upload(people["ann"], asset, "18.5 bar", "2024-01-01"), upload(people["ben"], asset, "16.2 bar", "2025-01-01")
    [conflict] = filed(asset)
    a, b = conflict["source_a"], conflict["source_b"]
    assert (a["document_id"], a["value"], b["document_id"], b["value"]) == (old, "18.5 bar", new, "16.2 bar")
    assert "18.5 bar" in a["quote"] and "16.2 bar" in b["quote"] and conflict["track"] == "engineering"
    assert [m["status"] for m in moc_of(conflict)] == ["draft"]
    shown = people["cy"].get(f"/governance/conflicts/{conflict['conflict_id']}").json()
    assert shown["conflict"]["source_a"]["file_name"] and shown["both_can_stand"] is False


def test_the_newer_document_uploaded_first_gives_the_same_conflict(people):
    asset = new_asset(people)
    new, old = upload(people["ben"], asset, "16.2 bar", "2025-01-01"), upload(people["ann"], asset, "18.5 bar", "2024-01-01")
    [conflict] = filed(asset)
    assert (conflict["source_a"]["document_id"], conflict["source_b"]["document_id"]) == (old, new)


def test_a_bulletin_loaded_before_the_procedure_it_corrects_is_the_change_without_any_dates(people):
    asset = new_asset(people)
    bulletin = upload(people["admin"], asset, "16.2 bar", None, kind="oem_manual", level=3)
    procedure = upload(people["ann"], asset, "18.5 bar", None)
    [conflict] = filed(asset)
    assert (conflict["source_a"]["document_id"], conflict["source_b"]["document_id"]) == (procedure, bulletin)


def test_both_uploaded_at_the_same_moment_give_one_conflict_and_a_third_that_repeats_one_joins_it(people):
    asset = new_asset(people)
    papers = [(people["ann"], "18.5 bar", "2024-01-01"), (people["ben"], "16.2 bar", "2025-01-01")]
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(lambda p: upload(p[0], asset, p[1], p[2]), papers))
    [conflict] = filed(asset)
    third = upload(people["cy"], asset, "1,620 kPa", "2025-06-01")
    assert len(filed(asset)) == 1 and len(moc_of(conflict)) == 1
    shown = people["dee"].get(f"/governance/conflicts/{conflict['conflict_id']}").json()["conflict"]
    assert [d["document_id"] for d in shown["source_b"]["also"]] == [third]


# --- 4 to 8: deciding ---------------------------------------------------------------------------------


def test_nobody_decides_for_their_own_value_also_after_a_second_copy(people):
    """403 each time; somebody else can then finish it."""
    asset, _, conflict = disagreement(people)
    moc = f"/governance/moc/{moc_of(conflict)[0]['moc_id']}"
    assert people["ben"].post(f"{moc}/approve", json={}).status_code == 403
    assert people["ann"].post(f"{moc}/reject", json={"reason": "I want to keep mine"}).status_code == 403
    set_limit(people, asset, "ann", "16.2 bar", "2025-03-01")
    assert people["ann"].post(f"{moc}/reject", json={"reason": "again"}).status_code == 403
    assert people["ann"].post(f"{moc}/approve", json={}).status_code == 403
    assert people["cy"].post(f"{moc}/reject", json={"reason": "wrong bulletin"}).status_code == 200
    settle = f"/governance/conflicts/{conflict['conflict_id']}/resolve"
    assert people["ann"].post(settle, json={"resolution": "keep"}).status_code == 403
    assert people["dee"].post(settle, json={"resolution": "keep"}).status_code == 200
    assert {v for _, v, _ in in_force(asset)} == {"18.5 bar"}


@pytest.mark.parametrize("again", range(6))
def test_two_approvals_at_the_same_moment_count_once(people, again):
    asset, _, conflict = disagreement(people)
    moc = moc_of(conflict)[0]["moc_id"]
    codes = together(*[lambda who=who: people[who].post(f"/governance/moc/{moc}/approve", json={}) for who in ("cy", "dee")])
    assert sorted(codes) == [200, 409]
    rows = db.table("audit_log").select("performed_by").eq("action", "moc_approved").eq("entity_id", moc).execute().data
    assert len(rows) == 1 and moc_of(conflict)[0]["approved_by"] == rows[0]["performed_by"]
    assert [v for _, v, _ in in_force(asset)] == ["16.2 bar"]


@pytest.mark.parametrize("again", range(6))
def test_an_approval_and_a_rejection_at_the_same_moment_leave_one_clear_answer(people, again):
    asset, _, conflict = disagreement(people)
    moc = moc_of(conflict)[0]["moc_id"]
    codes = together(lambda: people["cy"].post(f"/governance/moc/{moc}/approve", json={}), lambda: people["dee"].post(f"/governance/moc/{moc}/reject", json={"reason": "no"}))
    assert sorted(codes) == [200, 409]
    approved = codes[0] == 200
    assert moc_of(conflict)[0]["status"] == ("approved" if approved else "rejected")
    assert sorted(v for _, v, _ in in_force(asset)) == (["16.2 bar"] if approved else ["16.2 bar", "18.5 bar"])


def test_approving_closes_the_old_value_everywhere_verifies_the_new_and_lists_what_still_says_it(people):
    asset = new_asset(people)
    old = upload(people["ann"], asset, "18.5 bar", "2024-01-01")
    second = upload(people["ann"], asset, "1,850 kPa", "2024-02-01")
    report = upload(people["ann"], asset, "18.5 bar", "2024-06-01", kind="inspection_report",
                    text="Inspection report for {asset}\n\nVisual inspection found no corrosion on {asset}. The maximum operating pressure on the name plate reads {value}.\nCopy {copy}\n")
    new = upload(people["ben"], asset, "16.2 bar", "2025-01-01")
    [conflict] = filed(asset)
    assert people["cy"].post(f"/governance/moc/{moc_of(conflict)[0]['moc_id']}/approve", json={}).status_code == 200
    assert in_force(asset) == [(new, "16.2 bar", "verified")]
    listed = people["dee"].get(f"/governance/conflicts/{conflict['conflict_id']}").json()["still_stated"]["documents"]
    assert {d["document_id"] for d in listed} == {old, second, report}
    assert people["dee"].get(f"/documents/{old}/old-values").json()["items"]


def test_a_bulletin_issued_again_can_still_be_approved(people):
    asset = new_asset(people)
    upload(people["ann"], asset, "18.5 bar", "2024-01-01")
    first = upload(people["ben"], asset, "16.2 bar", "2025-01-01")
    [conflict] = filed(asset)
    again = upload(people["ben"], asset, "16.2 bar", "2025-02-01")
    replaced = people["ben"].post(f"/documents/{first}/supersede", json={"new_document_id": again})
    assert replaced.status_code == 200, replaced.text
    done = people["cy"].post(f"/governance/moc/{moc_of(conflict)[0]['moc_id']}/approve", json={})
    assert done.status_code == 200, done.text
    assert in_force(asset) == [(again, "16.2 bar", "verified")]


def test_a_rejection_keeps_the_old_value_and_marks_only_the_refused_one_as_wrong(people):
    asset, (old, new), conflict = disagreement(people)

    async def temperature(graph):  # the same paper also sets a sound limit
        await graph.record_limit(asset_id=asset, parameter="MAX_OPERATING_TEMPERATURE", value="150 degC", quote="150 degC", valid_from=datetime(2025, 1, 1, tzinfo=UTC),
                                 authority_level=4, document_id=new, confidence=0.8, restated=False)
    graph_call(temperature)
    blast = people["cy"].get(f"/governance/blast-radius/{new}").json()
    assert (blast["affected_count"], len(blast["affected"])) == (1, 2)  # one asset, however many limits
    assert people["cy"].post(f"/governance/moc/{moc_of(conflict)[0]['moc_id']}/reject", json={"reason": "wrong vessel"}).status_code == 200
    assert people["dee"].post(f"/governance/conflicts/{conflict['conflict_id']}/resolve", json={"resolution": "keep"}).status_code == 200
    assert {(d, v) for d, v, _ in in_force(asset)} == {(old, "18.5 bar"), (new, "150 degC")}


def test_two_people_settle_one_interval_at_the_same_moment(people):
    asset, _, conflict = disagreement(people, interval=True)
    codes = together(*[lambda who=who: people[who].post(f"/governance/conflicts/{conflict['conflict_id']}/resolve", json={"resolution": "x"}) for who in ("cy", "dee")])
    assert sorted(codes) == [200, 409] and len(in_force(asset)) == 1


# --- 9 and 10: permits ----------------------------------------------------------------------------------


def drawing(people, asset, topology, verified_by="cy", leave=()):
    """A drawing stored by the pipeline's own step, from a fixed reading, then verified through the API."""
    import asyncio

    from workflows import document_pipeline
    document_pipeline._neo4j_driver = None  # the last one belongs to an event loop that has ended
    paper, job = f"DOC-{uuid.uuid4().hex[:12].upper()}", str(uuid.uuid4())
    db.table("documents").insert({"document_id": paper, "sha256_hash": uuid.uuid4().hex, "file_name": f"pid_{asset}.png", "file_size_bytes": 1, "mime_type": "image/png", "document_type": "pid_drawing", "authority_level": 4,
                                  "source_system": "proof", "ingested_by": people["ann"].user_id, "vault_url": f"s3://vault/{paper}", "access_tags": {"site_id": SITE}}).execute()
    db.table("extraction_jobs").insert({"job_id": job, "document_id": paper, "pipeline_stage": "queued"}).execute()
    db.table("quarantine_items").insert({"content": f"PID_TOPOLOGY_MANIFEST:{paper}", "input_type": "deviation_flag", "submitted_by": "extraction_pipeline",
                                         "session_context": {"source_document_id": paper, "element_type": "topology_manifest", "topology": topology, "topology_source": "vision_model"}}).execute()
    asyncio.run(document_pipeline.run_ocr(paper, "unused", "image/png", job, "pid_drawing"))
    known = [e["id"] for group in topology.values() for e in group if e["id"] not in leave]
    if known:
        done = people[verified_by].post(f"/documents/{paper}/topology/verify", json={"decisions": [{"element_id": e, "decision": "confirmed"} for e in known]})
        assert done.status_code == 200, done.text
    return paper


def permit(people, assets, sent_by="ann"):
    now = datetime.now(UTC).isoformat()
    sent = people[sent_by].post("/events/ptw", json={
        "event_id": str(uuid.uuid4()), "source_system": "proof", "site_id": SITE, "occurred_at": now, "received_at": now, "ptw_id": f"PTW-{uuid.uuid4().hex[:8].upper()}",
        "work_area": "Line 3", "asset_ids": assets, "ptw_type": "isolation", "issuing_engineer_id": people["ann"].user_id})
    assert sent.status_code == 202, sent.text
    return db.table("briefs").select("*").eq("trigger_event_id", sent.json()["event_id"]).execute().data[0]


def topology(asset, n):
    return {
        "equipment_nodes": [{"id": "E1", "tag": asset, "type": "vessel"}],
        "isolation_valves": [{"id": f"V{i}", "tag": f"XV-{n + i}", "type": "gate_valve", "normally_open": i % 2 == 0} for i in range(4)],
        "isolation_boundaries": [
            {"id": "B1", "boundary_id": "ISO-SUCTION", "description": f"Suction side of {asset}", "primary_isolations": [f"XV-{n}", f"XV-{n + 1} (bypass)"], "requires_double_block_bleed": True},
            {"id": "B2", "boundary_id": "ISO-DRAIN", "description": "Drain header", "primary_isolations": [f"XV-{n + 2}"]},
        ],
    }


def test_a_permit_on_a_fully_verified_drawing_names_every_valve_and_boundary(people):
    asset, n = new_asset(people, "VS"), random.randint(20000, 80000)
    drawing(people, asset, topology(asset, n))
    brief = permit(people, [asset])
    told = brief["body"] + json.dumps(brief["warnings"])
    for name in ("ISO-SUCTION", "ISO-DRAIN", f"XV-{n}", f"XV-{n + 1}", f"XV-{n + 3}"):
        assert name in told, f"{name} is silent"
    assert f"XV-{n}, gate valve, normally open" in brief["body"] and brief["requires_countersignature"]


def test_a_permit_on_a_partly_verified_drawing_says_so(people):
    asset, n = new_asset(people, "VS"), random.randint(20000, 80000)
    drawing(people, asset, topology(asset, n), leave=("V3", "B2"))
    warnings = " ".join(map(str, permit(people, [asset])["warnings"]))
    assert f"pid_{asset}.png has parts that are not verified" in warnings and f"XV-{n + 3}" in warnings and "ISO-DRAIN" in warnings


def test_a_permit_whose_drawing_nobody_verified_or_whose_record_is_missing_says_so(people):
    asset, n = new_asset(people, "VS"), random.randint(20000, 80000)
    paper = drawing(people, asset, topology(asset, n), leave=("E1", "V0", "V1", "V2", "V3", "B1", "B2"))
    brief = permit(people, [asset])
    assert "no drawing verified by an engineer gives them" in brief["body"] and f"pid_{asset}.png" in json.dumps(brief["warnings"])
    db.table("quarantine_items").update({"content": f"lost:{paper}"}).eq("content", f"PID_TOPOLOGY_MANIFEST:{paper}").execute()
    assert f"The record of drawing pid_{asset}.png is missing" in json.dumps(permit(people, [asset])["warnings"])


# --- 11: a value nobody checked ---------------------------------------------------------------------------


def test_an_unchecked_limit_reaches_no_brief_no_search_fact_and_no_unwarned_answer(people):
    asset = new_asset(people)
    upload(people["ann"], asset, "18.5 bar", "2024-01-01")
    upload(people["ben"], asset, "16.2 bar", "2025-01-01")
    from workers.brief_assembly import assemble_brief
    now = datetime.now(UTC).isoformat()
    event = {"event_id": str(uuid.uuid4()), "source_system": "proof", "site_id": SITE, "occurred_at": now, "received_at": now, "work_order_id": f"WO-{uuid.uuid4().hex[:8]}",
             "asset_id": asset, "failure_code": "TUBE_LEAK", "description": "Tube leak found on the shift round"}
    sent = people["ann"].post("/events/work-order", json=event)
    assert sent.status_code == 202, sent.text
    assemble_brief.delay("work_order_created", event | {"event_type": "work_order_created"})  # Kairos itself waits five minutes for events that belong with it
    until = time.time() + 60
    while not (briefs := db.table("briefs").select("body, warnings, action_items").eq("asset_id", asset).execute().data) and time.time() < until:
        time.sleep(1)
    written = json.dumps(briefs)
    assert briefs and not re.search(r"16\.2|18\.5", written) and "conflict" in written.lower()
    found = people["cy"].get("/search/", params={"q": f"maximum operating pressure {asset}", "asset_id": asset}).json()
    assert "LIMIT-" not in json.dumps(found)
    answer = people["cy"].post("/search/synthesize", json={"query": f"What is the maximum operating pressure of {asset}?", "asset_id": asset}).json()
    assert answer.get("refused") or "conflict" in json.dumps(answer).lower(), answer


# --- 12: who may do what -----------------------------------------------------------------------------------


def test_each_login_sees_and_changes_only_what_its_role_allows(people):
    asset, (old, _), conflict = disagreement(people)
    moc = f"/governance/moc/{moc_of(conflict)[0]['moc_id']}"
    for who in ("compliance", "field_worker", "demo"):
        assert people[who].post(f"{moc}/approve", json={}).status_code in (403, 404), who
        assert people[who].post(f"{moc}/reject", json={"reason": "no"}).status_code in (403, 404), who
        assert people[who].post(f"/governance/conflicts/{conflict['conflict_id']}/resolve", json={"resolution": "x"}).status_code in (400, 403, 404), who
    assert people["compliance"].get(f"/governance/conflicts/{conflict['conflict_id']}").status_code == 200
    # A field worker of another plant.
    email, password = f"far-{uuid.uuid4().hex[:6]}@kairos.local", f"Copy-{uuid.uuid4().hex[:12]}-1A"
    db.auth.create_user(email, password, {"role": "field_worker", "site_id": "SITE_OTHER", "name": "far"})
    far = _sign_in(email, password)
    assert far.get(f"/assets/{asset}").status_code == 404 and far.get(f"/assets/{asset}/knowledge").status_code == 404
    assert httpx.get(f"{BASE_URL}/assets/{asset}").status_code == 401
    assert moc_of(conflict)[0]["status"] == "draft" and len(in_force(asset)) == 2


# --- what the attacks of 31 December 2026 got through ------------------------------------------------


@pytest.fixture(scope="session")
def far(people):
    """An engineer and a reliability engineer of another plant, and that plant's equipment."""
    site, there = f"SITE_{uuid.uuid4().hex[:6].upper()}", {}
    for role in ("engineer", "reliability"):
        email, password = f"far-{role}-{uuid.uuid4().hex[:6]}@kairos.local", f"Copy-{uuid.uuid4().hex[:12]}-1A"
        db.auth.create_user(email, password, {"role": role, "site_id": site, "name": "far"})
        there[role] = _sign_in(email, password)
    return there | {"asset": new_asset(people, "ZZ", site_id=site)}


def test_another_plants_engineer_can_neither_see_nor_decide_a_disagreement(people, far):
    asset, [old, new], conflict = disagreement(people)
    [moc] = moc_of(conflict)
    before = in_force(asset)
    for person in (far["engineer"], far["reliability"]):
        for path in (f"/governance/conflicts/{conflict['conflict_id']}", f"/governance/moc/{moc['moc_id']}", f"/governance/blast-radius/{old}", f"/documents/{old}",
                     f"/documents/{old}/extraction", f"/documents/{old}/old-values", f"/documents/{old}/status"):
            assert person.get(path).status_code == 404, path
        for path, body in ((f"/governance/moc/{moc['moc_id']}/approve", {}), (f"/governance/moc/{moc['moc_id']}/reject", {"reason": "no"}),
                           (f"/governance/conflicts/{conflict['conflict_id']}/resolve", {}), (f"/documents/{old}/supersede", {"new_document_id": new})):
            assert person.post(path, json=body).status_code in (403, 404), path
        for path in ("/governance/conflicts?limit=200", "/governance/moc", "/governance/sla-report", "/governance/quarantine?limit=200&review_status=all", "/documents/?limit=200"):
            answer = person.get(path)
            assert answer.status_code == 200 and asset not in answer.text and old not in answer.text, path
    assert in_force(asset) == before
    assert asset in people["ann"].get(f"/governance/conflicts?asset_id={asset}").text and asset in people["ann"].get("/governance/moc").text


def test_nobody_files_a_document_on_another_plants_equipment(people, far):
    sent = people["ann"].post("/documents/ingest", files={"file": ("p.txt", f"Limits of {far['asset']}: maximum operating pressure 77 bar".encode(), "text/plain")},
                              data={"document_type": "procedure", "authority_level": "4", "source_system": "proof", "asset_id": far["asset"]})
    assert sent.status_code == 422 and "Unknown asset_id" in sent.text


def test_replacing_a_paper_settles_a_limit_only_with_a_second_person(people):
    asset, [old, new], conflict = disagreement(people)  # ann's 18.5 bar, ben's 16.2 bar
    for person, gone, instead in (("ann", new, old), ("ben", old, new)):
        asked = people[person].post(f"/documents/{gone}/supersede", json={"new_document_id": instead})
        assert asked.status_code == 202, asked.text
        assert people[person].post(f"/governance/moc/{asked.json()['moc_id']}/approve", json={}).status_code == 403
        if person == "ben":  # asks to drop ann's paper, and ann may not refuse that for her own value
            assert people["ann"].post(f"/governance/moc/{asked.json()['moc_id']}/reject", json={"reason": "keep mine"}).status_code == 403
    assert len(in_force(asset)) == 2
    # Somebody else asks: ben still cannot approve his own paper, and cy can.
    path = f"/documents/{old}/supersede"
    moc = people["dee"].post(path, json={"new_document_id": new}).json()["moc_id"]
    assert people["ben"].post(f"/governance/moc/{moc}/approve", json={}).status_code == 403
    assert people["cy"].post(f"/governance/moc/{moc}/approve", json={}).status_code == 200
    assert people["dee"].post(path, json={"new_document_id": new}).json()["status"] == "superseded"
    assert [v for _, v, _ in in_force(asset)] == ["16.2 bar"]
    # The question that was left over must not take the value away that was approved.
    [left] = moc_of(conflict)
    assert people["cy"].post(f"/governance/moc/{left['moc_id']}/reject", json={"reason": "old"}).status_code == 200
    assert people["cy"].post(f"/governance/conflicts/{conflict['conflict_id']}/resolve", json={}).status_code == 200
    assert [v for _, v, _ in in_force(asset)] == ["16.2 bar"]


def test_a_paper_that_repeats_the_limit_replaces_the_old_one_at_once(people):
    asset = new_asset(people)
    old, same, other = set_limit(people, asset, "ann", "18.5 bar", "2024-01-01"), set_limit(people, asset, "ann", "18.5 bar", "2025-01-01"), set_limit(people, new_asset(people), "ben", "9 bar", "2025-01-01")
    assert people["ann"].post(f"/documents/{old}/supersede", json={"new_document_id": same}).json()["status"] == "superseded"
    assert people["ann"].post(f"/documents/{same}/supersede", json={"new_document_id": other}).status_code == 202  # nothing would be left
    assert [v for _, v, _ in in_force(asset)] == ["18.5 bar"]


def test_text_that_cannot_be_stored_is_refused_before_a_decision_takes_effect(people):
    asset, _, conflict = disagreement(people)
    [moc] = moc_of(conflict)
    bad, as_json = '{"note": "a\\u0000b", "reason": "a\\u0000b"}', {"Content-Type": "application/json"}
    for path in (f"/governance/moc/{moc['moc_id']}/approve", f"/governance/moc/{moc['moc_id']}/reject", f"/governance/conflicts/{conflict['conflict_id']}/resolve"):
        assert people["cy"].post(path, content=bad, headers=as_json).status_code == 422
    assert people["cy"].post(f"/governance/moc/{moc['moc_id']}/approve", json={"note": "x" * 5000}).status_code == 422
    for path in ("/governance/conflicts?asset_id=a%00b", "/governance/moc/a%00b", "/documents/a%00b", "/documents/a%00b/old-values", "/governance/blast-radius/a%00b", "/assets/a%00b"):
        assert people["cy"].get(path).status_code == 422, path
    assert people["cy"].get("/governance/conflicts?offset=99999999999999999999").status_code == 422
    assert len(in_force(asset)) == 2 and moc_of(conflict)[0]["status"] == "draft" and filed(asset)[0]["status"] == "pending_moc"


def test_the_signs_tolerances_and_exceptions_of_a_printed_limit_are_not_lost(people):
    asset, other = new_asset(people), new_asset(people)
    document = upload(people["ann"], asset, "", "2025-06-01", text=(
        "Data of {asset}. Copy {copy}\n\nThe set pressure of the relief valve on {asset} is 16.2 ± 0.5 bar.\n\nThe tested strength is 1.62 x 10³ kPa.\n\n"
        "The slop tank must not get hotter than 60 °C.\n\nNormal notes follow.\nNothing here.\nNothing here.\n\n"
        "The suction pressure of {asset} must stay > 2 bar and its discharge pressure < 9 bar.\n"))
    stored = {v for _, v, _ in in_force(asset)}
    assert not stored & {"0.5 bar", "103 kPa", "3 kPa", "60 °C"} and in_force(other) == []
    facts = graph_call(lambda g: g.limits_in_force(asset))
    assert not [f for f in facts if f["value"] == "2 bar" and f["relationship_type"].startswith("MAX")]
    assert people["ann"].get(f"/documents/{document}/extraction").json()["limits_unread"] is True


def test_a_changed_permit_gets_its_own_brief_and_the_same_one_twice_does_not(people):
    one, two = new_asset(people), new_asset(people)
    now = datetime.now(UTC).isoformat()
    first = {"event_id": str(uuid.uuid4()), "source_system": "proof", "site_id": SITE, "occurred_at": now, "received_at": now, "ptw_id": f"PTW-{uuid.uuid4().hex[:8].upper()}",
             "work_area": "Area 3", "asset_ids": [one], "ptw_type": "isolation", "issuing_engineer_id": people["ann"].user_id}

    def send(**more):
        answer = people["ann"].post("/events/ptw", json=first | {"event_id": str(uuid.uuid4())} | more)
        assert answer.status_code < 300, answer.text
        return answer.json()["status"]

    assert send() != "deduplicated" and send(work_area=" area  3 ") == "deduplicated"
    assert send(asset_ids=[one, two], ptw_type="hot_work") != "deduplicated"
    until = time.time() + 90
    while time.time() < until and len(briefs := db.table("briefs").select("brief_id").eq("ptw_id", first["ptw_id"]).execute().data) < 2:
        time.sleep(2)
    assert len(briefs) == 2
    assert send() != "deduplicated"  # changed back: the newest brief has to be about what is allowed now


@pytest.mark.parametrize("again", range(6))
def test_two_papers_replaced_at_the_same_moment_leave_the_limit_in_force(people, again):
    asset = new_asset(people)
    one, two = set_limit(people, asset, "ann", "18.5 bar", "2024-01-01"), set_limit(people, asset, "ben", "18.5 bar", "2025-01-01")
    other = set_limit(people, new_asset(people), "ben", "9 bar", "2025-01-01")
    swaps = [(one, two), (two, one)] if again % 2 else [(one, other), (two, other)]
    together(*(lambda o=old, n=new: people["ben"].post(f"/documents/{o}/supersede", json={"new_document_id": n}) for old, new in swaps))
    assert "18.5 bar" in [v for _, v, _ in in_force(asset)]


def test_an_approval_given_before_the_limits_changed_is_spent(people):
    asset, (old, new), conflict = disagreement(people)

    def ask(who):
        return people[who].post(f"/documents/{old}/supersede", json={"new_document_id": new}).json()

    first = ask("dee")
    assert people["cy"].post(f"/governance/moc/{first['moc_id']}/approve", json={}).status_code == 200
    assert people["cy"].post(f"/governance/moc/{moc_of(conflict)[0]['moc_id']}/reject", json={"reason": "wrong"}).status_code == 200
    second = ask("ben")
    assert second["status"] == "pending_moc_approval" and second["moc_id"] != first["moc_id"]
    assert "18.5 bar" in [v for _, v, _ in in_force(asset)]


def test_reporting_a_brief_takes_no_limit_out_of_force(people, far):
    asset = new_asset(people)
    paper = set_limit(people, asset, "ann", "18.5 bar", "2024-01-01")
    brief = permit(people, [asset])
    context = {"kind": "brief_recheck", "brief_id": brief["brief_id"], "headline": "x", "asset_ids": [asset], "sources": [{"document_id": paper, "title": paper}],
               "reports": [{"by": "somebody", "note": None, "at": "2026-01-01"}]}
    item = str(uuid.uuid4())
    db.table("quarantine_items").insert({"item_id": item, "asset_id": asset, "content": "x", "input_type": "field_observation", "submitted_by": "somebody", "session_context": context}).execute()
    settled = people["admin"].post(f"/governance/quarantine/{item}/settle-recheck", json={"wrong_document_ids": [paper]})
    assert settled.status_code == 200 and settled.json()["limits_kept"] == 1
    assert [v for _, v, _ in in_force(asset)] == ["18.5 bar"]


def test_another_plant_sees_no_interview_programme_and_corrects_no_document(people, far):
    asset = new_asset(people)
    paper = set_limit(people, asset, "ann", "18.5 bar", "2024-01-01")
    made = people["ann"].post("/elicitation/offboarding", json={
        "personnel_id": f"T-{uuid.uuid4().hex[:6]}", "personnel_email": "t@kairos.local", "retirement_date": "2030-01-01"})
    assert made.status_code == 201, made.text
    programme = made.json()["session_id"]
    assert programme in people["ann"].get("/elicitation/offboarding").text
    assert programme not in far["engineer"].get("/elicitation/offboarding").text
    assert far["engineer"].get(f"/elicitation/offboarding/{programme}").status_code == 404
    assert far["engineer"].get(f"/annotations/?document_id={paper}").status_code == 404


def test_a_file_of_figures_does_not_stop_the_other_requests(people):
    asset, [_, new], _ = disagreement(people)
    document = upload(people["ann"], asset, "", "2025-06-01", text="{asset} figures {copy}\n" + " 100" * 4000)
    start = time.time()
    assert people["ann"].get(f"/documents/{document}/old-values").status_code == 200
    assert time.time() - start < 5


def test_the_facts_page_opens_after_a_reviewer_refused_a_stored_limit(people):
    """The mark's date came back as the database's own type, and the page answered 500 from then on."""
    asset, _, conflict = disagreement(people)
    [moc] = moc_of(conflict)
    assert people["cy"].post(f"/governance/moc/{moc['moc_id']}/reject", json={"reason": "wrong"}).status_code == 200
    assert people["cy"].post(f"/governance/conflicts/{conflict['conflict_id']}/resolve", json={}).status_code == 200
    for path in (f"/assets/{asset}", f"/assets/{asset}/knowledge", f"/assets/{asset}/graph", f"/governance/conflicts/{conflict['conflict_id']}"):
        assert people["ann"].get(path).status_code in (200, 404), path
    assert people["ann"].get(f"/assets/{asset}/knowledge").status_code == 200


def test_the_parts_of_a_drawing_are_not_shown_to_another_plant(people, far):
    asset, n = new_asset(people, "VS"), random.randint(20000, 80000)
    paper = drawing(people, asset, topology(asset, n), leave=("V0", "V1", "V2", "V3", "B1", "B2", "E1"))
    parts = db.table("quarantine_items").select("item_id").eq("session_context->>source_document_id", paper).like("content", "PID element*").execute().data
    assert parts
    assert [p for p in parts if p["item_id"] in people["ann"].get("/governance/quarantine?limit=200&review_status=all").text]
    assert far["reliability"].post(f"/governance/quarantine/{parts[0]['item_id']}/dispute", json={"notes": "x"}).status_code == 404
    seen = far["engineer"].get("/governance/quarantine?limit=200&review_status=all").text
    assert not [p for p in parts if p["item_id"] in seen]


def test_a_value_is_not_approved_while_its_paper_is_being_replaced(people):
    """The approval saw the new value, the paper was replaced milliseconds later, and the only limit left was closed."""
    elsewhere = set_limit(people, new_asset(people), "ann", "3 bar", "2025-01-01")
    for wait in range(6, 18, 2):
        asset, (_, new), conflict = disagreement(people)
        ask = {"new_document_id": elsewhere}
        swap = people["dee"].post(f"/documents/{new}/supersede", json=ask).json()["moc_id"]
        assert people["cy"].post(f"/governance/moc/{swap}/approve", json={}).status_code == 200

        def replace(new=new, wait=wait):
            time.sleep(wait / 1000)
            return people["ann"].post(f"/documents/{new}/supersede", json=ask)

        together(lambda moc=moc_of(conflict)[0]["moc_id"]: people["dee"].post(f"/governance/moc/{moc}/approve", json={}), replace)
        assert in_force(asset), f"no limit left, {wait} ms apart"


def test_a_confirmed_drawing_is_replaced_only_with_a_second_person(people):
    asset = new_asset(people, "VS")
    paper, other = drawing(people, asset, topology(asset, random.randint(10000, 99999))), set_limit(people, new_asset(people), "ben", "9 bar", "2025-01-01")

    def ask():
        return people["ben"].post(f"/documents/{paper}/supersede", json={"new_document_id": other}).json()

    asked = ask()
    assert asked["status"] == "pending_moc_approval"
    assert people["ben"].post(f"/governance/moc/{asked['moc_id']}/approve", json={}).status_code == 403
    assert people["cy"].post(f"/governance/moc/{asked['moc_id']}/approve", json={}).status_code == 200
    assert ask()["status"] == "superseded"


def test_the_first_brief_of_a_changed_permit_can_no_longer_be_signed_or_reported_from_afar(people, far):
    one, two, number = new_asset(people, "VS"), new_asset(people, "VS"), f"PTW-{uuid.uuid4().hex[:8].upper()}"

    def send(assets):
        now = datetime.now(UTC).isoformat()
        answer = people["ann"].post("/events/ptw", json={
            "event_id": str(uuid.uuid4()), "source_system": "proof", "site_id": SITE, "occurred_at": now, "ptw_id": number, "ptw_type": "isolation",
            "work_area": "Line 3", "asset_ids": assets, "issuing_engineer_id": people["ann"].user_id})
        return answer.json()["brief_id"]

    first, second = send([one]), send([one, two])
    assert people["ann"].post(f"/briefs/{first}/ack", json={}).status_code == 409
    assert people["ann"].get(f"/briefs/{first}").json()["replaced_by"] == second
    assert people["ann"].post(f"/briefs/{second}/ack", json={}).status_code == 200
    assert people["admin"].post(f"/briefs/{second}/countersign").status_code == 200
    assert far["engineer"].post(f"/briefs/{second}/feedback", json={"rating": "incorrect"}).status_code == 404


# --- found by the fourth attack ----------------------------------------------------------------------------


def test_a_middle_value_stays_when_one_of_its_neighbours_is_accepted(people):
    """16.25 bar rounds to 16.2 and to 16.3: accepting either closed all three."""
    asset = new_asset(people)
    for who, value, day in (("ann", "16.2 bar", "2024-01-01"), ("ben", "16.3 bar", "2025-01-01"), ("cy", "16.25 bar", "2025-06-01")):
        set_limit(people, asset, who, value, day)
    [conflict] = filed(asset)
    assert people["dee"].post(f"/governance/moc/{moc_of(conflict)[0]['moc_id']}/approve", json={}).status_code == 200
    assert sorted(v for _, v, _ in in_force(asset)) == ["16.25 bar", "16.3 bar"]


def test_rejecting_every_part_of_a_drawing_does_not_free_it_for_one_person(people):
    asset = new_asset(people, "VS")
    paper, other = drawing(people, asset, topology(asset, random.randint(10000, 99999))), set_limit(people, new_asset(people), "ben", "9 bar", "2025-01-01")
    parts = [{"element_id": e, "decision": "rejected"} for e in ("E1", "V0", "V1", "V2", "V3", "B1", "B2")]
    assert people["ben"].post(f"/documents/{paper}/topology/verify", json={"decisions": parts}).status_code == 200
    assert people["ben"].post(f"/documents/{paper}/supersede", json={"new_document_id": other}).json()["status"] == "pending_moc_approval"


def test_an_approval_to_replace_a_drawing_is_spent_once_more_of_it_is_confirmed(people):
    asset, rest = new_asset(people, "VS"), ("V0", "V1", "V2", "V3", "B1", "B2")
    paper, other = drawing(people, asset, topology(asset, random.randint(10000, 99999)), leave=rest), set_limit(people, new_asset(people), "ben", "9 bar", "2025-01-01")

    def ask():
        return people["ben"].post(f"/documents/{paper}/supersede", json={"new_document_id": other}).json()

    assert people["cy"].post(f"/governance/moc/{(first := ask())['moc_id']}/approve", json={}).status_code == 200
    parts = [{"element_id": e, "decision": "confirmed"} for e in rest]
    assert people["dee"].post(f"/documents/{paper}/topology/verify", json={"decisions": parts}).status_code == 200
    again = ask()
    assert again["status"] == "pending_moc_approval" and again["moc_id"] != first["moc_id"]


def test_a_flag_on_the_second_vessel_holds_the_permit_until_it_is_settled(people):
    one, two = new_asset(people, "VS"), new_asset(people, "VS")
    brief = permit(people, [one, two])["brief_id"]
    flag = people["ann"].post("/events/deviation-flag", json={"asset_id": two, "description": "the bypass is not on the drawing"}).json()
    assert people["ann"].post(f"/briefs/{brief}/ack", json={}).status_code == 409
    later = permit(people, [one, two])  # written while the flag is open
    assert later["delivery_frozen"]
    assert people["ben"].post(f"/events/deviation-flag/{flag['item_id']}/resolve", json={"resolution": "disputed"}).status_code == 200
    assert [people["ann"].post(f"/briefs/{b}/ack", json={}).status_code for b in (brief, later["brief_id"])] == [200, 200]


def test_a_flag_on_a_valve_that_isolates_the_permit_holds_it(people):
    asset, n = new_asset(people, "VS"), random.randint(20000, 80000)
    valve = new_asset(people, "XV", equipment_class="VALVE")
    parts = topology(asset, n)
    parts["isolation_valves"][0]["tag"] = valve
    parts["isolation_boundaries"][0]["primary_isolations"] = [valve]
    drawing(people, asset, parts)
    brief = permit(people, [asset])["brief_id"]
    people["ann"].post("/events/deviation-flag", json={"asset_id": valve, "description": "this valve is blinded"})
    assert people["ann"].post(f"/briefs/{brief}/ack", json={}).status_code == 409


def test_a_paper_filed_by_an_administrator_belongs_to_the_plant_of_its_equipment(people, far):
    asset = new_asset(people)
    paper = upload(people["admin"], asset, "10 bar", "2025-01-01")
    assert far["engineer"].get(f"/documents/{paper}").status_code == 404 and people["ann"].get(f"/documents/{paper}").status_code == 200
    assert far["engineer"].post(f"/documents/{paper}/supersede", json={"new_document_id": set_limit(people, far["asset"], "ann", "9 bar", "2025-01-01")}).status_code == 404


def test_a_work_order_number_used_at_another_plant_changes_nothing_here(people, far):
    asset, number, now = new_asset(people), f"WO-{uuid.uuid4().hex[:8]}", datetime.now(UTC).isoformat()
    there = db.table("assets").select("site_id").eq("asset_id", far["asset"]).execute().data[0]["site_id"]
    for client, site, about in ((far["engineer"], there, far["asset"]), (people["ann"], SITE, asset)):
        sent = client.post("/events/work-order", json={"event_id": str(uuid.uuid4()), "source_system": "proof", "site_id": site, "occurred_at": now,
                                                       "work_order_id": number, "asset_id": about, "failure_code": "LEAK", "work_type": "corrective", "description": "leak"})
        assert sent.status_code == 202, sent.text
    assert people["ann"].get(f"/elicitation/{number}/voice").json()["asset_id"] == asset


def test_a_change_of_a_limit_and_a_table_with_its_unit_in_the_heading_are_not_stored_as_sure(people):
    asset = new_asset(people)
    upload(people["ann"], asset, "", "2025-01-01", text="Procedure for {asset}\n\nThe maximum operating pressure of {asset} is reduced by 2 bar until further notice.\nCopy {copy}\n")
    assert in_force(asset) == []
    table = upload(people["ann"], asset, "", "2025-01-01", text="# Data of {asset}\n\n| Tag | Maximum operating pressure (bar) |\n|---|---|\n| {asset} | 16.2 |\n\nCopy {copy}\n")
    assert in_force(asset) == [] and people["ann"].get(f"/documents/{table}/extraction").json()["limits_unread"]


# --- found by the fifth attack -----------------------------------------------------------------------------


def test_a_permit_is_not_sent_to_another_plants_site_address(people, far):
    there = db.table("assets").select("site_id").eq("asset_id", far["asset"]).execute().data[0]["site_id"]
    sent = people["ann"].post("/events/ptw", json={
        "event_id": str(uuid.uuid4()), "source_system": "proof", "site_id": SITE, "occurred_at": datetime.now(UTC).isoformat(), "ptw_id": f"PTW-{uuid.uuid4().hex[:8].upper()}",
        "work_area": "Line 3", "asset_ids": [new_asset(people)], "ptw_type": "isolation", "issuing_engineer_id": f"site-{there}"})
    assert sent.status_code == 422, sent.text


def test_a_flag_on_any_valve_of_the_drawing_holds_the_permit_also_past_the_twelfth(people):
    asset, n, last = new_asset(people, "VS"), random.randint(20000, 80000), new_asset(people, "XV", equipment_class="VALVE")
    parts = {"equipment_nodes": [{"id": "E1", "tag": asset, "type": "vessel"}],
             "isolation_valves": [{"id": f"V{i}", "tag": f"XV-{n + i}" if i < 14 else last, "type": "gate_valve", "normally_open": True} for i in range(15)]}
    drawing(people, asset, parts)
    brief = permit(people, [asset])["brief_id"]
    assert people["ann"].post("/events/deviation-flag", json={"asset_id": last, "description": "not there"}).json()["briefs_frozen"] >= 1
    assert people["ann"].post(f"/briefs/{brief}/ack", json={}).status_code == 409


def test_a_permit_is_never_both_signed_and_held(people):
    """Ten times: the second signature and a flag at the same moment."""
    for _ in range(10):
        asset = new_asset(people, "VS")
        brief = permit(people, [asset])["brief_id"]
        assert people["ann"].post(f"/briefs/{brief}/ack", json={}).status_code == 200
        together(lambda: people["admin"].post(f"/briefs/{brief}/countersign"), lambda: people["ben"].post("/events/deviation-flag", json={"asset_id": asset, "description": "not there"}))
        [row] = db.table("briefs").select("countersigned_by, delivery_frozen").eq("brief_id", brief).execute().data
        assert bool(row["countersigned_by"]) != row["delivery_frozen"], row


def test_another_plants_paper_is_no_evidence_here_and_a_shared_one_is_not_replaced_by_one_plant(people, far):
    asset, theirs = new_asset(people), set_limit(people, far["asset"], "ann", "9 bar", "2025-01-01")
    there = db.table("assets").select("site_id").eq("asset_id", far["asset"]).execute().data[0]["site_id"]
    db.table("documents").update({"document_type": "inspection_report", "access_tags": {"site_id": there}}).eq("document_id", theirs).execute()
    seen = people["ann"].post("/events/inspection-complete", json={
        "event_id": str(uuid.uuid4()), "source_system": "proof", "site_id": SITE, "occurred_at": datetime.now(UTC).isoformat(), "asset_id": asset, "document_id": theirs,
        "inspection_type": "statutory", "result": "pass", "inspector_id": "x", "findings": ""})
    assert seen.status_code == 404, seen.text
    shared, mine = set_limit(people, asset, "ann", "9 bar", "2025-01-01"), set_limit(people, asset, "ben", "9 bar", "2025-02-01")

    async def about_theirs_too(graph):
        await graph.record_limit(asset_id=far["asset"], parameter="MAX_FLOW", value="7 m3/h", quote="q", valid_from=datetime.now(UTC), authority_level=4, document_id=shared, confidence=0.8, restated=True)
    graph_call(about_theirs_too)
    assert people["ben"].post(f"/documents/{shared}/supersede", json={"new_document_id": mine}).status_code == 403


def test_a_reason_cannot_break_the_audit_log_and_nobody_confirms_the_limit_of_their_own_paper(people):
    asset = new_asset(people)
    own = set_limit(people, new_asset(people), "ann", "9 bar", "2025-01-01")
    me = people["admin"].get("/auth/me").json()["user_id"]
    db.table("documents").update({"ingested_by": me}).eq("document_id", own).execute()
    [item] = db.table("quarantine_items").insert({"asset_id": asset, "content": "Limit to check: x", "input_type": "field_observation", "submitted_by": "extraction_pipeline", "session_context": {
        "document_id": own, "limit": {"parameter": "MAX_OPERATING_PRESSURE", "value": "250 bar", "quote": "q", "restated": False}}}).execute().data
    refused = people["admin"].post(f"/governance/quarantine/{item['item_id']}/promote", json={"authority_level": 4, "relationship_type": "MAX_OPERATING_PRESSURE"})
    assert refused.status_code == 403, refused.text
    deep = '{"reason": ' + "[" * 300 + "]" * 300 + "}"
    for body in (deep, json.dumps({"reason": "x" * 5000})):
        assert people["admin"].post(f"/governance/quarantine/{item['item_id']}/dispute", content=body, headers={"Content-Type": "application/json"}).status_code == 422
    assert in_force(asset) == []


# --- found by the sixth attack -----------------------------------------------------------------------------


def test_a_flag_holds_the_permit_however_the_drawing_prints_the_valve_and_whichever_drawing_shows_it(people):
    asset, spaced, second = new_asset(people, "VS"), new_asset(people, "XV", equipment_class="VALVE"), new_asset(people, "XV", equipment_class="VALVE")
    vessel = {"equipment_nodes": [{"id": "E1", "tag": asset, "type": "vessel"}]}
    drawing(people, asset, vessel | {"isolation_valves": [{"id": "V1", "tag": spaced.replace("-", " "), "type": "gate_valve", "normally_open": True}],
                                     "isolation_boundaries": [{"id": "B1", "boundary_id": "ISO-1", "description": f"Isolates {asset}", "primary_isolations": [spaced.replace("-", " ")]}]})
    drawing(people, asset, vessel | {"isolation_valves": [{"id": "V1", "tag": second, "type": "gate_valve", "normally_open": True}]})
    brief = permit(people, [asset])["brief_id"]
    for tag in (spaced, second):
        raised = people["ann"].post("/events/deviation-flag", json={"asset_id": tag, "description": "not there"}).json()
        assert raised["briefs_frozen"] == 1, tag
        assert people["ann"].post(f"/briefs/{brief}/ack", json={}).status_code == 409
        assert people["ben"].post(f"/events/deviation-flag/{raised['item_id']}/resolve", json={"resolution": "disputed"}).status_code == 200
    assert people["ann"].post(f"/briefs/{brief}/ack", json={}).status_code == 200


@pytest.mark.parametrize("printed, name", [("{0}—{1}", "pid.png"), ("{0} - {1}", "pid.png"), ("{0}_{1}", "pid.png"), ("12-{0}-{1}", "pid.png"), ("{0}-{1}", "TEST_SEPARATOR_PID.png")])
def test_a_flag_holds_the_permit_whatever_joins_the_tag_and_whatever_the_file_is_called(people, printed, name):
    asset, tag = new_asset(people, "VS"), new_asset(people, "XV", equipment_class="VALVE")
    paper = drawing(people, asset, {"equipment_nodes": [{"id": "E1", "tag": asset, "type": "vessel"}],
                                    "isolation_valves": [{"id": "V1", "tag": printed.format(*tag.split("-")), "type": "gate_valve", "normally_open": True}]})
    db.table("documents").update({"file_name": name}).eq("document_id", paper).execute()
    brief = permit(people, [asset])["brief_id"]
    assert people["ann"].post("/events/deviation-flag", json={"asset_id": tag, "description": "not there"}).json()["briefs_frozen"] == 1
    assert people["ann"].post(f"/briefs/{brief}/ack", json={}).status_code == 409


def test_nobody_makes_an_authority_of_what_their_own_paper_says(people):
    asset = new_asset(people)
    paper = upload(people["ben"], asset, "9 bar", "2025-01-01", level=5)
    [item] = db.table("quarantine_items").insert({"asset_id": asset, "content": "Mentions the equipment", "input_type": "field_observation", "submitted_by": "extraction_pipeline",
                                                  "session_context": {"document_id": paper}}).execute().data
    how = {"authority_level": 1, "relationship_type": "DOCUMENTED_BY"}
    assert people["ben"].post(f"/governance/quarantine/{item['item_id']}/promote", json=how).status_code == 403


def test_a_flag_whose_sending_stopped_halfway_still_stops_the_signature(people):
    asset = new_asset(people, "VS")
    brief = permit(people, [asset])["brief_id"]
    [flag] = db.table("quarantine_items").insert({"asset_id": asset, "content": "not there", "input_type": "deviation_flag", "submitted_by": "someone", "session_context": {}}).execute().data
    assert people["ann"].post(f"/briefs/{brief}/ack", json={}).status_code == 409
    db.table("quarantine_items").update({"review_status": "disputed"}).eq("item_id", flag["item_id"]).execute()
    assert people["ann"].post(f"/briefs/{brief}/ack", json={}).status_code == 200


def test_nobody_confirms_their_own_report_as_an_authority(people):
    asset, me = new_asset(people), people["admin"].get("/auth/me").json()["user_id"]
    [item] = db.table("quarantine_items").insert({"asset_id": asset, "content": "All found in order", "input_type": "field_observation", "submitted_by": me, "session_context": {}}).execute().data
    def promote(**how):
        return people["admin"].post(f"/governance/quarantine/{item['item_id']}/promote", json={"authority_level": 5, "relationship_type": "DOCUMENTED_BY"} | how).status_code
    assert promote(authority_level=1) == 403 and promote(document_type="inspection_report") == 403 and promote() == 200


def test_a_paper_whose_limit_waits_at_another_plant_is_not_replaced_from_here(people, far):
    asset = new_asset(people)
    shared, mine = set_limit(people, asset, "ann", "9 bar", "2025-01-01"), set_limit(people, asset, "ben", "9 bar", "2025-02-01")
    db.table("quarantine_items").insert({"asset_id": far["asset"], "content": "Limit to check: x", "input_type": "field_observation", "submitted_by": "extraction_pipeline", "session_context": {
        "document_id": shared, "limit": {"parameter": "MAX_FLOW", "value": "7 m3/h", "quote": "q", "restated": False}}}).execute()
    assert people["ben"].post(f"/documents/{shared}/supersede", json={"new_document_id": mine}).status_code == 403


def test_what_a_drawing_shows_is_never_left_out_of_the_permit(people):
    """A shutdown valve read as equipment, a bleed on a spare valve, and one in the name of a boundary went unsaid."""
    asset = new_asset(people, "VS")
    own, spare = new_asset(people, "XV", equipment_class="VALVE"), new_asset(people, "XV", equipment_class="VALVE")
    drawing(people, asset, {
        "equipment_nodes": [{"id": "E1", "tag": asset, "type": "vessel"}, {"id": "E2", "tag": "SV-31", "type": "shutdown_valve"}, {"id": "E3", "tag": "FO-7", "type": "orifice_plate"}],
        "isolation_valves": [{"id": "V1", "tag": own, "type": "gate_valve", "normally_open": True, "size": "6 inch"}, {"id": "V2", "tag": spare, "type": "gate_valve", "normally_open": True, "bleed_valve": "VV-32"}],
        "instrumentation_loops": [{"id": "L1", "loop_id": "FIC-3047", "instruments": ["FT-3047", "FV-3047"]}],
        "isolation_boundaries": [{"id": "B1", "boundary_id": "ISO-1", "name": f"Suction of {asset}, bleed VV-33", "description": f"Isolates {asset}", "primary_isolations": [own]}]})
    brief = permit(people, [asset])
    warned = " ".join(brief["warnings"])
    assert all(tag in warned for tag in ("SV-31", "VV-32", "VV-33")) and not any(tag in warned for tag in ("FO-7", "FV-3047", "6 inch"))
    assert all(said in brief["body"] for said in ("FO-7 (orifice plate)", "FV-3047", "size: 6 inch"))


def test_what_any_part_of_a_drawing_says_reaches_the_permit(people):
    """A vessel, a loop, a spare valve and a note each kept a bleed or a blind to themselves."""
    asset, own = new_asset(people, "VS"), new_asset(people, "XV", equipment_class="VALVE")
    drawing(people, asset, {
        "equipment_nodes": [{"id": "E1", "tag": asset, "type": "vessel", "service": "flash drum, bleed VV-41", "design_pressure": "16.23 bar"}, {"id": "E2", "tag": "P-9", "type": "pump", "suction_valve": "HV-42"}],
        "isolation_valves": [{"id": "V1", "tag": own, "type": "gate_valve", "normally_open": True}, {"id": "V2", "tag": "XV-9", "type": "gate_valve", "service": f"{asset} drain, bleed VV-43"}],
        "instrumentation_loops": [{"id": "L1", "loop_id": "FIC-1", "instruments": ["FT-1"], "bypass_valve": "HV-44"}],
        "isolation_boundaries": [{"id": "B1", "boundary_id": "ISO-1", "description": f"Isolates {asset}", "primary_isolations": [own], "notes": "No entry before the spade is in", "blind_at": asset},
                                 {"id": "B2", "boundary_id": "ISO-2", "description": "Discharge side", "primary_isolations": [{"tag": own, "bleed": "VV-45"}], "requires_double_block_bleed": True}]})
    brief = permit(people, [asset])
    warned = " ".join(brief["warnings"])
    for said in ("VV-41", "HV-42", "HV-44", "VV-45", "No entry before the spade is in", "blind at", "requires double block bleed"):
        assert said in warned, f"{said} is silent"
    assert "VV-43" in brief["body"] and "16.23" not in warned + brief["body"]


def test_a_pair_of_valves_is_no_range(people):
    asset, far_apart = new_asset(people, "VS"), new_asset(people, "XV", equipment_class="VALVE")
    n = int(far_apart.split("-")[1])
    drawing(people, asset, {"equipment_nodes": [{"id": "E1", "tag": asset, "type": "vessel"}], "isolation_valves": [{"id": "V1", "tag": f"XV-{n - 3}", "type": "gate_valve", "normally_open": True}],
                            "isolation_boundaries": [{"id": "B1", "boundary_id": "ISO-1", "description": f"Isolates {asset}", "primary_isolations": f"XV-{n - 3} and XV-{n + 3}"}]})
    permit(people, [asset])
    assert people["ann"].post("/events/deviation-flag", json={"asset_id": far_apart, "description": "not there"}).json()["briefs_frozen"] == 0


@pytest.mark.parametrize("equipment, valve", [("{0}-{1}/{2}", "{0}-{1}"), ("81-{0}-{2}", "{0}-{1}"), ("{0}-{2}", "{0}s {3} and {1}"), ("{0}-{2}", "{0} No. {1}"), ("{0}-{2}", "{0}-{3} up to {1}"), ("{0}-{2}", "{0}-0{1}"), ("{0}-{2}", "{0}-{3};{1}")])
def test_the_drawing_and_the_valve_are_found_however_they_are_listed(people, equipment, valve):
    """The permit for the second of two pumps printed as a pair did not find its drawing, and could be signed with a flag open."""
    asset, tag = new_asset(people, "VS"), new_asset(people, "XV", equipment_class="VALVE")
    n, v = int(asset.split("-")[1]), int(tag.split("-")[1])
    drawing(people, asset, {"equipment_nodes": [{"id": "E1", "tag": equipment.format("VS", n - 1, n), "type": "vessel"}],
                            "isolation_valves": [{"id": "V1", "tag": valve.format("XV", v, None, v - 2), "type": "gate_valve", "normally_open": True}]})
    brief = permit(people, [asset])["brief_id"]
    assert people["ann"].post("/events/deviation-flag", json={"asset_id": tag, "description": "not there"}).json()["briefs_frozen"] >= 1
    assert people["ann"].post(f"/briefs/{brief}/ack", json={}).status_code == 409


@pytest.mark.parametrize("equipment, valve", [("{0}-{2}", "{0}-{1} (A/B)"), ("{0}-{2}", "{0}-{3}/{1} A/B"), ("{0}-{2}", "{0}-{1}A TO {0}-{1}D"), ("{0}-{2}", "{0}S {3} & {1}")])
def test_a_label_nobody_can_take_apart_still_holds_the_permit(people, equipment, valve):
    """Four ordinary prints gave a plain no, and the permit was signed with the valve's flag open."""
    asset = new_asset(people, "VS")
    v, n = random.randint(200000, 900000), int(asset.split("-")[1])
    tag = f"XV-{v}{'' if 'S ' in valve else 'B'}"
    made = people["admin"].post("/assets/", json={"asset_id": tag, "tag_number": tag, "name": tag, "equipment_class": "VALVE", "criticality": "critical", "site_id": SITE, "facility_id": "RPC", "eam_source": "proof", "confirmed_by_user_id": "x"})
    assert made.status_code == 201, made.text
    drawing(people, asset, {"equipment_nodes": [{"id": "E1", "tag": equipment.format("VS", None, n), "type": "vessel"}],
                            "isolation_valves": [{"id": "V1", "tag": valve.format("XV", v, None, v - 2), "type": "gate_valve", "normally_open": True}]})
    brief = permit(people, [asset])["brief_id"]
    assert people["ann"].post("/events/deviation-flag", json={"asset_id": tag, "description": "not there"}).json()["briefs_frozen"] >= 1
    assert people["ann"].post(f"/briefs/{brief}/ack", json={}).status_code == 409


def test_another_machines_valve_is_never_listed_as_its_own(people):
    """A drawing of K-101 and K-102, printed "K-101/2", gave its valves to the permit for K-2. Its own zero kept K-001 from its points."""
    letters = "".join(random.choice("BCDFGHJKLMNP") for _ in range(4))
    def named(tag):
        made = people["admin"].post("/assets/", json={"asset_id": tag, "tag_number": tag, "name": tag, "equipment_class": "VESSEL", "criticality": "critical", "site_id": SITE, "facility_id": "RPC", "eam_source": "proof", "confirmed_by_user_id": "x"})
        assert made.status_code == 201, made.text
        return tag
    two, zero = named(f"{letters}-2"), named(f"{letters}-001")
    drawing(people, two, {"equipment_nodes": [{"id": "E1", "tag": f"{letters}-101/2", "type": "vessel"}], "isolation_valves": [{"id": "V1", "tag": "XV-77101", "type": "gate_valve", "normally_open": True}]})
    brief = permit(people, [two])
    assert "XV-77101" not in brief["body"] and f"which may be {two}" in " ".join(brief["warnings"]) and "not verified" not in " ".join(brief["warnings"])
    drawing(people, zero, {"equipment_nodes": [{"id": "E1", "tag": zero, "type": "vessel"}], "isolation_valves": [{"id": "V1", "tag": "XV-77001", "type": "gate_valve", "normally_open": True}]})
    assert "XV-77001, gate valve, normally open" in permit(people, [zero])["body"]


def test_a_row_of_dots_on_a_drawing_stops_nobody(people):
    """Each dot made the next permit 1.6 times slower, for every plant."""
    asset = new_asset(people, "VS")
    drawing(people, asset, {"equipment_nodes": [{"id": "E1", "tag": f"VS-1 {'.' * 400} FEED 1", "type": "vessel"}], "isolation_valves": []})
    began = time.time()
    permit(people, [asset])
    assert time.time() - began < 5


def test_a_handover_counts_the_conflicts_of_its_own_plant(people, far):
    """Another plant's engineer was sent the names of this plant's equipment and what its documents disagree about."""
    import asyncio

    from api.config import get_settings
    from api.services import brief_engine
    asset, there = new_asset(people), db.table("assets").select("site_id").eq("asset_id", far["asset"]).execute().data[0]["site_id"]
    for one in (asset, far["asset"]):
        db.table("knowledge_conflicts").insert({"asset_id": one, "parameter": "MAX_FLOW", "track": "engineering", "severity": "high", "status": "open", "source_a": {"value": "1"}, "source_b": {"value": "2"}}).execute()
    engine = object.__new__(brief_engine.BriefEngine)
    engine.db, engine.settings = db, get_settings()
    theirs, ours = ({c["asset_id"] for c in asyncio.run(engine._get_open_conflicts(None, plant_site=site))} for site in (there, SITE))
    assert far["asset"] in theirs and asset not in theirs and asset in ours and far["asset"] not in ours


def test_a_tag_out_lists_the_points_of_the_verified_drawing(people):
    from workers.brief_assembly import assemble_brief
    asset, n = new_asset(people, "VS"), random.randint(20000, 80000)
    drawing(people, asset, topology(asset, n))
    event = {"event_id": str(uuid.uuid4()), "source_system": "proof", "site_id": SITE, "occurred_at": datetime.now(UTC).isoformat(), "asset_id": asset, "tag_out_reason": "seal"}
    sent = people["ann"].post("/events/tag-out", json=event)
    assert sent.status_code == 202, sent.text
    assemble_brief.delay("equipment_tag_out", event | {"event_type": "equipment_tag_out"})
    until = time.time() + 60
    while not (briefs := db.table("briefs").select("body, headline, sources").eq("asset_id", asset).execute().data) and time.time() < until:
        time.sleep(1)
    assert briefs and f"XV-{n}, gate valve, normally open" in briefs[0]["body"] and "downstream" not in briefs[0]["headline"] and f"pid_{asset}.png" in json.dumps(briefs[0]["sources"])


def test_two_plants_with_the_same_tag_are_never_mixed_up(people):
    """A tag belonged to whichever plant registered it first: a permit of the other one was filed on that pump."""
    tag, theirs, ours = f"P-{random.randint(100000, 999999)}", f"T-{uuid.uuid4().hex[:8].upper()}", f"O-{uuid.uuid4().hex[:8].upper()}"
    for ident, site in ((theirs, "SITE_TWIN"), (ours, SITE)):
        made = people["admin"].post("/assets/", json={
            "asset_id": ident, "tag_number": tag, "name": ident, "equipment_class": "PUMP", "criticality": "critical", "site_id": site,
            "facility_id": "RPC", "eam_source": "proof", "confirmed_by_user_id": "proof"})
        assert made.status_code == 201, made.text
    assert people["ann"].get(f"/assets/{tag}").json()["asset_id"] == ours and theirs not in people["ann"].get(f"/assets/{theirs}").text.replace(f"'{theirs}'", "")
    drawing(people, ours, {"equipment_nodes": [{"id": "E1", "tag": tag, "type": "pump"}], "isolation_valves": [{"id": "V1", "tag": "XV-1", "type": "gate_valve", "normally_open": True}]})
    for who in ("ann", "admin"):  # the plant's own engineer, and a login that sees every plant
        brief = permit(people, [tag], who)
        row = db.table("briefs").select("asset_id").eq("brief_id", brief["brief_id"]).execute().data[0]
        assert row["asset_id"] == ours and "XV-1" in brief["body"] and theirs not in str(brief)
    assert people["ann"].post("/events/deviation-flag", json={"asset_id": tag, "description": "not there"}).json()["briefs_frozen"] >= 1
