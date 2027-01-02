"""What each brief tells the person who gets it, one test for each promise the landing page makes about briefs.

Service-free: fakes only. No stack, no secrets, no network.
"""

import copy
import json
import re
from datetime import UTC, datetime, timedelta

import pytest

from api.models.event import AlarmEvent, PTWEvent, ShiftHandoverEvent, WorkOrderEvent
from api.routers.events import _count_recurrences
from api.services import brief_engine as be
from api.services.brief_facts import alarm_repeats, at, failed_inspections, jobs, point_tags, similar_permits
from api.services.tags import named_on
from api.utils.failure_families import failure_family
from tests.fakes import Tables

NOW = "2026-07-20T08:00:00+00:00"
KINDS = {"wo": "work_order_created", "insp": "inspection_complete", "ptw": "ptw_generated", "alarm": "alarm_acknowledged"}


def event(kind, date, asset, site="SITE_001", **payload):
    return {"event_id": f"{kind}-{asset}-{date}-{json.dumps(payload, sort_keys=True)}", "event_type": KINDS[kind], "site_id": site, "asset_id": asset,
            "occurred_at": f"{date}T06:00:00+00:00", "payload": payload}


def order(date, asset, number, code="SEAL-FAIL", site="SITE_001", **more):
    return event("wo", date, asset, site, work_order_id=number, failure_code=code, description=f"{code} seen", **more)


EVENTS = [
    order("2025-02-01", "P-101", "WO-1"),
    order("2025-02-03", "P-101", "WO-1", close_notes="Replaced the seal with the old variant."),
    order("2026-05-01", "P-101", "WO-2", "LEAK-MECH", close_notes="Seal face cracked."),
    order("2026-06-01", "P-101", "WO-3", "MOTOR-FAIL"),
    order("2026-04-01", "P-102", "WO-4", close_notes="Dry start."),
    order("2026-04-02", "P-201", "WO-5", site="SITE_002", close_notes="Named a person."),
    order("2026-04-03", "DEMO-P-1", "WO-6", site="SITE_DEMO"),
    order("2026-03-01", "XV-203", "WO-7", "STICTION", close_notes="Greased the stem."),
    event("insp", "2025-05-10", "XV-203", inspection_type="valve", result="passed"),
    event("insp", "2026-01-10", "XV-204", inspection_type="valve", result="failed"),
    event("ptw", "2026-06-10", "V-247", ptw_id="PTW-7", ptw_type="isolation", work_area="Line 3", asset_ids=["V-247", "XV-203"]),
    order("2026-06-12", "XV-203", "WO-8", "STICTION"),
    event("ptw", "2026-06-11", "V-900", ptw_id="PTW-8", ptw_type="hot_work", work_area="Tank farm", asset_ids=["V-900"]),
    event("alarm", "2026-07-01", "P-101", alarm_id="A-1", alarm_tag="P-101-PAH"),
    event("alarm", "2026-07-01", "P-101", alarm_id="A-1", alarm_tag="P-101-PAH"),
    event("alarm", "2026-07-02", "P-101", alarm_id="A-2", alarm_tag="P-101-TAH"),
]
TOPOLOGY = {
    "isolation_valves": [
        {"id": "V1", "tag": "XV-203", "type": "gate_valve", "normally_open": True, "service": "pump suction"},
        {"id": "V2", "tag": "XV-204", "type": "bleed_valve", "normally_open": False},
        {"id": "V3", "tag": "XV-999", "type": "gate_valve", "normally_open": True},
    ],
    "isolation_boundaries": [
        {"id": "B1", "boundary_id": "ISO-1", "description": "Isolates V-247", "primary_isolations": ["XV-203", "XV-204"], "requires_double_block_bleed": True},
        {"id": "B2", "boundary_id": "ISO-2", "description": "Isolates T-1", "primary_isolations": ["XV-999"]},
    ],
}


def note(item, asset, said, **more):
    return {"item_id": item, "asset_id": asset, "content": said, "input_type": "field_observation", "submitted_by": "u-9",
            "submitted_at": "2026-07-01T00:00:00+00:00", "review_status": "pending", "session_context": {}} | more


def world(**changes):
    sites = {"P-101": "SITE_001", "P-102": "SITE_001", "P-201": "SITE_002", "DEMO-P-1": "SITE_DEMO"}
    tables = {
        "assets": [{"asset_id": a, "site_id": s, "equipment_class": "pump"} for a, s in sites.items()]
        + [{"asset_id": a, "site_id": "SITE_001", "equipment_class": "valve"} for a in ("V-247", "XV-203", "XV-204", "XV-999")],
        "asset_alias_map": [],
        "documents": [{"document_id": "D-PID", "file_name": "pid.pdf", "document_type": "pid_drawing", "status": "active", "access_tags": {}, "authority_level": 2}],
        "operational_events": copy.deepcopy(EVENTS),
        "knowledge_conflicts": [{"conflict_id": f"c-{a}", "asset_id": a, "parameter": "max_operating_pressure", "status": "open"} for a in ("P-101", "XV-204")],
        "moc_items": [{"moc_id": "MOC-12", "asset_id": "P-101", "description": "Lower the seal flush pressure", "status": "pending_approval"}],
        "quarantine_items": [
            note("n-1", "P-101", "Unusual vibration before the last failure."),
            note("n-2", "XV-204", "The bleed does not seat fully.", input_type="deviation_flag"),
            note("n-3", "P-101", "PID element: X", submitted_by="extraction_pipeline", input_type="deviation_flag"),
            note("n-4", "P-201", "Noise at the other plant."),
            {"item_id": "m", "content": "PID_TOPOLOGY_MANIFEST:D-PID", "session_context": {"topology": TOPOLOGY}},
        ],
    }
    return Tables(**(tables | changes))


class Graph:
    """The graph as the engine reads it: verified elements, found by the tags printed on the drawing."""

    verified = ("V1", "V2", "V3", "B1", "B2")

    async def get_asset_knowledge_at(self, _asset):
        return []

    async def drawings_showing(self, _labels):
        return [{"document_id": "D-PID"}]

    async def get_verified_topology_for_asset(self, asset, aliases=(), documents=()):
        elements = [(e, group) for group, found in TOPOLOGY.items() for e in found if e["id"] in self.verified]
        return [{"document_id": "D-PID", "element_id": f"D-PID:{e['id']}", "label": e.get("tag") or e.get("boundary_id"), "element_type": group,
                 "verification_status": "verified"} for e, group in elements] if {asset, *aliases} & {"V-247", "T-1", "T-2"} else []


@pytest.fixture
def engine(monkeypatch):
    built = object.__new__(be.BriefEngine)
    built.graph, built.db = Graph(), world()

    async def none(*_a, **_k):
        return []

    for lookup in ("_vector_search", "_es_procedures", "_ptw_regulatory_requirements", "_get_asset_compliance_obligations", "_get_correlated_events"):
        monkeypatch.setattr(built, lookup, none)
    return built


def permit(**more):
    return PTWEvent(**({"source_system": "PTW", "site_id": "SITE_001", "ptw_id": "PTW-9", "work_area": "Line 3", "asset_ids": ["V-247", "XV-203"],
                        "ptw_type": "isolation", "issuing_engineer_id": "u-1", "occurred_at": NOW} | more))


def work_order(**more):
    return WorkOrderEvent(**({"source_system": "SAP", "site_id": "SITE_001", "work_order_id": "WO-9", "asset_id": "P-101", "failure_code": "SEAL-FAIL",
                              "description": "Seal leaking", "assigned_technician_id": "u-1", "occurred_at": NOW} | more))


def alarm(**more):
    return AlarmEvent(**({"source_system": "DCS", "site_id": "SITE_001", "alarm_id": "A-9", "asset_id": "P-101", "alarm_tag": "P-101-PAH",
                          "alarm_description": "High discharge pressure", "severity": "critical", "acknowledged_by": "Arvind", "occurred_at": NOW} | more))


async def every_brief(engine):
    """One brief of each kind about P-101 (the permit's equipment includes it), by the kind that starts it."""
    base = {"event_id": "e", "asset_id": "P-101", "site_id": "SITE_001", "occurred_at": NOW}
    return {
        "work order": await engine.assemble_work_order_brief(work_order()),
        "permit": await engine.assemble_ptw_brief(permit(asset_ids=["P-101"])),
        "handover": await engine.assemble_shift_handover_brief(ShiftHandoverEvent(
            source_system="DCS", site_id="SITE_001", outgoing_shift_lead_id="a", incoming_shift_lead_id="b", handover_time=NOW)),
        "alarm": await engine.assemble_alarm_brief(alarm().model_dump(mode="json")),
        "tag-out": await engine.assemble_tag_out_brief(base | {"tag_out_reason": "seal"}),
        "inspection": await engine.assemble_inspection_brief(base | {"inspection_type": "visual", "result": "failed"}),
        "repeat failure": await engine.assemble_recurring_failure_brief(base | {"failure_code": "SEAL-FAIL", "work_order_id": "WO-9"}),
    }


# --- "a work order, permit, handover, alarm, tag-out, inspection or repeat failure" ---------------


