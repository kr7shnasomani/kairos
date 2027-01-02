"""The rules that permits, limits and decisions must keep in every situation, tried on many made-up ones.

The other tests each hold one case that went wrong. These state the rule itself, so a case nobody thought of fails here
first. Every situation comes from its seed, so a failure is the same each time: the seed is in the test's name.

Service-free: fakes only. No stack, no secrets, no network.
"""

import json
import random
import re
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, Response

from api.routers import documents, governance
from api.services.limits import exact_limit, quantity, read_limits, same_value
from api.services.tags import named_on
from tests.test_brief_content import boundary, drawings, engine, permit, valve  # noqa: F401 - `engine` is a fixture
from tests.test_limits import Db, Graph, store

# --- a label on a drawing is never a plain no for what it prints ------------------------------------

AROUND = [("", ""), ("(", ")"), ("[", "]"), ("<", ">"), (" (", ")"), (' "', '"'), (" ", "")]
BETWEEN = ["/", " / ", ",", ", ", " & ", "&", " AND ", " and ", "+", "|", ";", " OR ", "\n", " ", "-"]
RANGE = [" TO ", "-", " - ", "..", "\u2026", " THRU ", " -> ", "\u2192", " ~ ", " UP TO ", " bis "]
BEFORE, AFTER = ["", "FEED PUMP ", "MAIN\n", "(EXIST.) ", "LINE 4 ", "FROM "], ["", " (BYPASS)", "\nSPARE", " CLOSED", ' 6"', " - NEW", " N.C."]


def printed(r) -> tuple[str, list[str], str]:
    """(a label, every tag it prints, the tag one reads first)."""
    k, n, dash, (left, right), j = r.choice(["P", "XV", "PSV", "FCV", "E"]), r.randint(100, 9990), r.choice(["-", " ", "", "_", ".", "\u2011", " - "]), r.choice(AROUND), r.choice(BETWEEN)
    (a, b), m, top = sorted(r.sample("ABCDEF", 2)), n + r.choice([-3, 1, 2, 7]), n + r.randint(2, 9)
    label, names = r.choice([
        (f"{k}{dash}{n}{left}{a}{j}{b}{right}", [f"{n}{a}", f"{n}{b}"]), (f"{k}{dash}{n}{j}{m}", [f"{n}", f"{m}"]), (f"{k}{dash}{n}{j}{k}{dash}{m}", [f"{n}", f"{m}"]),
        (f"{k}{dash}{n}{r.choice(RANGE)}{r.choice(['', k + dash])}{top}", [f"{n}", f"{n + 1}", f"{top}"]), (f"{k}{dash}{n}{a}{j}{k}{dash}{n}{b}", [f"{n}{a}", f"{n}{b}"]),
        (f"{k}{dash}{n}{j}{m}{left}{a}{r.choice(['/', '&', ', '])}{b}{right}", [f"{n}{a}", f"{m}{b}"]), (f"{k}s{dash}{n}{j}{m}", [f"{n}", f"{m}"])])
    return r.choice(BEFORE) + label + r.choice(AFTER), [f"{k}-{x}" for x in names], f"{k}-{n}"


@pytest.mark.parametrize("seed", range(40))
def test_a_label_is_never_a_no_for_a_tag_it_prints_nor_a_yes_for_another(seed):
    """A no leaves a drawing out of the permit, and a flag on the valve holds nothing. A yes lists the valve as the machine's own."""
    r = random.Random(seed)
    for _ in range(200):
        label, names, first = printed(r)
        assert not [n for n in names if named_on(label, n) is False], label
        kind, number = first.split("-")
        others = {f"{kind}-{number[1:]}", f"{kind}-{number}9", f"Z{kind}-{number}", f"20-{kind}-{number}", f"{kind}-{number[-1]}"} - set(names)
        assert not [n for n in others if named_on(label, n)], label


# --- a permit never leaves a valve out without a word ----------------------------------------------