async def test_every_kind_carries_the_history_the_open_conflicts_and_the_unreviewed_notes(engine):
    briefs = await every_brief(engine)
    for kind, brief in briefs.items():
        assert "MOTOR-FAIL" in brief.body, f"{kind}: history"
        assert "onflict" in brief.body and any("max operating pressure on P-101" in w for w in brief.warnings), f"{kind}: conflicts"
        assert "Unusual vibration" in brief.body and "n-1" in brief.quarantine_flags, f"{kind}: notes"
        assert "n-3" not in brief.quarantine_flags, kind  # the page counts these, and the text does not quote it
        assert not any("Could not check" in w for w in brief.warnings), f"{kind}: {brief.warnings}"
        assert "PID element" not in brief.body  # the pipeline's own queue rows are not what anybody saw


async def test_a_part_that_could_not_be_read_is_said_and_never_worded_as_none(engine, monkeypatch):
    async def down(*_a, **_k):
        raise ConnectionError("database")

    for lookup in ("_events_of", "_site_events", "_asset_pid_topology", "_get_site_notes"):
        monkeypatch.setattr(engine, lookup, down)
    for kind, brief in (await every_brief(engine)).items():
        assert "Could not check" in brief.warnings[0], kind
        assert "none on record" not in brief.body and "no earlier work order" not in brief.body and "gives them" not in brief.body, kind


async def test_a_failed_look_up_never_makes_a_first_occurrence(engine, monkeypatch):
    async def down(*_a, **_k):
        raise ConnectionError("database")

    engine.db.tables["knowledge_conflicts"], engine.db.tables["quarantine_items"] = [], []
    monkeypatch.setattr(engine, "_events_of", down)
    assert (await engine.assemble_work_order_brief(work_order())).headline == "P-101: work order WO-9, records not fully checked"


def test_the_worker_writes_every_kind():
    import inspect

    from workers import brief_assembly

    source = inspect.getsource(brief_assembly._assemble)
    for kind in ("work_order_created", "ptw_generated", "shift_handover", "alarm_acknowledged", "equipment_tag_out", "inspection_complete", "recurring_failure_detected"):
        assert f'"{kind}"' in source, kind


# --- the permit ----------------------------------------------------------------------------------


async def test_a_permit_lists_its_isolation_points_as_the_verified_drawing_gives_them(engine):
    brief = await engine.assemble_ptw_brief(permit())
    assert "• XV-203, gate valve, normally open, pump suction\n" in brief.body and "• XV-204, bleed valve, normally closed\n" in brief.body
    assert "“Isolates T-1”, with XV-999" in brief.body and "• XV-999, gate valve, normally open, on pid.pdf" in brief.body.split("What else was read")[1]
    assert "double block and bleed" in brief.body
    assert brief.action_items[0] == "Verify the isolation at XV-203, gate valve, normally open, pump suction"
    assert "XV-204 is an isolation point on the verified drawing and is not on this permit" in brief.warnings
    assert [(s.title, s.authority_level) for s in brief.sources] == [("pid.pdf", 2)]
    assert brief.priority == "critical" and brief.requires_countersignature


async def test_the_devices_the_drawing_adds_are_checked_too(engine):
    """XV-204 is not on the permit, and it is the one with the failed inspection and the field note."""
    brief = await engine.assemble_ptw_brief(permit())
    assert "• XV-204: last inspected 10 Jan 2026, valve inspection failed" in brief.body
    assert "• XV-203: last inspected 10 May 2025, valve inspection passed. 2 work orders, the last STICTION on 12 Jun 2026" in brief.body
    assert "XV-204 failed its last inspection, on 10 Jan 2026" in brief.warnings
    assert "does not seat fully" in brief.body and "n-2" in brief.quarantine_flags


async def test_a_permit_shows_earlier_permits_like_it_and_what_followed(engine):
    body = (await engine.assemble_ptw_brief(permit())).body
    assert "• PTW-7, isolation work, 10 Jun 2026: V-247, XV-203. In the 14 days after: STICTION on XV-203, 12 Jun 2026." in body
    assert "PTW-8" not in body  # other equipment, other work


async def test_nothing_unverified_is_ever_an_isolation_point(engine):
    engine.graph.verified = ()
    brief = await engine.assemble_ptw_brief(permit())
    assert "no drawing verified by an engineer gives them" in brief.body and "XV-204" not in brief.body
    assert brief.action_items[0].startswith("Take the isolation points from the drawing by hand")


async def test_a_boundary_whose_valve_is_not_verified_says_so(engine):
    engine.graph.verified = ("V1", "B1")
    assert "• XV-204, this valve is not verified on its own" in (await engine.assemble_ptw_brief(permit())).body


async def test_without_a_boundary_for_the_equipment_the_valves_are_not_called_its_isolation(engine):
    engine.db.tables["assets"].append({"asset_id": "T-2", "site_id": "SITE_001", "equipment_class": "tank"})
    brief = await engine.assemble_ptw_brief(permit(asset_ids=["T-2"]))
    assert "Isolation valves on the verified drawing, 3:" in brief.body and "Check by hand which of them isolate it" in brief.body
    assert not any("is not on this permit" in w for w in brief.warnings) and brief.action_items[0].startswith("Take the isolation points")


async def test_a_drawing_that_prints_the_plants_own_tags_is_matched_through_the_register(engine):
    engine.db = world(asset_alias_map=[{"alias": a.removeprefix("DEMO-"), "canonical_asset_id": a, "confirmed": True} for a in ("DEMO-V-247", "DEMO-XV-203")])
    engine.db.tables["assets"] += [{"asset_id": a, "site_id": "SITE_DEMO", "equipment_class": "valve"} for a in ("DEMO-V-247", "DEMO-XV-203")]
    engine.db.tables["documents"][0]["access_tags"] = {"site_id": "SITE_DEMO"}
    brief = await engine.assemble_ptw_brief(permit(site_id="SITE_DEMO", asset_ids=["DEMO-V-247", "DEMO-XV-203"]))
    # XV-203 is on the permit under its registered name. XV-204 is a real plant's valve here, so its record stays out.
    assert [w for w in brief.warnings if "not on this permit" in w] == ["XV-204 is an isolation point on the verified drawing and is not on this permit"]
    assert "last inspected 10 Jan 2026" not in brief.body and "does not seat" not in brief.body


def test_earlier_permits_put_the_same_equipment_first_and_never_a_later_one():
    rows = [event("ptw", d, "X", ptw_id=n, ptw_type=t, work_area=area, asset_ids=a) for d, n, t, area, a in (
        ("2026-01-01", "same-kit", "hot_work", "Other", ["V-1"]), ("2026-03-01", "same-job", "hot-work", "line 3", ["V-9"]),
        ("2026-09-01", "later", "hot_work", "Line 3", ["V-1"]), ("2026-04-01", "mine", "hot_work", "Line 3", ["V-1"]))]
    found = similar_permits(rows, ptw_id="mine", asset_ids=["V-1"], work_area="Line 3", ptw_type="hot_work", before=datetime(2026, 7, 1, tzinfo=UTC))
    assert [r["payload"]["ptw_id"] for r in found] == ["same-kit", "same-job"]


# --- the work order ------------------------------------------------------------------------------


async def test_a_work_order_brief_tells_the_failure_history(engine):
    brief = await engine.assemble_work_order_brief(work_order())
    assert "Failure history, 3 earlier work orders:" in brief.body  # WO-1 was reported twice
    assert "2 failures of the same kind as SEAL-FAIL, the last on 1 May 2026." in brief.body
    assert "• 1 Feb 2025, SEAL-FAIL: closed, “Replaced the seal with the old variant.”" in brief.body
    assert "MOTOR-FAIL: MOTOR-FAIL seen. No closing notes on record" in brief.body


async def test_a_work_order_brief_tells_the_same_failure_elsewhere_without_another_sites_words(engine):
    body = (await engine.assemble_work_order_brief(work_order())).body
    assert "The same failure on similar equipment, 2 (showing 1):" in body and "on P-102: closed, “Dry start.”" in body
    assert "1 work order at other sites" in body and "P-201" not in body and "Named a person" not in body
    assert "DEMO-P-1" not in body


async def test_a_work_order_brief_tells_the_changes_waiting_for_approval(engine):
    assert "• MOC-12, pending approval: Lower the seal flush pressure" in (await engine.assemble_work_order_brief(work_order())).body


async def test_a_repeat_leads_the_brief_when_nothing_is_in_dispute(engine):
    engine.db.tables["knowledge_conflicts"], engine.db.tables["quarantine_items"] = [], []
    assert (await engine.assemble_work_order_brief(work_order())).headline == "P-101: 2 earlier failures like SEAL-FAIL, the last on 1 May 2026"


async def test_a_work_order_with_no_failure_code_claims_no_match(engine):
    body = (await engine.assemble_work_order_brief(work_order(failure_code="UNKNOWN"))).body
    assert "same kind" not in body and "similar equipment" not in body and "Failure history, 3" in body


def test_one_number_used_by_two_assets_is_two_work_orders():
    assert len(jobs([order("2026-01-01", "P-1", "WO-1"), order("2026-01-02", "P-2", "WO-1")])) == 2


# --- the alarm -----------------------------------------------------------------------------------


async def test_an_alarm_brief_says_how_often_it_came_and_what_is_unfinished(engine):
    brief = await engine.assemble_alarm_brief(alarm().model_dump(mode="json"))
    assert brief.headline == "P-101: High discharge pressure, 2 times in 90 days"  # A-1 was sent by two systems
    assert brief.trigger_event_type == "alarm_acknowledged" and brief.recipient_user_id == "site-SITE_001"
    assert brief.action_items[0] == "Check 1 work order on this equipment without closing notes"


@pytest.mark.parametrize("severity, priority", [("critical", "high"), ("HIGH", "high"), ("medium", "normal"), ("low", "low"), ("Critical ", "high"), ("emergency", "high")])
async def test_no_alarm_can_skip_the_six_an_hour(engine, severity, priority):
    assert (await engine.assemble_alarm_brief(alarm(severity=severity).model_dump(mode="json"))).priority == priority


# --- what the red team found ---------------------------------------------------------------------


def drawings(engine, on, verified=None, **drawn):
    """Put these drawings, {document: topology}, in the engine's world. `on` are the assets they show."""
    class Drawn(Graph):
        async def drawings_showing(self, _labels):
            return [{"document_id": d} for d in drawn]

        async def get_verified_topology_for_asset(self, asset, aliases=(), documents=()):
            return [{"document_id": d, "element_id": f"{d}:{e['id']}", "label": e.get("tag") or e.get("boundary_id"), "element_type": group,
                     "verification_status": "verified"}
                    for d, topology in drawn.items() for group, found in topology.items() for e in found
                    if {asset, *aliases} & on and (verified is None or e["id"] in verified)]

    engine.graph, tables = Drawn(), engine.db.tables
    tables["quarantine_items"] = [r for r in tables["quarantine_items"] if r["item_id"] != "m"] + [
        {"item_id": f"m{d}", "content": f"PID_TOPOLOGY_MANIFEST:{d}", "session_context": {"topology": t}} for d, t in drawn.items()]
    tables["documents"] = [{"document_id": d, "file_name": d, "document_type": "pid_drawing", "status": "active", "access_tags": {}, "authority_level": 2} for d in drawn]


def valve(tag, is_open=True):
    return {"id": tag, "tag": tag, "type": "gate_valve", "normally_open": is_open}


def boundary(ident, what, points):
    return {"id": ident, "boundary_id": f"ISO-{ident}", "description": what, "primary_isolations": points}


async def test_equipment_that_no_boundary_covers_is_named_and_stays_a_job_by_hand(engine):
    """One covered pump made the permit read as complete for the vessel beside it."""
    drawings(engine, {"V-247"}, D={"isolation_valves": [valve("XV-203")], "isolation_boundaries": [boundary("B1", "Isolates V-247", ["XV-203"])]})
    brief = await engine.assemble_ptw_brief(permit(asset_ids=["V-247", "T-2"]))
    assert "No verified boundary names T-2" in brief.body
    assert any(a.startswith("Take the isolation points of T-2 from the drawing by hand") for a in brief.action_items)


async def test_a_boundary_that_only_uses_the_valve_is_not_its_own(engine):
    drawings(engine, {"XV-203"}, D={"isolation_valves": [valve("XV-203")], "isolation_boundaries": [boundary("B1", "Isolates T-1", ["XV-203"])]})
    assert "No verified boundary names this equipment" in (await engine.assemble_ptw_brief(permit(asset_ids=["XV-203"]))).body


async def test_a_second_boundary_nobody_verified_is_a_warning(engine):
    drawings(engine, {"V-247"}, verified={"XV-203", "XV-204", "B1"}, D={
        "isolation_valves": [valve("XV-203"), valve("XV-204")],
        "isolation_boundaries": [boundary("B1", "Suction of V-247", ["XV-203"]), boundary("B2", "Discharge of V-247", ["XV-204"])]})
    brief = await engine.assemble_ptw_brief(permit(asset_ids=["V-247"]))
    assert any("ISO-B2" in w and "not verified" in w for w in brief.warnings)


async def test_two_drawings_that_disagree_about_a_valve_are_not_merged(engine):
    drawings(engine, {"V-247"}, D1={"isolation_valves": [valve("XV-203")], "isolation_boundaries": [boundary("B1", "Isolates V-247", ["XV-203"])]},
             D2={"isolation_valves": [valve("XV-203", False)], "isolation_boundaries": []})
    brief = await engine.assemble_ptw_brief(permit(asset_ids=["V-247"]))
    assert "XV-203, gate valve, normally open" in brief.body
    assert "XV-203 is normally open on D1 and normally closed on D2. Check which is right" in brief.warnings


async def test_a_long_boundary_is_never_cut(engine):
    tags = [f"XV-{n}" for n in range(500, 516)]
    drawings(engine, {"V-247"}, D={"isolation_valves": [valve(t) for t in tags], "isolation_boundaries": [boundary("B1", "Isolates V-247", tags)]})
    brief = await engine.assemble_ptw_brief(permit(asset_ids=["V-247"]))
    assert all(f"\u2022 {t}, gate valve" in brief.body for t in tags)
    assert f"Not in the equipment register, so their history is not known: {', '.join(tags)}" in brief.body


@pytest.mark.parametrize("points", ["XV-203, XV-204", [{"tag": "XV-203"}, {"tag": "XV-204"}], ["XV-203/XV-204"], ["XV-203", "xv-204", "XV-204"]])
async def test_points_given_as_text_or_as_objects_are_all_listed(engine, points):
    drawings(engine, {"V-247"}, D={"isolation_valves": [valve("XV-203"), valve("XV-204")], "isolation_boundaries": [boundary("B1", "Isolates V-247", points)]})
    body = (await engine.assemble_ptw_brief(permit(asset_ids=["V-247"]))).body
    assert "\u2022 XV-203, gate valve" in body and "\u2022 XV-204, gate valve" in body


async def test_a_point_is_the_valve_of_this_site(engine):
    """The other plant has a valve that is literally called XV-204, and it passed its inspection."""
    engine.db = world(asset_alias_map=[{"alias": "XV-204", "canonical_asset_id": "S1-XV-204", "confirmed": True}], operational_events=[
        event("insp", "2026-07-10", "XV-204", "SITE_002", inspection_type="valve", result="passed"),
        event("insp", "2026-07-11", "S1-XV-204", inspection_type="valve", result="failed")])
    for a in engine.db.tables["assets"]:
        a["site_id"] = "SITE_002" if a["asset_id"] == "XV-204" else a["site_id"]
    engine.db.tables["assets"].append({"asset_id": "S1-XV-204", "site_id": "SITE_001", "equipment_class": "valve"})
    warnings = (await engine.assemble_ptw_brief(permit(asset_ids=["V-247"]))).warnings
    assert "S1-XV-204 failed its last inspection, on 11 Jul 2026" in warnings


async def test_equipment_without_a_class_is_not_checked_which_is_not_none(engine):
    engine.db.tables["assets"][0]["equipment_class"] = None
    brief = await engine.assemble_work_order_brief(work_order())
    assert "similar failures" in brief.warnings[0] and "none on record in the last 3 years" not in brief.body


def test_an_alarm_number_that_comes_back_another_day_is_another_alarm():
    rows = [event("alarm", f"2026-07-{d:02}", "P-101", alarm_id="P-101-PAH", alarm_tag="P-101-PAH") for d in (1, 2, 3)]
    found = alarm_repeats(rows, alarm_id="P-101-PAH", tag="P-101-PAH", before=datetime(2026, 7, 20, tzinfo=UTC))
    assert len(found) == 3


def test_a_work_order_opened_again_is_not_closed():
    [job] = jobs([order("2026-05-01", "P-1", "WO-1", close_notes="Fixed."), order("2026-06-01", "P-1", "WO-1")])
    assert job.closed is None and job.notes == "Fixed."


def test_an_event_time_without_an_offset_is_read_as_utc():
    assert at({"occurred_at": "2026-05-01T06:00:00"}) == datetime(2026, 5, 1, 6, tzinfo=UTC)


@pytest.mark.parametrize("points", [None, [], 5, [{"valve": "XV-204"}], ["XV-204", {"name": "XV-9"}]])
async def test_a_verified_boundary_that_cannot_be_read_is_said(engine, points):
    drawings(engine, {"V-247"}, D={"isolation_valves": [valve("XV-203"), valve("XV-204")], "isolation_boundaries": [
        boundary("B1", "Suction of V-247", ["XV-203"]), boundary("B2", "Discharge of V-247", points)]})
    warnings = (await engine.assemble_ptw_brief(permit(asset_ids=["V-247"]))).warnings
    assert any("Not every isolation point of ISO-B2" in w for w in warnings)


async def test_every_permit_asks_for_a_look_at_the_drawing_itself(engine):
    """"Isolates V-247 from T-1" names both. No reading of such words proves that a list is complete."""
    drawings(engine, {"T-1"}, D={"isolation_valves": [valve("XV-203")], "isolation_boundaries": [boundary("B1", "Isolates V-247 from T-1", ["XV-203"])]})
    assert "Check on the drawing that no isolation point of T-1 is missing here" in (await engine.assemble_ptw_brief(permit(asset_ids=["T-1"]))).action_items


@pytest.mark.parametrize(("said", "points", "whole"), [
    ("XV-203/XV-204", ["XV-203", "XV-204"], True), ("HV11, HV12", ["HV11", "HV12"], True), ("XV-203 (and XV-204)", ["XV-203 (and XV-204)", "XV-203", "XV-204"], False),
    ({"tag": "XV-203", "bleed": "XV-204"}, ["XV-203", "XV-204"], False), ({"tag": "XV-203", "XV-204": "bleed"}, ["XV-203", "XV-204"], False),
    ({"tag": "XV-203", "bleed": "HV-9"}, ["XV-203"], False), ({"tag": "XV-203", "id": "TOPO-V-1", "service": "to P-101"}, ["XV-203"], True), ({"tag": "XV-203", "bleed": "VV 9"}, ["XV-203"], False), ({"tag": "XV-203", "service": "with bleed VV-31"}, ["XV-203"], False), ({"tag": "XV-203", "id": "VV-31"}, ["XV-203"], False), ("XV-203 (bypass HV-9)", ["XV-203 (bypass HV-9)", "XV-203"], False),
    ("XV-203/204", ["XV-203/204", "XV-203"], False), ("XV-203 to XV-204", ["XV-203 to XV-204", "XV-203", "XV-204"], False),
    ("XV-203, suction blind", ["XV-203, suction blind", "XV-203"], False), ("XV-203 N/C", ["XV-203 N/C", "XV-203"], False),
    ("XV-203-B", ["XV-203-B"], True), ({"tag": "XV-203"}, ["XV-203"], True), (["xv-203", "XV-203"], ["xv-203"], True), (None, [], False), ([], [], False),
])
def test_what_is_not_plainly_a_tag_is_kept_word_for_word(said, points, whole):
    assert point_tags(said, {"XV-203", "XV-204"}) == (points, whole)