NAMED = ["Isolates {}", "Suction of {}", "Discharge of {}, both sides"]
NOT_NAMED = ["", "Discharge side", "Isolates T-900", "Isolates the slop tank"]
WRITTEN = [
    lambda tags: tags, lambda tags: ", ".join(tags), lambda tags: "/".join(tags), lambda tags: " and ".join(tags), lambda tags: [{"tag": t} for t in tags],
    lambda tags: [f"{tags[0]} (with {t})" for t in tags], lambda tags: f"{tags[0]} to {tags[-1]}", lambda tags: [{"tag": tags[0], "bleed": tags[-1]}],
    lambda tags: "; ".join(tags) + " N/C", lambda tags: " + ".join(tags), lambda _tags: None, lambda _tags: 7,
]


@pytest.mark.parametrize("seed", range(150))
async def test_every_valve_of_a_permits_drawings_is_shown_or_warned_about(engine, seed):  # noqa: F811
    rng = random.Random(seed)
    asset = rng.choice(["V-247", "P-9B"])
    engine.db.tables["assets"].append({"asset_id": "P-9B", "site_id": "SITE_001", "equipment_class": "pump"})
    drawn, checked, unrecorded = {}, set(), set()
    for d in [f"D{n}" for n in range(rng.randint(1, 3))]:
        tags = [f"{rng.choice(['XV-', 'HV', 'BV-'])}{n}" for n in rng.sample(range(100, 999), rng.randint(0, 4))]
        said = [rng.choice(NAMED).format(rng.choice([asset, "P-9A/B"] if asset == "P-9B" else [asset, "V247"])) if rng.random() < 0.6 else rng.choice(NOT_NAMED)
                for _ in range(rng.randint(0, 3))]
        drawn[d] = {
            "isolation_valves": [{"id": f"{d}-{t}", "tag": t, "type": rng.choice(["gate_valve", None, 3]), "normally_open": rng.choice([True, False, None, "yes"])} for t in tags],
            "isolation_boundaries": [{"id": f"{d}-B{n}", "boundary_id": f"ISO-{d}-{n}", "description": what,
                                      "primary_isolations": rng.choice(WRITTEN)(rng.sample([*tags, "ZV-1000"], rng.randint(1, len(tags) + 1))) if tags else None}
                                     for n, what in enumerate(said)],
        }
        checked |= {e["id"] for group in drawn[d].values() for e in group if rng.random() < 0.7}
        if rng.random() < 0.15:
            unrecorded.add(d)
    drawings(engine, {asset}, verified=checked, **drawn)
    engine.db.tables["quarantine_items"] = [r for r in engine.db.tables["quarantine_items"] if r["item_id"] not in {f"m{d}" for d in unrecorded}]

    brief = await engine.assemble_ptw_brief(permit(asset_ids=[asset]))
    told = "\n".join([brief.body, *brief.warnings])
    for d, found in drawn.items():
        if d in unrecorded:
            assert f"The record of drawing {d} is missing" in told
            continue
        for v in found["isolation_valves"]:
            # A valve of a boundary that is itself shown is on record there: it can isolate something else.
            by_boundary = any(b["id"] in checked and b["boundary_id"] in told and v["tag"] in json.dumps(b["primary_isolations"]) for b in found["isolation_boundaries"])
            assert v["tag"] in told or by_boundary, f"{v['tag']} on {d} is silent"
        for b in found["isolation_boundaries"]:
            assert b["boundary_id"] in told, f"{b['boundary_id']} on {d} is silent"
            if b["id"] in checked and re.search(rf"{asset}|P-9A/B" if asset == "P-9B" else asset, b["description"]):
                # Its own points, also one the drawing's list of valves does not have, or a warning to take them from the drawing.
                unread = f"Not every isolation point of {b['boundary_id']} on {d} could be read" in told
                for tag in re.findall(r"[A-Z]+-?\d{3,4}", json.dumps(b["primary_isolations"])):
                    assert tag in told or unread, f"{tag} of {b['boundary_id']} on {d} is silent"
    # Nothing unverified is offered as a point to rely on.
    for line in re.findall(r"^  • (.+)$", brief.body.split("History of each device")[0], re.M):
        for d, found in drawn.items():
            for v in found["isolation_valves"]:
                if line.startswith(f"{v['tag']}, ") and not any(f"{x}-{v['tag']}" in checked for x in drawn):
                    assert "not verified on its own" in line
    assert any("drawing" in a.lower() for a in brief.action_items)


# --- a figure is read right, or a person hears of it -------------------------------------------------

PRINTED = {
    "16.2 bar": ["16.2 bar", "16.2bar", "16,2 bar", "16.20 bar", "16.2 BAR", "16.2 barg", "16.2 bar(g)", "1620 kPa", "1 620 kPa", "1,620 kPa", "1\u00a0620 kPa", "1\u202f620 kPa",
                 "1'620 kPa", "1.620 kPa", "1.62 MPa", "235 psi", "235 psig", "16.2 bar/235 psi", "235 psi/16.2 bar", "16.2 bar (235 psi)", "15/16.2 bar", "\u201316.2 bar"],
    "150 °C": ["150 °C", "150°C", "150 degC", "150 deg C", "150 degrees C", "150 ºC", "302 °F", "150 °C/302 °F", "48 barg/150 °C", "-29/150 °C"],
    "120000 kg/h": ["120000 kg/h", "120,000 kg/h", "1,20,000 kg/h", "120 000 kg/h", "120 t/h", "120.000 kg/h"],
    "5 mm/s": ["5 mm/s", "5.0 mm/s", "5 mm/sec", "3/5 mm/s", "0.5 cm/s", "5 mm/s rms", "5 mm/s RMS"],
}
SENTENCES = ["Maximum {n} of HE-301 is {v}.", "The {n} of HE-301 must not exceed {v} at any time.", "{n} of HE-301, maximum: {v}", "HE-301 | {n} | max | {v} |",
             "The {n} limit of HE-301 has been revised from the previous {old} to {v}.", "Stage 2 of HE-301: maximum {n} {v}.", "HE-301 may run at up to {v} ({n})."]
NAME = {"16.2 bar": ("operating pressure", "18.5 bar"), "150 °C": ("operating temperature", "180 °C"), "120000 kg/h": ("flow", "140 t/h"), "5 mm/s": ("vibration", "7 mm/s")}


@pytest.mark.parametrize(("truth", "printed"), [(t, p) for t, forms in PRINTED.items() for p in forms])
@pytest.mark.parametrize("sentence", SENTENCES)
async def test_a_figure_is_stored_right_or_a_person_hears_of_it(truth, printed, sentence):
    name, old = NAME[truth]

    async def ask(prompt):  # a model that calls every listed value the maximum: the worst case for the code behind it
        values = re.search(r"\nValues: (.+)", prompt)[1].split(" | ")
        return json.dumps([{"passage": 1, "value": v, "kind": "max", "name": name, "equipment": ["HE-301"], "own": True} for v in values])

    found, whole = await read_limits(sentence.format(n=name, v=printed, old=old), {"HE-301": "HE-301"}, ask)
    certain = [r["value"] for r in found if r["confidence"] >= 0.7 and quantity(r["value"])[0] == quantity(truth)[0]]
    assert not [v for v in certain if not same_value(v, truth)], f"stored as certain: {certain}"
    assert certain or found or not whole, "skipped, and the paper still counts as fully read"


# --- a decision is never anyone's own, and nothing in dispute is hidden ------------------------------

PEOPLE = ["u-1", "u-2", "u-3"]
LIMITS = ["MAX_BEARING_TEMPERATURE", "MAX_BEARING_TEMP", "MAX_THRUST_BEARING_TEMPERATURE"]
VALUES = ["90 degC", "100 degC", "100.4 degC", "110 degC"]