async def test_odd_values_in_a_drawings_record_do_not_stop_the_brief(engine):
    drawings(engine, {"V-247"}, D={"isolation_valves": [{**valve("XV-203"), "service": 3, "normally_open": []}, {**valve("XV-204"), "normally_open": "false"}],
                                   "isolation_boundaries": [boundary("B1", "Isolates V-247", ["XV-203", "XV-204"]), {**boundary("B2", "", ["XV-9"]), "boundary_id": "ISO-002"}]})
    brief = await engine.assemble_ptw_brief(permit(asset_ids=["V-247"]))
    assert "\u2022 XV-203, gate valve, 3\n" in brief.body and "XV-204, gate valve, normally closed\n" in brief.body
    assert "\u2022 ISO-002 on D, which does not say what it isolates" in brief.body


async def test_a_site_written_another_way_does_not_drop_a_failed_inspection(engine):
    warnings = (await engine.assemble_ptw_brief(permit(site_id="site_001"))).warnings
    assert "XV-204 failed its last inspection, on 10 Jan 2026" in warnings


async def test_a_boundary_on_a_drawing_with_nothing_verified_is_a_warning(engine):
    drawings(engine, {"V-247"}, verified={"XV-203", "B1"},
             D1={"isolation_valves": [valve("XV-203")], "isolation_boundaries": [boundary("B1", "Suction of V-247", ["XV-203"])]},
             D2={"isolation_valves": [], "isolation_boundaries": [{**boundary("B2", "", ["XV-9"]), "boundary_id": "ISO-V-247"}]})
    warnings = (await engine.assemble_ptw_brief(permit(asset_ids=["V-247"]))).warnings
    assert any("D2 has parts that are not verified" in w and "ISO-V-247" in w for w in warnings)


async def test_a_valve_drawn_twice_in_two_positions_has_none(engine):
    drawings(engine, {"V-247"}, D={"isolation_valves": [valve("XV-203"), {**valve("xv-203", False), "id": "V9"}],
                                   "isolation_boundaries": [boundary("B1", "Isolates V-247", ["XV-203"])]})
    brief = await engine.assemble_ptw_brief(permit(asset_ids=["V-247"]))
    assert "\u2022 XV-203, gate valve\n" in brief.body
    assert "XV-203 is drawn twice on D, normally open and normally closed. Check which is right" in brief.warnings


async def test_a_second_urgent_alarm_on_the_same_equipment_is_not_swallowed(engine, monkeypatch):
    engine.db.tables["briefs"] = []

    async def sent(brief, _redis):
        return brief.brief_id

    monkeypatch.setattr(engine, "_publish", sent)
    for number, said, severity in (("1", "High vibration", "high"), ("2", "Fire detected", "high"), ("3", "Fire detected", "high"), ("4", "Fire detected", "critical")):
        brief = await engine.assemble_alarm_brief(alarm(alarm_id=number, alarm_tag=said, alarm_description=said, severity=severity).model_dump(mode="json"))
        for b in engine.db.tables["briefs"]:
            b["created_at"] = datetime.now(UTC).isoformat()
        await engine.deliver(brief, None)
    assert [b["headline"] for b in engine.db.tables["briefs"]] == ["P-101: High vibration", "P-101: Fire detected", "P-101: Fire detected"]


@pytest.mark.parametrize("what", ["Discharge of V247", "Discharge side"])
async def test_a_verified_boundary_that_is_not_matched_is_shown_all_the_same(engine, what):
    drawings(engine, {"V-247"}, D={"isolation_valves": [valve("XV-203"), valve("XV-204")], "isolation_boundaries": [
        boundary("B1", "Suction of V-247", ["XV-203"]), boundary("B2", what, ["XV-204"])]})
    assert f"\u2022 ISO-B2 on D, \u201c{what}\u201d" in (await engine.assemble_ptw_brief(permit(asset_ids=["V-247"]))).body


async def test_a_boundary_of_two_pumps_written_as_one_is_of_both(engine):
    engine.db.tables["assets"].append({"asset_id": "P-9B", "site_id": "SITE_001", "equipment_class": "pump"})
    drawings(engine, {"P-9B"}, D={"isolation_valves": [valve("XV-203"), valve("XV-204")], "isolation_boundaries": [
        boundary("B1", "Suction of P-9B", ["XV-203"]), boundary("B2", "Common discharge of P-9A/B", ["XV-204"])]})
    assert "\u2022 XV-204, gate valve" in (await engine.assemble_ptw_brief(permit(asset_ids=["P-9B"]))).body


async def test_what_is_not_verified_on_a_drawing_is_always_said(engine):
    drawings(engine, {"V-247"}, verified={"XV-203"}, D1={"isolation_valves": [valve("XV-203"), valve("XV-204")], "isolation_boundaries": []},
             D2={"isolation_valves": [valve("XV-205")], "isolation_boundaries": [boundary("B9", "", ["XV-205"])]}, D3={})
    engine.db.tables["quarantine_items"] = [r for r in engine.db.tables["quarantine_items"] if r["item_id"] != "mD3"]
    warnings = (await engine.assemble_ptw_brief(permit(asset_ids=["V-247"]))).warnings
    assert any("D1 has parts that are not verified: XV-204." in w for w in warnings) and any("D2 has parts that are not verified: XV-205, ISO-B9." in w for w in warnings)
    assert "The record of drawing D3 is missing. Check its isolation points by hand" in warnings


async def test_with_nothing_verified_the_permit_still_warns(engine):
    engine.graph.verified = ()
    assert any("pid.pdf has parts that are not verified" in w for w in (await engine.assemble_ptw_brief(permit())).warnings)


@pytest.mark.parametrize(("name", "label", "shown"), [
    ("P-9B", "P-9B", True), ("P-9B", "P-9A/B", True), ("P-9B", "P-9 A / B / C", True), ("P-9B", "P-9A/P-9B", True), ("p-9b", "PUMP P-9B", True),
    ("P-9A", "P-9A/B", True), ("P-9A", "P-9 A/B", True), ("P-9B", "MAIN\nPUMP P-9B\nSPARE", True), ("P-9B", "P-9A & B", True), ("P-9B", "P-9A,B", True),
    ("P-9B", "P-9A/9B", True), ("V-247", "V\u2011247", True), ("V-247", "V 247", True), ("V-247", "FEED V247", True), ("P-9B", "P-9BB", False),
    ("P-9B", "P-9B-2", None), ("P-9B", "P-19B", False), ("P-9B", "XP-9B", False), ("V-247", "V-247-2", None), ("V-247", "V-2471", False),
    ("P-102", "P-101/102", True), ("P-9B", "P-9A and B", True), ("P-9B", "P-9A-B", None), ("P-101", "81-P-101", None), ("P-101", "P-101/102", True),
    ("10-P-5", "10-P-5", True), ("10-P-5", "P-5", None), ("10-P-5", "20-P-5", False), ("XV-5B", "XV-5A+B", True), ("XV-5C", "XV-5A to D", None),
    ("XV-7", "XV-5;7", None), ("XV-7", "XV-5 or 7", True), ("XV-7", "XV-5/-7", True), ("XV-201", "XVs 201 and 205", True), ("XV-205", "XVs 201 and 205", True),
    ("XV-201", "XV No. 201", True), ("XV-201", "XV-0201", None), ("HV-001", "HV-1", True), ("XV-203", "XV-201 to -205", None), ("XV-203", "XV-201 up to XV-205", None),
    ("XV-201B", "XV-201AB", True), ("BV-13", "BV-12|13", None), ("XV-202", "XV-201  /  202", True), ("XV-202", "XV-201/2", None), ("XV-250", "XV-201 - 300#", False),
    ("XV-250", "XV-201 - 300 LB", False), ("XV-900", "XV-201-2024", False), ("XV-32300", "XV-32000-9500", False), ("P-101V", "P-101 V-5", False), ("P-101", "P-101 V-5", True), ("XV-203", "XV-201 and 3 drains", False), ("XV-204", "XV-203-5", None), ("XV-203", "XV-203A", False),
    ("XV-203A", "XV-203", False), ("XV-203", "XV-203A/B", None), ("XV-205", "XV-203 and XV-210", False), ("P-101-1", "P-1011", False), ("P-101-1", "P-101-1", True),
    ("P-101-2", "P-101-1/2", True), ("81TC4293", "81-TC-4293", True), ("FCV-10-203", "FCV-10-203", True), ("TK-5-NORTH", "TK 5 NORTH", True), ("XV-203", "XV-203 (bypass)", True),
    ("XV-203", "XV.203", True), ("XV-203", '12"-XV-203', None), ("XV-6", "XV-5A/B, XV-6", True), ("XV-5B", "XV-5A/B, XV-6", True), ("XV-5B", "XV-5A/B, 6", True),
    ("P-101", "FROM P-101 TO V-5", True), ("P-10", "P-101", False), ("V-1", "V-1A", False), ("V-1", "V-1-1", None), ("XV-203", "HXV-203", False),
    ("XV-203", "XV—203", True), ("XV-5", "QXV-"+"9"*4400+"/2", False), ("XV-5", "XV-"+"9"*4400+"/2", False), ("P-101B", "P-101A/B/C", True), ("HV-31", "HV-31 closed", True),
    ("XV-203", "XV-201, 203 CLOSED", None), ("XV-203", "XV-203 - 600 PSI", True), ("XV-300", "XV-203 - 600 PSI", False),
    # what the reader does not take apart is never a no
    ("XV-201B", "XV-201 (A/B)", None), ("XV-201A", "XV-201/2 A/B", None), ("XV-202B", "XV-201/2 A/B", None), ("XV-201C", "XV-201A TO XV-201D", None), ("XV-201B", "XV-201A (B)", None),
    ("XV-201", "XVS 201 & 203", None), ("FEED PUMP 2", "FEED PUMPS 1 & 2", None), ("P-101B", "P-101 - A/B", None), ("P-101B", "P-101 (A&B)", None), ("P-101B", "P-101 [A/B]", None),
    ("P-101B", "P-101/P-102 A/B", None), ("P-101B", "P-101A(B)", None), ("XV-201B", "XV-201 A B", None), ("XV-203", "XV-200 -> 205", None), ("XV-203", "XV-200 ~ 205", None),
    ("XV-201", "XV-202 (201)", None), ("P-101AB", "P-101A/B", None), ("P-101", "PS 101 & 102", False), ("P-75", "P-101 75 KW", False), ("P-5", "P-101 V-5", False), ("V-2", "V-247-2", False),
    # another machine's drawing is not its own
    ("K-2", "K-101/2", None), ("K-102", "K-101/2", None), ("P-2", "P-201/2/3", None), ("E-12", "E-1011/12", None), ("P-2A", "P-101A/2A", None), ("P-101", "20 P-101", None),
    ("P-101", "20/P-101", None), ("P-101", "UNIT 20 P-101", None), ("20-P-101", "20 P-101", True), ("P-101", "V-5 P-101", True), ("P-102", "P-101 P-102", True),
    ("K-001", "K-001", True), ("10LAC10AP002", "10LAC10AP002", True), ("K-101", "K-101 ........ FEED PUMP 1", True), ("K-205", "K-101 "+"."*5000+" FEED PUMP 1", False), ("K-205", "K-101 "+"\u2026"*2000+" 1", False),
    # A valve printed with its limit switches, a shared number, and a plural with letters are never a no.
    ("XV-202", "XV/ZS-202", None), ("XV-202", "XV/ZSO/ZSC-202", None), ("XV-202", "XV & HV-202", None), ("XV-202", "XV (ZS) 202", None), ("PI-101", "PI/TI-101", None),
    ("PT-101", "PT/TT-101", None), ("SDV-12", "SDV/BDV-12", None), ("XV-12B", "XVS 12A/B", None), ("PSV-101B", "PSVS 101A/B", None), ("XV-204", "XV'S 203 & 204", None),
    # Another unit's tag, a count and a rating are never a yes.
    ("P-101", "U20 P-101", None), ("P-101", "P-101 (UNIT 20)", None), ("P-101", "P-101, UNIT 20", None), ("P-101", "TO P-101 UNIT 20", None), ("P-101", "TRAIN B P-101", None),
    ("P-101", "BOILER 2 P-101", None), ("P-101", "P-101 (LINE 2)", None), ("P-101", "GT-2 P-101", None), ("P-101", "ANLAGE 20 P-101", None), ("P-101", "P-101 STAGE 2", True), ("P-101", "P-101 DN 50", True),
    # Joined by words, signs and brackets nobody listed.
    ("XV-203B", "XVS 203A-C", None), ("XV-203B", "XV-203 (A-C)", None), ("XV-203", "SDVS 201 TO 205", False), ("SDV-203", "SDVS 201 TO 205", None), ("HV-203", "HVS 201-205", None),
    ("XV-203", "XV/ZS-201 TO 205", None), ("HV-203", "HV-201 UND 203", None), ("XV-203", "XV-201 ET 203", None), ("XV-203", "XV-201 THRU 205", None), ("XV-203", "XV NO. 201-205", None),
    ("XV-203", "XV-201 HASTA 205", None), ("XV-203", "XV-201 ÷ 205", None), ("SDV-201", "SDV-201N.C.", None), ("XV-201", "XV-201NC", True), ("12-XV-201", "12/13-XV-201", None),
    ("13-XV-201", "12/13-XV-201", True), ("XV-203", "XV-20(1/3)", None), ("XV-201", "XV-2O1", None), ("XV-203", "XV-2O1 - 2O5", None),
    # A list that is spelled out, and a number that is another tag's or counts something, stay a no.
    ("XV-203", "XV-201, 204 & 205", False), ("XV-203B", "XV-203A/C", False), ("C-101", "FV 101 N/C", False), ("P-203", "XV-203", False), ("XV-300", "XV-201 LINE 300", False), ("XV-203", "XV-201 / HV-203", False),
    ("K-2", "K-1 / 2ND STAGE", None), ("K-2", "K-1 AND 2 SPARES", None), ("K-150", "K-101 / 150 RF", None), ("K-2", "K-1 / K-2", True), ("P-102", "P-101/102 FEED PUMPS", True),
])
def test_what_a_drawings_label_names(name, label, shown):
    """None is "it may": a person looks, and a flag holds. One rule finds the drawings of a machine and the permits of a flag."""
    assert named_on(label, name) is shown


@pytest.mark.parametrize(("result", "warned"), [("Failed ", True), ("rejected", True), ("passed", False), ("conditional", True)])
def test_an_inspection_that_did_not_pass_is_told_whatever_the_word(result, warned):
    assert bool(failed_inspections(["XV-1"], [event("insp", "2026-01-10", "XV-1", result=result)])) is warned


async def test_a_boundary_is_shown_also_when_no_valve_was_read(engine):
    drawings(engine, {"V-247"}, D={"isolation_valves": [], "isolation_boundaries": [boundary("B2", "Discharge of V247", ["XV-204"])]})
    body = (await engine.assemble_ptw_brief(permit(asset_ids=["V-247"]))).body
    assert "no drawing verified by an engineer gives them" in body and "ISO-B2 on D" in body


async def test_a_verified_valve_that_no_boundary_uses_and_an_empty_drawing_are_named(engine):
    drawings(engine, {"V-247"}, D1={"isolation_valves": [valve("XV-203"), valve("XV-210")], "isolation_boundaries": [boundary("B1", "Suction of V-247", ["XV-203"])]}, D2={})
    brief = await engine.assemble_ptw_brief(permit(asset_ids=["V-247"]))
    assert "\u2022 XV-210, gate valve, normally open, on D1, a valve that no verified boundary uses" in brief.body
    assert any(w.startswith("Drawing D2 shows this equipment") for w in brief.warnings)


async def test_a_boundary_that_names_two_machines_says_to_check_which_one_it_isolates(engine):
    """"Isolates P-9B from the outlet of V-247" listed the pump's valves as the vessel's isolation, with no word."""
    engine.db.tables["assets"].append({"asset_id": "P-9B", "site_id": "SITE_001", "equipment_class": "pump"})
    drawings(engine, {"V-247"}, D1={"isolation_valves": [valve("XV-1"), valve("XV-2")], "isolation_boundaries": [
        boundary("A", "Isolates P-9B from the outlet of V-247", ["XV-1", "XV-2"]), boundary("B", "Isolates V-247 with XV-1 closed", ["XV-1"])]})
    brief = await engine.assemble_ptw_brief(permit(asset_ids=["V-247"]))
    named = [w for w in brief.warnings if "also names" in w]
    assert len(named) == 1 and "ISO-A on D1 also names P-9B" in named[0]


async def test_a_drawing_that_names_the_equipment_only_in_a_boundary_counts(engine, monkeypatch):
    asked = []

    async def shown(_labels):
        return []

    async def verified(asset, aliases=(), documents=()):
        asked.extend(documents)
        return [r for r in await found("x", ["x"]) if r["document_id"] in documents]

    drawings(engine, {"x"}, D1={"isolation_valves": [valve("XV-35")], "isolation_boundaries": [boundary("B9", "Nitrogen line into V-247", ["XV-35"])]},
             D2={"isolation_valves": [valve("XV-90")], "isolation_boundaries": [boundary("B1", "Isolates T-1", ["XV-90"])]})
    found = engine.graph.get_verified_topology_for_asset
    monkeypatch.setattr(engine.graph, "drawings_showing", shown)
    monkeypatch.setattr(engine.graph, "get_verified_topology_for_asset", verified)
    brief = await engine.assemble_ptw_brief(permit(asset_ids=["V-247"]))
    assert asked == ["D1"] and "ISO-B9" in brief.body and "XV-35, gate valve" in brief.body and "XV-90" not in brief.body


@pytest.mark.parametrize("more", [{"bleed_vents": ["VV-31"]}, {"secondary_isolations": [{"tag": "VV-31"}]}, {"note": "opens to VV-31"},
                                  {"bleed_valve": "VV 31"}, {"bleed_valve": "VV31"}, {"bleed_valve": "VV\u201331"}, {"bleed_valve": "VV\u201131"}, {"bleed_vents": ["XV-203", "VV 31"]}])