class World:
    """One asset, and people who upload papers, replace them and decide, in any order."""

    def __init__(self, monkeypatch):
        self.graph, self.db, self.papers = Graph(), Db(documents=[]), []
        for router in (governance, documents):
            monkeypatch.setattr(router, "GraphService", lambda _d: self.graph)
        async def flagged(*_a, **_k):
            return None
        self.search = SimpleNamespace(update=flagged)
        monkeypatch.setattr(documents, "VectorStoreService", lambda *_a: SimpleNamespace(mark_superseded=flagged))

    async def upload(self, person, parameter, value, level, dated=True):
        paper = f"D-{len(self.papers) + 1}"
        self.papers.append((paper, person, parameter, value))
        day = f"20{10 + len(self.papers)}-01-01"
        self.db.table("documents").insert({"document_id": paper, "ingested_by": person, "occurred_at": day if dated else None, "status": "active",
                                              "authority_level": level, "access_tags": {"site_id": "S"}}).execute()
        await store(self.graph, self.db, paper, value, parameter=parameter, level=level, day=day)

    async def replace(self, old, new, person, second):
        """Ask to replace a paper with another one, have `second` approve it when that is needed, and ask again."""
        def who(user):
            return {"user_id": user, "role": "admin", "site_id": "S"}

        async def ask():
            return await documents.supersede_document(
                old, who(person), Response(), self.db, None, self.search, None, documents.settings, new_document_id=new)

        before = await self.graph.limits_in_force("HE-301")
        try:
            done = await ask()
            if done["status"] == "superseded" and not done["moc_id"]:
                after = await self.graph.limits_in_force("HE-301")
                for a in before:
                    assert any(exact_limit(a["relationship_type"], b["relationship_type"]) and same_value(a["value"], b["value"], rounding=False) for b in after), (
                        f"{person} alone took {a['value']} out of force")
                return
            assert await self.graph.limits_in_force("HE-301") == before, "asking changed something"
            await governance.approve_moc_item(done["moc_id"], self.db, None, who(second), {})
            assert second != person and not any(p == second for d, p, *_ in self.papers if d == new), f"{second} approved their own paper"
            assert (await ask())["status"] == "superseded"
        except HTTPException as refused:
            assert refused.status_code in (400, 403, 409), refused.detail

    def open_conflicts(self):
        return [c for c in self.db.rows("knowledge_conflicts") if c["status"] != "resolved"]

    async def decide(self, how, conflict, person):
        who = {"user_id": person, "role": "admin", "site_id": "S"}
        moc = next((m["moc_id"] for m in self.db.rows("moc_items") if m.get("conflict_id") == conflict["conflict_id"]), None)
        name = conflict["source_a"]["parameter"]
        had_one = [f for f in await self.graph.limits_in_force("HE-301") if exact_limit(f["relationship_type"], name)]
        try:
            if how == "approve" and moc:
                await governance.approve_moc_item(moc, self.db, None, who, {})
            elif how == "reject" and moc:
                await governance.reject_moc_item(moc, self.db, governance.RejectMocRequest(reason="no"), who)
            else:
                await governance.resolve_conflict(conflict["conflict_id"], who, self.db, {}, driver=None)
        except HTTPException as refused:
            assert refused.status_code in (400, 403, 409), refused.detail
            return False
        if exact_limit(name, conflict["source_b"]["parameter"]):
            left = [f for f in await self.graph.limits_in_force("HE-301") if exact_limit(f["relationship_type"], name)]
            assert left or not had_one, f"{how} left the equipment with no limit"
        return True

    def brought(self, person, side):
        """Whether this person uploaded any paper that sets the value of this side."""
        return any(p == person and exact_limit(parameter, side["parameter"]) and same_value(value, side["value"]) for _, p, parameter, value in self.papers)

    async def nothing_hidden(self):
        facts = await self.graph.limits_in_force("HE-301")
        for a in facts:
            for b in facts:
                if a["document_id"] != b["document_id"] and exact_limit(a["relationship_type"], b["relationship_type"]) and same_value(a["value"], b["value"]) is False:
                    assert any(
                        same_value(x["value"], a["value"]) and same_value(y["value"], b["value"]) and exact_limit(x["parameter"], a["relationship_type"]) and exact_limit(y["parameter"], b["relationship_type"])
                        for c in self.open_conflicts() for x, y in ((c["source_a"], c["source_b"]), (c["source_b"], c["source_a"]))
                    ), f"{a['value']} of {a['document_id']} and {b['value']} of {b['document_id']} are both in force and nobody is asked"