async def test_every_valve_a_boundary_mentions_is_told(engine, more):
    """In the drawing's own words: only a tag with a plain dash was recognised, and "VV 31" was left out without a word."""
    drawings(engine, {"V-247"}, D={"isolation_valves": [valve("XV-203")], "isolation_boundaries": [boundary("B1", "Isolates V-247", ["XV-203"]) | more]})
    [told] = [w for w in (await engine.assemble_ptw_brief(permit(asset_ids=["V-247"]))).warnings if "ISO-B1 on D also has" in w]
    assert re.search("VV.?31", told)


async def test_a_boundary_that_only_repeats_its_own_valve_raises_no_doubt_and_its_words_are_whole(engine):
    drain = "Isolates V-247 from the feed header, " + "for entry and for hot work, " * 8 + "drained and vented through VV-31"
    drawings(engine, {"V-247"}, D={"isolation_valves": [valve("XV-203")], "isolation_boundaries": [
        boundary("B1", drain, ["XV-203"]) | {"note": "close XV-203 first", "requires_double_block_bleed": True}]})
    brief = await engine.assemble_ptw_brief(permit(asset_ids=["V-247"]))
    assert drain in brief.body and not any("also has" in w for w in brief.warnings)


async def test_a_valve_the_reader_took_for_equipment_is_told(engine):
    nodes = [{"id": "E1", "tag": "HV-21", "type": "gate_valve"}, {"id": "E2", "tag": "SB-4", "type": "spectacle blind"}, {"id": "E3", "tag": "XV-7"},
             {"id": "E4", "tag": "PSV-9", "type": "relief_valve"}, {"id": "E5", "tag": "V-247", "type": "vessel"}]
    drawings(engine, {"V-247"}, verified={"XV-203", "B1"}, D={"isolation_valves": [valve("XV-203")], "isolation_boundaries": [boundary("B1", "Isolates V-247", ["XV-203"])]})
    engine.db.tables["quarantine_items"][-1]["session_context"]["topology"]["equipment_nodes"] = nodes
    [told] = [w for w in (await engine.assemble_ptw_brief(permit(asset_ids=["V-247"]))).warnings if "as equipment" in w]
    assert told.startswith("D shows HV-21 (gate valve), SB-4 (spectacle blind), XV-7 as equipment")


@pytest.mark.parametrize(("tag", "kind", "warned"), [
    ("SV-31", "shutdown_valve", True), ("SSV-31", "surface safety valve", True), ("TSV-31", "stop valve", True), ("V-31", "butterfly", True), ("V-31", "knife gate", True), ("V-31", "manual", True),
    ("SV-31", "relief valve", False), ("PSV-31", "", False), ("FO-31", "orifice_plate", False), ("PV-31", "pressure_vessel", False), ("DV-31", "drum", False), ("E-31", "plate heat exchanger", False), ("CV-31", "check_valve", False)])
async def test_what_was_read_as_equipment_is_always_told_and_warned_of_when_it_can_close(engine, tag, kind, warned):
    drawings(engine, {"V-247"}, verified={"XV-203", "B1"}, D={"isolation_valves": [valve("XV-203")], "isolation_boundaries": [boundary("B1", "Isolates V-247", ["XV-203"])]})
    engine.db.tables["quarantine_items"][-1]["session_context"]["topology"]["equipment_nodes"] = [{"id": "E1", "tag": tag, "type": kind}]
    brief = await engine.assemble_ptw_brief(permit(asset_ids=["V-247"]))
    assert any(tag in w for w in brief.warnings) is warned and (warned or tag in brief.body)


@pytest.mark.parametrize(("where", "part", "warned"), [
    ("spare", {"bleed_valve": "VV-31"}, True), ("spare", {"position": "closed, bleed VV-31"}, True), ("other", {"bleed": "VV-31"}, True), ("own", {"name": "Suction of V-247, bleed VV-31"}, True),
    ("own", {"notes": "slip plate at the suction flange"}, True), ("own", {"notes": "fit a cap on the nozzle"}, True), ("own", {"notes": "rack out the motor breaker"}, True), ("spare", {"status": "removed"}, True),
    ("own", {"isolates": "V-247"}, False), ("own", {"isolation_type": "single"}, False), ("own", {"bleed": "none shown"}, False), ("spare", {"size": '6"', "last_inspected": "2024-06-15", "normally_closed": True}, False)])
async def test_what_any_verified_part_says_is_told_and_a_plain_fact_is_no_warning(engine, where, part, warned):
    valves, borders = [valve("XV-203"), valve("XV-9")], [boundary("B1", "Isolates V-247", ["XV-203"]), boundary("B2", "Isolates T-1", ["XV-9"])]
    {"spare": valves[1], "other": borders[1], "own": borders[0]}[where].update(part)
    drawings(engine, {"V-247"}, D={"isolation_valves": valves, "isolation_boundaries": borders})
    brief = await engine.assemble_ptw_brief(permit(asset_ids=["V-247"]))
    assert any("also has" in w for w in brief.warnings) is warned
    assert warned or "size" not in part or "last inspected: 2024-06-15" in brief.body


@pytest.mark.parametrize(("where", "part", "said"), [
    ("equipment_nodes", {"id": "E1", "tag": "V-247", "type": "vessel", "service": "flash drum, bleed VV-31"}, "VV-31"), ("equipment_nodes", {"id": "E1", "tag": "V-247", "blinds": ["SB-31"]}, "SB-31"),
    ("equipment_nodes", {"id": "E2", "tag": "P-9", "type": "pump", "suction_valve": "HV-31"}, "HV-31"), ("equipment_nodes", {"id": "E3", "name": "HV-31"}, "HV-31"),
    ("instrumentation_loops", {"id": "L1", "loop_id": "FIC-1", "instruments": ["FT-1", "FV-1"], "bypass_valve": "HV-31"}, "HV-31"), ("blinds", {"tag": "SB-31", "bleed": "VV-32"}, "VV-32"),
    ("isolation_valves", valve("XV-9") | {"service": "V-247 drain, bleed VV-31"}, "VV-31"), ("isolation_valves", valve("XV-9") | {"type": "double block and bleed with VV-31"}, "VV-31"),
    ("isolation_boundaries", boundary("B9", "Discharge side", ["XV-203"]) | {"requires_double_block_bleed": True}, "requires double block bleed: yes"),
    ("isolation_boundaries", boundary("B9", "Discharge side", [{"tag": "XV-203", "bleed": "VV-31"}]), "VV-31"), ("spectacles", {"tag": "SB-31"}, "SB-31"),
    ("isolation_boundaries", boundary("B9", "Outlet of V-247", [{"tag": "XV-203", "notes": "No isolation without the spade"}]), "No isolation without the spade"),
    ("isolation_boundaries", boundary("B9", "Outlet of V-247", ["XV-203"]) | {"notes": "No entry before the spade is in"}, "No entry before the spade is in"),
    ("isolation_boundaries", boundary("B9", "Outlet of V-247", ["XV-203"]) | {"blind_at": "V-247"}, "blind at: V-247")])
async def test_every_part_of_a_drawing_tells_a_bleed_or_a_blind(engine, where, part, said):
    """Going by the kind of part left some out. One pass goes over all of them and tells what nothing else printed."""
    topology = {"isolation_valves": [valve("XV-203")], "isolation_boundaries": [boundary("B1", "Isolates V-247", ["XV-203"])]}
    topology[where] = [*topology.get(where, []), part]
    extra = topology.pop(where) if where not in ("isolation_valves", "isolation_boundaries") else None
    drawings(engine, {"V-247"}, D=topology)
    engine.db.tables["quarantine_items"][-1]["session_context"]["topology"] = topology | {"notes": "Fit spade SB-77 before entry"} | ({where: extra} if extra else {})
    brief = await engine.assemble_ptw_brief(permit(asset_ids=["V-247"]))
    # What a listed valve says about itself stands on its own line.
    assert any(said in w for w in brief.warnings) or where == "isolation_valves" and said in brief.body
    assert any("SB-77" in w for w in brief.warnings)


async def test_an_unconfirmed_figure_of_a_drawing_is_not_in_the_brief(engine):
    drawings(engine, {"V-247"}, D={"isolation_valves": [valve("XV-203") | {"set_pressure": "16.23 bar"}], "isolation_boundaries": [boundary("B1", "Isolates V-247", ["XV-203"])]})
    engine.db.tables["quarantine_items"][-1]["session_context"]["topology"]["equipment_nodes"] = [{"id": "E1", "tag": "V-247", "type": "vessel", "design_pressure": "16.23 bar"}]
    brief = await engine.assemble_ptw_brief(permit(asset_ids=["V-247"]))
    assert "16.23" not in brief.body + " ".join(brief.warnings)


async def test_a_tag_out_lists_the_same_isolation_points_as_a_permit(engine):
    """It counted everything on the sheet as "downstream dependencies", the equipment itself too, and cited no drawing."""
    drawings(engine, {"V-247"}, D1={"isolation_valves": [valve("XV-203")], "isolation_boundaries": [boundary("B1", "Isolates V-247", ["XV-203"]) | {"bleed": "VV-1"}]})
    brief = await engine.assemble_tag_out_brief({"event_id": "E1", "asset_id": "V-247", "site_id": "SITE_001", "tag_out_reason": "seal", "occurred_at": datetime.now(UTC).isoformat()})
    assert "\u2022 XV-203, gate valve, normally open" in brief.body and "downstream" not in brief.body + brief.headline and "D1" in {s.document_id for s in brief.sources}
    assert any("VV-1" in w for w in brief.warnings) and "Verify the isolation at XV-203, gate valve, normally open" in brief.action_items