@pytest.mark.parametrize("seed", range(200))
async def test_decisions_in_any_order_keep_the_rules(monkeypatch, seed):
    rng, world = random.Random(seed), World(monkeypatch)
    limits = LIMITS if seed % 3 else ["CLEANING_INTERVAL"]
    values = VALUES if seed % 3 else ["3 months", "6 months", "12 months"]
    for _ in range(rng.randint(4, 14)):
        what, waiting = rng.random(), world.open_conflicts()
        if what < 0.45 or not waiting:
            await world.upload(rng.choice(PEOPLE), rng.choice(limits), rng.choice(values), rng.randint(1, 5), rng.random() < 0.5)
        elif what < 0.55:
            await world.replace(rng.choice(world.papers)[0], rng.choice(world.papers)[0], *rng.choices([*PEOPLE, "u-9"], k=2))
        else:
            conflict, person, how = rng.choice(waiting), rng.choice([*PEOPLE, "u-9"]), rng.choice(["approve", "reject", "resolve"])
            a, b, own = conflict["source_a"], conflict["source_b"], conflict["track"] == "engineering"
            if await world.decide(how, conflict, person) and own:
                assert not world.brought(person, b if how == "approve" else a), f"{person} decided to {how} for their own value"
                if how == "approve":
                    assert any(same_value(f["value"], b["value"]) for f in await world.graph.limits_in_force("HE-301")), "approved a value nobody sets"
        await world.nothing_hidden()
    # Somebody who brought in nothing can always bring every question to an end.
    for _ in range(60):
        if not (waiting := world.open_conflicts()):
            break
        if not await world.decide("approve", waiting[0], "u-9"):
            await world.decide("reject", waiting[0], "u-9")
            await world.decide("resolve", waiting[0], "u-9")
        await world.nothing_hidden()
    assert not world.open_conflicts(), "a conflict that nobody can close"


# --- what a drawing says is told, whatever shape it came in ------------------------------------------

KEYS = ["isolation", "isolated_by", "isolation_valves", "bleed", "blind", "drain_valve", "second_valve", "status", "locked", "connections", "service", "type", "pressure_barrier",
        "level_of_isolation", "temporary_line", "temporary", "interlock", "zustand", "q7", "remarks", "general", "Absperrung", "flow_path"]
SHUTS = ["two gate valves at header", "spectacle blind at suction", "out of service, suction plugged", "locked closed at header", "double block, at header", "isolated at battery limit"]
PLAIN = ["strainer, take out first", "see sheet QX-77", "geöffnet über Hebel", "N3 towards the flare header, north side of the rack"]


def placed(rng, key, said):
    """A drawing that says `said` under `key`, somewhere."""
    pump, v, b = {"id": "E1", "tag": "V-247", "type": "vessel"}, valve("XV-203"), boundary("B1", "Isolates V-247", ["XV-203"])
    topology = {"isolation_valves": [v], "isolation_boundaries": [b], "equipment_nodes": [pump], "instrumentation_loops": [{"id": "L1", "loop_id": "FIC-9", "instruments": ["FT-9"]}]}
    value = rng.choice([said, [said], {"what": said}])
    where = rng.choice(["valve", "boundary", "machine", "loop", "beside", "group", "named", "nested"])
    if where == "beside":
        topology[f"{key}_x"] = said
    elif where == "group":
        topology["specialties"] = rng.choice([{"tag": "QQ-12", key: value}, [{"tag": "QQ-12", key: value}], {"QQ-12": {key: value}}, {"QQ-12": said}, [said]])
    elif where == "named":
        topology[f"{key}_list"] = {"rows": [{key: value}]}
    elif where == "nested":
        pump["nozzles"] = [{"n": "N1", key: value}]
    else:
        {"valve": v, "boundary": b, "machine": pump, "loop": topology["instrumentation_loops"][0]}[where][key] = value
    return topology