async def test_a_drawing_is_named_by_its_file(engine):
    drawings(engine, {"V-247"}, **{"DOC-1": {"isolation_valves": [valve("XV-203"), valve("XV-9")], "isolation_boundaries": [boundary("B1", "Isolates V-247", ["XV-203"]) | {"bleed": "VV-1"}]}})
    engine.db.tables["documents"][0]["file_name"] = "vessel_sheet.pdf"
    brief = await engine.assemble_ptw_brief(permit(asset_ids=["V-247"]))
    assert "DOC-1" not in brief.body and "on vessel_sheet.pdf" in brief.body and any("on vessel_sheet.pdf also has" in w for w in brief.warnings)


async def test_the_bleed_of_a_double_block_is_no_valve_to_close(engine):
    drawings(engine, {"V-247"}, D={"isolation_valves": [valve("XV-1"), valve("XV-2") | {"normally_open": None, "normally_closed": True, "service": "bleed"}],
                                   "isolation_boundaries": [boundary("B1", "Isolates V-247", ["XV-1", "XV-2"]) | {"requires_double_block_bleed": True}]})
    actions = (await engine.assemble_ptw_brief(permit(asset_ids=["V-247"]))).action_items
    assert "Check the bleed, vent or drain at XV-2, gate valve, normally closed, bleed" in actions and any("asks for double block and bleed" in a for a in actions)


async def test_no_valve_of_a_verified_boundary_is_left_out_without_a_word(engine):
    """Nine bleeds were named as six, and shutdown valves read as equipment or in a control loop were not named at all."""
    drawings(engine, {"V-247"}, D1={
        "isolation_valves": [valve("XV-1")],
        "isolation_boundaries": [boundary("A", "Suction of V-247", ["XV-1"]) | {"bleed_vents": [f"VV-{n}" for n in range(10, 19)]}],
        "equipment_nodes": [{"id": "E1", "tag": "SDV-2", "type": "safety_shutdown_valve"}, {"id": "E2", "tag": "12-HV-3", "type": "other"},
                            {"id": "E3", "tag": "D-4", "type": "damper"}, {"id": "E4", "tag": "PSV-5", "type": "relief_valve"}, {"id": "E5", "tag": "V-248", "type": "vessel"}],
        "instrumentation_loops": [{"id": "L1", "loop_id": "ESD-1", "instruments": ["PT-6", "ESDV-7"]}, {"id": "L2", "instruments": "PT-8, XV-9"}, {"id": "L3", "instruments": [{"tag": "XV-11"}]}]})
    warnings = (await engine.assemble_ptw_brief(permit(asset_ids=["V-247"]))).warnings
    assert any(all(f"VV-{n}" in w for n in range(10, 19)) for w in warnings)
    [stray] = [w for w in warnings if "in a control loop" in w]
    assert all(t in stray for t in ("SDV-2", "12-HV-3", "D-4", "ESDV-7", "XV-9", "XV-11")) and not any(t in stray for t in ("PSV-5", "V-248", "PT-6"))


@pytest.mark.parametrize("more", [{"bleed_valve": "drain valve on the suction line"}, {"blind": "spectacle blind at the suction flange"}, {"secondary_isolations": ["spectacle blind"]},
                                  {"bleed_valve": 51026}, {"bleed_required": True}, {"bleed": "VENT"}, {"notes": "then fit a spade"}])
async def test_a_bleed_or_a_blind_is_told_however_it_is_given(engine, more):
    """Without a digit, as a number or as "true" it was left out without a word."""
    drawings(engine, {"V-247"}, D={"isolation_valves": [valve("XV-203")], "isolation_boundaries": [boundary("B1", "Isolates V-247", ["XV-203"]) | more]})
    assert any("ISO-B1 on D also has" in w for w in (await engine.assemble_ptw_brief(permit(asset_ids=["V-247"]))).warnings)


@pytest.mark.parametrize("point", [{"tag": "XV-203", "bleed": "suction drain"}, {"tag": "XV-203", "type": "double block and bleed"}, {"tag": "XV-203", "type": "gate valve with bleed VV-31"},
                                   {"tag": "XV-203", "normally_open": "closed, bleed VV-31"}])
def test_a_point_that_says_more_than_its_valve_is_not_called_whole(point):
    assert point_tags(point, {"XV-203"}) == (["XV-203"], False)
    assert point_tags({"id": "TOPO-VLV-001", "tag": "XV-203", "type": "gate_valve", "normally_open": True, "service": "to P-101", "confidence": 0.9}, {"XV-203"}) == (["XV-203"], True)


async def test_what_a_valves_own_record_adds_is_told_and_how_it_was_read_is_not(engine):
    told = {"bleed_valve": "VV-31", "status": "removed"}
    drawings(engine, {"V-247"}, D={"isolation_valves": [valve("XV-203") | told | {"confidence": "0.95", "sheet": "1 of 2"}],
                                   "isolation_boundaries": [boundary("B1", "Isolates V-247", ["XV-203"]) | {"bbox": [1, 2, 3, 4], "location": "grid C4"}]})
    warnings = [w for w in (await engine.assemble_ptw_brief(permit(asset_ids=["V-247"]))).warnings if "also has" in w]
    assert len(warnings) == 2 and "VV-31" in warnings[0] and "removed" in warnings[1]


async def test_every_drawing_that_shows_the_equipment_is_cited(engine):
    """A valve of the second drawing stood in the brief, and a flag on it held nothing because only the first was cited."""
    drawings(engine, {"V-247"}, D1={"isolation_valves": [valve("XV-1")], "isolation_boundaries": [boundary("B1", "Isolates V-247", ["XV-1"])]}, D2={"isolation_valves": [valve("XV-2")]})
    brief = await engine.assemble_ptw_brief(permit(asset_ids=["V-247"]))
    assert {s.document_id for s in brief.sources if s.document_type == "pid_drawing"} == {"D1", "D2"} and "XV-2, gate valve, normally open, on D2" in brief.body


async def test_a_valve_drawn_without_its_dash_is_found_in_the_register(engine):
    drawings(engine, {"V-247"}, D={"isolation_valves": [valve("XV 204")], "isolation_boundaries": [boundary("B1", "Isolates V-247", ["XV 204"])]})
    brief = await engine.assemble_ptw_brief(permit(asset_ids=["V-247"]))
    assert "Not in the equipment register" not in brief.body and any("XV-204" in w and "inspection" in w for w in brief.warnings)


async def test_a_boundary_of_odd_shapes_does_not_cost_the_permit_its_drawing(engine):
    drawings(engine, {"V-247"}, D={"isolation_valves": [valve("XV-203")], "isolation_boundaries": [
        {"id": "B", "boundary_id": [1], "description": 5, "primary_isolations": 5}, {"id": "C", "description": {"x": "V-247"}, "primary_isolations": [[["XV-203"]], None, 5, {"tag": None}]}]})
    brief = await engine.assemble_ptw_brief(permit(asset_ids=["V-247"]))
    assert "D" in {s.document_id for s in brief.sources} and not any("Could not check" in w for w in brief.warnings)


async def test_a_drawing_that_only_may_show_the_equipment_is_named_and_its_valves_hold(engine, monkeypatch):
    async def shown(_labels):
        return [{"document_id": "D", "sure": False, "label": "20-V-247"}]

    async def nothing(*_a, **_k):
        return []
    drawings(engine, {"V-247"}, D={"isolation_valves": [valve("XV-203")], "isolation_boundaries": []})
    monkeypatch.setattr(engine.graph, "drawings_showing", shown)
    monkeypatch.setattr(engine.graph, "get_verified_topology_for_asset", nothing)
    brief = await engine.assemble_ptw_brief(permit(asset_ids=["V-247"]))
    assert any("D shows “20-V-247”, which may be V-247" in w for w in brief.warnings) and "D" in {s.document_id for s in brief.sources}
    assert "no drawing verified by an engineer gives them" in brief.body
    assert not any("not verified" in w or "shows this equipment" in w for w in brief.warnings)  # every part is verified, and it only may show it


async def test_a_permit_cites_the_papers_about_its_equipment_and_every_drawing_it_was_read_from(engine, monkeypatch):
    """The papers went missing once the drawings were cited, and "TEST_SEPARATOR" was taken for a file of our own tests."""
    async def knowledge(_asset):
        return [{"edge": {"document_id": "D-REPORT", "relationship_type": "INSPECTION_RECORD", "authority_level": 4, "verification_status": "verified"}}]
    drawings(engine, {"V-247"}, D={"isolation_valves": [valve("XV-203")], "isolation_boundaries": [boundary("B1", "Isolates V-247", ["XV-203"])]})
    engine.db.tables["documents"][0]["file_name"] = "TEST_SEPARATOR_PID.png"
    monkeypatch.setattr(engine.graph, "get_asset_knowledge_at", knowledge)
    brief = await engine.assemble_ptw_brief(permit(asset_ids=["V-247"]))
    assert {"D", "D-REPORT"} <= {s.document_id for s in brief.sources}


# --- what the other briefs count -------------------------------------------------------------------


async def test_a_job_opened_and_closed_is_one_failure_and_the_greasing_is_none(engine):
    """One seal job, its closing report, a greasing and a second leak read "3 times in 90 days, 4 work orders"."""
    engine.db.tables["operational_events"] = [
        order("2026-06-01", "P-101", "WO-1"), order("2026-06-03", "P-101", "WO-1", close_notes="seal replaced"), order("2026-06-20", "P-101", "WO-2", code="PM-GREASE"),
        order("2026-07-20", "P-101", "WO-9")]
    assert _count_recurrences(engine.db.tables["operational_events"], failure_family("SEAL-FAIL"), "WO-9") == 1
    brief = await engine.assemble_recurring_failure_brief({"event_id": "E", "asset_id": "P-101", "site_id": "SITE_001", "failure_code": "SEAL-FAIL", "failure_family": "seal",
                                                           "recurrence_count": 1, "work_order_id": "WO-9", "occurred_at": NOW})
    assert "2 times in 90 days" in brief.headline and "Failure timeline, 90 days, 2 work orders" in brief.body
    assert "PM-GREASE" not in brief.body.split("Failure timeline")[1].split("\n\n")[0] and "Three or more" not in brief.body


async def test_a_late_inspection_names_only_what_came_before_it(engine):
    engine.db.tables["operational_events"] = [event("insp", d, "P-101", inspection_type="ut", result="passed") for d in ("2026-05-02", "2026-07-25")] + [
        order("2026-07-01", "P-101", "WO-1", code="PM-GREASE")]
    brief = await engine.assemble_inspection_brief({"event_id": "E", "asset_id": "P-101", "site_id": "SITE_001", "inspection_type": "ut", "result": "failed", "occurred_at": NOW})
    assert "Previous inspection: " in brief.body and "2026-07-25" not in brief.body and "25 Jul" not in brief.body
    assert "1 work order in the 90 days before" in brief.headline and "prior failure" not in brief.headline


async def test_a_tag_out_calls_no_old_permit_active_and_names_a_flagged_valve(engine):
    drawings(engine, {"V-247"}, D1={"isolation_valves": [valve("XV-203")], "isolation_boundaries": [boundary("B1", "Isolates V-247", ["XV-203"])]})
    now = datetime.now(UTC)
    engine.db.tables["operational_events"] = [
        {"event_id": f"E{n}", "event_type": "ptw_generated", "site_id": "SITE_001", "asset_id": "V-247", "occurred_at": (now - timedelta(hours=h)).isoformat(),
         "payload": {"ptw_id": number, "asset_ids": ["V-247"]}} for n, (number, h) in enumerate([("PTW-OLD", 24 * 200), ("PTW-1", 3), ("PTW-1", 2), ("PTW-2", 1)])]
    engine.db.tables["quarantine_items"].append({"item_id": "F1", "asset_id": "XV-203", "input_type": "deviation_flag", "review_status": "pending", "submitted_by": "u-1", "content": "passing"})
    brief = await engine.assemble_tag_out_brief({"event_id": "E", "asset_id": "V-247", "site_id": "SITE_001", "tag_out_reason": "seal", "occurred_at": now.isoformat()})
    assert "2 permits in the last 24 hours" in brief.headline and "PTW-OLD" not in brief.body and "Kairos does not read when a permit is closed" in brief.body
    assert any(w.startswith("XV-203 has an open deviation flag") for w in brief.warnings)


@pytest.mark.parametrize(("what", "told"), [
    ("Isolates UNIT 20 V-247 for maintenance", True), ("Isolates V-247 of unit 20", True), ("Isolation of U20 V-247", True), ("Isolation for 20 V-247", True), ("Isolates BOILER 2 V-247", True),
    ("Isolates V-247", False), ("Suction of V-247 from the 2 inch header", False), ("Isolates V-247 DN 50 inlet", False)])
async def test_a_boundary_that_names_a_unit_beside_the_tag_is_for_a_person(engine, what, told):
    """The valve of unit 20's V-247 was listed as the isolation of ours."""
    drawings(engine, {"V-247"}, D={"isolation_valves": [valve("XV-203")], "isolation_boundaries": [boundary("B1", what, ["XV-203"])]})
    warnings = (await engine.assemble_ptw_brief(permit(asset_ids=["V-247"]))).warnings
    assert any("not another unit's" in w for w in warnings) is told


async def test_a_valve_that_an_engineer_rejected_is_called_that(engine):
    drawings(engine, {"V-247"}, verified={"B1"}, D={"isolation_valves": [valve("XV-203")], "isolation_boundaries": [boundary("B1", "Isolates V-247", ["XV-203"])]})
    engine.db.tables["quarantine_items"].append({"item_id": "q9", "review_status": "disputed", "session_context": {"source_document_id": "D", "id": "XV-203", "element_group": "isolation_valves"}})
    brief = await engine.assemble_ptw_brief(permit(asset_ids=["V-247"]))
    assert "XV-203, an engineer rejected this valve" in brief.body and any("An engineer rejected XV-203 on D" in w for w in brief.warnings)
    assert "verified each one" not in str(brief.sources)


async def test_a_figure_nobody_checked_never_reaches_a_permit(engine):
    drawings(engine, {"V-247"}, D={"isolation_valves": [valve("XV-203") | {"service": "HP steam 42 barg 400°C", "mawp": "45", "pn": 40}],
                                   "isolation_boundaries": [boundary("B1", "Isolates V-247 at 18.5 kg/cm²g", ["XV-203"])]})
    brief = await engine.assemble_ptw_brief(permit(asset_ids=["V-247"]))
    said = "\n".join([brief.body, *brief.warnings])
    assert "HP steam (figure not checked)" in said and not any(f in said for f in ("42", "400", "18.5", "mawp", " 45", "pn:"))



@pytest.mark.parametrize("text, kept", [
    ("steam 400 K", 0), ("steam 12 bars", 0), ("N2 7 ATM", 0), ("steam 300#", 0), ("180F", 0), ("250 PSIG", 0), ("50 mmWC", 0), ("16 (bar)", 0), ("18 to 20 bar", 0), ("18.5/20 bar", 0), ("1.6MPaG", 0), ("12 ata", 0), ("180 \u2103", 0), ("180 Celsius", 0), ("bar 18.5", 0), ("P=18.5", 0), ("18.5-bar", 0), ("3.5e3 kPa", 0), ("18\u00b75 bar", 0), ("SP 18.5", 0), ("MAWP 1850 PSIG", 0), ("1 850 kPa", 0), ("-5 \u00b0C", 0),
    ("P-101 K", 1), ("TANK 101 C", 1), ("P-101A", 1), ("line 6 in", 1), ("Unit 2 feed", 1), ("2 bleeds", 1), ("P 101", 1), ("SP-101 A", 1), ("40 % open", 1)])
def test_an_unchecked_figure_is_hidden_and_a_name_is_not(text, kept):
    from api.services.brief_facts import without_figures

    said = without_figures(text)
    assert said == text if kept else "(figure not checked)" in said and not any(c.isdigit() for c in said.replace("N2", ""))


@pytest.mark.parametrize("drawn, position, in_words", [
    ({"normally_open": 0}, False, None), ({"normally_open": "false"}, False, None), ({"normally_open": "Yes"}, True, None), ({"normally_open": "Normally open"}, True, None),
    ({"normally_closed": True}, False, None), ({"normally_closed": "closed"}, False, None), ({"normally_closed": 0}, True, None), ({"normally_open": "NO"}, "NO", None),
    ({"normally_open": True, "normally_closed": False}, True, None), ({"normally_open": True, "normally_closed": True}, None, "normally open and normally closed"), ({}, None, None)])
def test_a_position_is_read_in_every_way_a_drawing_reader_writes_it(drawn, position, in_words):
    from api.services.brief_facts import read_position

    read = read_position({"tag": "XV-1"} | drawn)
    assert read.get("normally_open") == position and read.get("drawn_as") == in_words


async def test_a_drawing_nobody_verified_the_name_on_gives_no_isolation_points(engine):
    async def showing(_labels):
        return [{"document_id": "D-PID", "sure": False, "label": "V-247", "status": "disputed"}]
    drawings(engine, {"V-247"}, verified={"XV-203"}, **{"D-PID": {"isolation_valves": [valve("XV-203")], "isolation_boundaries": [boundary("B1", "Isolates V-247", ["XV-203"])]}})
    engine.graph.drawings_showing = showing
    brief = await engine.assemble_ptw_brief(permit(asset_ids=["V-247"]))
    assert "XV-203, gate valve" not in brief.body
    assert any("D-PID shows" in w and "an engineer rejected" in w for w in brief.warnings)
    engine.db.tables["quarantine_items"] = []
    assert "The record of drawing D-PID is missing. Check its isolation points by hand" in (await engine.assemble_ptw_brief(permit(asset_ids=["V-247"]))).warnings


async def test_a_tag_on_two_machines_of_the_plant_isolates_neither_for_sure(engine):
    engine.db.tables["assets"] += [{"asset_id": "EQ-1", "site_id": "SITE_001", "tag_number": "V-900"}, {"asset_id": "EQ-2", "site_id": "SITE_001", "tag_number": "V-900"}]
    drawings(engine, {"V-900"}, D={"isolation_valves": [valve("XV-203")], "isolation_boundaries": [boundary("B1", "Isolates V-900", ["XV-203"])]})
    brief = await engine.assemble_ptw_brief(permit(asset_ids=["EQ-1"]))
    assert "XV-203, gate valve" not in brief.body
    assert any("V-900 is also the tag of EQ-2" in w for w in brief.warnings)