@pytest.mark.parametrize("seed", range(300))
async def test_whatever_a_drawing_says_is_in_the_permit_and_what_shuts_a_line_is_a_warning(engine, seed):  # noqa: F811
    """Lists of known keys and shapes each left something out. Nothing is dropped because nobody thought of its key."""
    rng = random.Random(seed)
    key, shuts = rng.choice(KEYS), rng.random() < 0.6
    said = rng.choice(SHUTS if shuts else PLAIN)
    topology = placed(rng, key, said)
    drawings(engine, {"V-247"}, D={k: topology[k] for k in ("isolation_valves", "isolation_boundaries")})
    engine.db.tables["quarantine_items"][-1]["session_context"]["topology"] = topology
    brief = await engine.assemble_ptw_brief(permit(asset_ids=["V-247"]))
    words = said.replace("_", " ")
    own_line = words in " ".join(line for line in brief.body.splitlines() if "XV-203, " in line)  # the type of a listed valve stands right beside its tag
    assert any(words in w for w in brief.warnings) or own_line if shuts else words in brief.body + " ".join(brief.warnings), json.dumps([topology, brief.warnings, words in brief.body], ensure_ascii=False)


@pytest.mark.parametrize("value", ["open", "closed", "normally open", "gate valve", True, 2, "3/4 inch ball"])
@pytest.mark.parametrize("key", ["bleed", "blind", "drain_valve", "second_valve", "vent"])
async def test_a_bleed_is_told_also_when_its_value_is_printed_already(engine, key, value):  # noqa: F811
    """"bleed: open" was skipped because the line said "normally open"."""
    drawings(engine, {"V-247"}, D={"isolation_valves": [valve("XV-203") | {key: value}], "isolation_boundaries": [boundary("B1", "Isolates V-247", ["XV-203"])]})
    assert any(key.replace("_", " ") in w for w in (await engine.assemble_ptw_brief(permit(asset_ids=["V-247"]))).warnings)


SERVICES = ["vent condenser", "closed drain", "vent gas knock-out", "drain cooler", "bypass control", "crude feed", "flash gas", "amine reflux", "slop oil"]


@pytest.mark.parametrize("seed", range(20))
async def test_an_ordinary_clean_drawing_gets_no_warning(engine, seed):  # noqa: F811
    """A page full of warnings is read by nobody, and the one that matters is missed."""
    rng = random.Random(seed)
    topology = {
        "isolation_valves": [valve("XV-203")], "isolation_boundaries": [boundary("B1", "Isolates V-247", ["XV-203"])],
        "equipment_nodes": [{"id": "E0", "tag": "V-247", "type": "vessel", "service": "crude feed"},
                            *({"id": f"E{n}", "tag": f"{rng.choice(['P', 'V', 'E', 'K'])}-{rng.randint(300, 999)}", "type": rng.choice(["pump", "vessel", "heat_exchanger", "compressor"]),
                               "service": rng.choice(SERVICES), "design_pressure": "16 bar", "temperature": "120 C"} for n in range(1, 20))],
        "instrumentation_loops": [{"id": f"L{n}", "loop_id": f"FIC-{n}", "instruments": [f"FT-{n}", f"FV-{n}"], "service": "flow control"} for n in range(600, 606)],
    }
    drawings(engine, {"V-247"}, D={k: topology[k] for k in ("isolation_valves", "isolation_boundaries")})
    engine.db.tables["quarantine_items"][-1]["session_context"]["topology"] = topology
    assert not [w for w in (await engine.assemble_ptw_brief(permit(asset_ids=["V-247"]))).warnings if "Check on the drawing" in w or "Check it on the drawing" in w]
