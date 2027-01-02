"""
Layer 1 golden-record import — `routers/assets.partition_import_rows`.

Pins the three rejection classes and, most importantly, that bulk import cannot become the
write-side hole in the tenancy boundary `site_scope` closes on the read side.

Service-free: the partition is pure — the caller supplies existing ids and the permitted site.
"""

import random
import re

import pytest
from fastapi import HTTPException

from api.models.asset import ASSET_TAG_PATTERN, AssetBulkImport, AssetImportRow
from api.routers import assets
from api.routers.assets import partition_import_rows
from tests.fakes import Tables


def _row(asset_id=None, site_id="SITE_001", tag=None):
    return AssetImportRow(
        asset_id=asset_id,
        tag_number=tag or f"TAG-{asset_id or 'NEW'}",
        name="Feed Pump",
        equipment_class="PUMP",
        criticality="critical",
        site_id=site_id,
        facility_id="FAC_001",
    )


def _ids(entries):
    return [e["asset_id"] for e in entries]


def _created(part):
    return [r.asset_id for _, r in part["to_create"]]


# ---------------------------------------------------------------------------
# Existing assets are skipped, never overwritten
# ---------------------------------------------------------------------------

def test_existing_assets_are_skipped_not_recreated():
    """
    The point of the skip. Neo4j's `ON CREATE SET` already refuses to clobber, but the DSQL
    write is an `upsert` — so without filtering here a re-import would replace
    `identity_confirmed_by` with whoever ran the import, and the two stores would disagree about
    who confirmed the identity.
    """
    rows = [_row("EQ-101"), _row("EQ-999")]
    part = partition_import_rows(list(enumerate(rows)), existing_ids={"EQ-101"}, allowed_site=None)

    assert _created(part) == ["EQ-999"]
    assert _ids(part["already_present"]) == ["EQ-101"]


def test_reimporting_the_same_file_creates_nothing_the_second_time():
    """Idempotence is what makes 'fix the bad rows and re-post the whole file' safe advice."""
    rows = [_row("EQ-101"), _row("EQ-102")]
    second = partition_import_rows(list(enumerate(rows)), existing_ids={"EQ-101", "EQ-102"}, allowed_site=None)

    assert _created(second) == []
    assert len(second["already_present"]) == 2


# ---------------------------------------------------------------------------
# Tenancy boundary
# ---------------------------------------------------------------------------

def test_rows_for_another_site_are_rejected_not_silently_rescoped():
    """A caller must never be told it imported one site while importing another."""
    rows = [_row("EQ-101", site_id="SITE_001"), _row("EQ-201", site_id="SITE_002")]
    part = partition_import_rows(list(enumerate(rows)), existing_ids=set(), allowed_site="SITE_001")

    assert _created(part) == ["EQ-101"]
    assert _ids(part["site_forbidden"]) == ["EQ-201"]
    assert part["site_forbidden"][0]["site_id"] == "SITE_002"


def test_admin_none_scope_may_import_across_sites():
    rows = [_row("EQ-101", site_id="SITE_001"), _row("EQ-201", site_id="SITE_002")]
    part = partition_import_rows(list(enumerate(rows)), existing_ids=set(), allowed_site=None)

    assert _created(part) == ["EQ-101", "EQ-201"]
    assert part["site_forbidden"] == []


def test_site_check_precedes_existence_check():
    """A cross-site row must be refused even when that asset already exists — otherwise the
    response leaks which asset ids are present in a site the caller cannot read."""
    rows = [_row("EQ-201", site_id="SITE_002")]
    part = partition_import_rows(list(enumerate(rows)), existing_ids={"EQ-201"}, allowed_site="SITE_001")

    assert part["already_present"] == []
    assert _ids(part["site_forbidden"]) == ["EQ-201"]


# ---------------------------------------------------------------------------
# Duplicates within one payload
# ---------------------------------------------------------------------------

def test_duplicate_ids_in_one_payload_keep_the_first_and_report_the_rest():
    """Usually means the export was joined wrong — reporting it beats silently collapsing."""
    rows = [_row("EQ-101", tag="TAG-A"), _row("EQ-101", tag="TAG-B"), _row("EQ-102")]
    part = partition_import_rows(list(enumerate(rows)), existing_ids=set(), allowed_site=None)

    assert _created(part) == ["EQ-101", "EQ-102"]
    assert part["duplicate_in_payload"] == [{"row": 1, "asset_id": "EQ-101"}]


def test_duplicate_report_carries_the_row_index():
    """Row index is the only way an operator finds the offending line in a 5,000-row export."""
    rows = [_row("EQ-101"), _row("EQ-102"), _row("EQ-103"), _row("EQ-102")]
    part = partition_import_rows(list(enumerate(rows)), existing_ids=set(), allowed_site=None)

    assert part["duplicate_in_payload"] == [{"row": 3, "asset_id": "EQ-102"}]


# ---------------------------------------------------------------------------
# Rows without an asset_id
# ---------------------------------------------------------------------------

def test_rows_without_asset_id_are_always_creatable():
    """An id is generated at write time, so such a row cannot collide with anything."""
    rows = [_row(None), _row(None), _row(None), _row(None)]
    for row, tag in zip(rows, ("P-1", "P-2", "P-3", "P-1"), strict=True):
        row.tag_number = tag
    part = partition_import_rows(list(enumerate(rows)), existing_ids={"EQ-101"}, allowed_site=None)

    assert len(part["to_create"]) == 3
    assert part["duplicate_in_payload"] == [{"row": 3, "asset_id": "P-1"}]  # one tag on two rows made two machines
    assert part["already_present"] == []


def test_missing_asset_id_still_obeys_the_site_boundary():
    rows = [_row(None, site_id="SITE_002")]
    part = partition_import_rows(list(enumerate(rows)), existing_ids=set(), allowed_site="SITE_001")

    assert part["to_create"] == []
    assert len(part["site_forbidden"]) == 1


# ---------------------------------------------------------------------------
# Accounting and edges
# ---------------------------------------------------------------------------

def test_every_row_lands_in_exactly_one_bucket():
    """Accounting has to close, or the response under-reports what happened to a row."""
    rows = [
        _row("EQ-101"),                      # create
        _row("EQ-102"),                      # already present
        _row("EQ-101"),                      # duplicate
        _row("EQ-201", site_id="SITE_002"),  # forbidden
        _row(None),                          # create, generated id
    ]
    part = partition_import_rows(list(enumerate(rows)), existing_ids={"EQ-102"}, allowed_site="SITE_001")

    total = (len(part["to_create"]) + len(part["already_present"])
             + len(part["duplicate_in_payload"]) + len(part["site_forbidden"]))
    assert total == len(rows)


def test_empty_payload_partitions_cleanly():
    part = partition_import_rows([], existing_ids=set(), allowed_site=None)

    assert part == {"to_create": [], "already_present": [],
                    "duplicate_in_payload": [], "site_forbidden": []}


def test_row_indexes_are_positions_in_the_submitted_payload():
    """Indexes must survive filtering — they point at the caller's file, not a filtered subset."""
    rows = [_row("EQ-101"), _row("EQ-102"), _row("EQ-103")]
    part = partition_import_rows(list(enumerate(rows)), existing_ids={"EQ-101", "EQ-102"}, allowed_site=None)

    assert [i for i, _ in part["to_create"]] == [2]
    assert [e["row"] for e in part["already_present"]] == [0, 1]


# ---------------------------------------------------------------------------
# Model contract
# ---------------------------------------------------------------------------

def test_import_row_has_no_confirmed_by_field():
    """The confirming authority comes from the verified token. A per-row field would let a
    caller attribute a 5,000-asset import to someone else."""
    assert "confirmed_by_user_id" not in AssetImportRow.model_fields


def test_criticality_is_constrained():
    with pytest.raises(ValueError):
        _row("EQ-101").model_copy(update={"criticality": "kind-of-important"}).model_validate(
            {**_row("EQ-101").model_dump(), "criticality": "kind-of-important"}
        )


def test_bulk_payload_rejects_empty_and_oversized():
    with pytest.raises(ValueError):
        AssetBulkImport(assets=[])
    with pytest.raises(ValueError):
        AssetBulkImport(assets=[_row(f"EQ-{i}") for i in range(5001)])


# ---------------------------------------------------------------------------
# A plant's own list: any order, odd tags, rows that are no asset
# ---------------------------------------------------------------------------

class Graph:
    """The asset nodes and their parent links, as Neo4j keeps them."""

    def __init__(self, nodes=None):
        self.nodes, self.parents = dict(nodes or {}), {}

    async def existing_assets(self, ids):
        return {i: self.nodes[i] for i in ids if i in self.nodes}

    async def create_asset_node(self, data):
        assert "parent_asset_id" not in data
        self.nodes.setdefault(data["asset_id"], data["site_id"])

    async def link_parent(self, parent, child):
        assert parent in self.nodes and child in self.nodes
        self.parents[child] = parent


async def _send(db, graph, rows, monkeypatch, user=None):
    class Es:
        async def index(self, **_k):
            pass

    monkeypatch.setattr(assets, "GraphService", lambda _driver: graph)
    body = AssetBulkImport(assets=rows)
    return await assets.bulk_import_assets(body, None, db, Es(), user or {"user_id": "U-1", "role": "admin"})


def _raw(tag, **more):
    return {"asset_id": tag, "tag_number": tag, "name": "Pump", "equipment_class": "pump", "criticality": "critical",
            "site_id": "SITE_001", "facility_id": "F1", **more}


@pytest.fixture
def register():
    return Tables(assets=[], asset_alias_map=[], audit_log=[])


@pytest.mark.parametrize("seed", range(25))
async def test_every_row_of_a_shuffled_list_is_stored_or_reported(register, monkeypatch, seed):
    """Sorted by tag, a list has the pumps before their train: 50 of 60 were lost, and sent again it said "already there"."""
    rng, graph = random.Random(seed), Graph()
    tags = [f"P-{n}" for n in range(30)] + ["10LAC10 AP001", "P-101/A", "P-101#B", "=1LAB10+AP001", "पंप-101", "मोटर-101"]
    rows = [_raw(t, **({"parent_asset_id": rng.choice([*tags, "NOT-THERE"])} if rng.random() < 0.7 else {})) for t in tags]
    bad = [{}, "P-9", None, _raw("P-900", criticality="very"), _raw("P-901", name=None), _raw("///"), 7]
    rows += bad
    rng.shuffle(rows)

    first = await _send(register, graph, rows, monkeypatch)
    again = await _send(register, graph, rows, monkeypatch)

    assert (first["created"], len(first["failed"])) == (len(tags), len(bad))
    assert all(f["error"] and f["row"] == rows.index(rows[f["row"]]) for f in first["failed"])
    assert (again["created"], len(again["already_present"]), len(again["failed"])) == (0, len(tags), len(bad))
    stored = {r["asset_id"]: r for r in register.tables["assets"]}
    names = {t: t for t in stored} | {a["alias"]: a["canonical_asset_id"] for a in register.tables["asset_alias_map"]}
    assert set(stored) == set(graph.nodes) and len(stored) == len(tags)
    assert all(re.fullmatch(ASSET_TAG_PATTERN, i) for i in stored)
    missing = {rows[m["row"]]["asset_id"] for m in first["parents_missing"]}
    for row in rows:
        if isinstance(row, dict) and row.get("asset_id") in tags:
            own = names[row["asset_id"]]  # the plant's spelling still finds it
            parent = row.get("parent_asset_id")
            if parent and row["asset_id"] not in missing:
                assert graph.parents[own] == stored[own]["parent_asset_id"] == names[parent]
            else:
                assert own not in graph.parents and parent in (None, "NOT-THERE", row["asset_id"])


async def test_what_a_failed_import_left_half_stored_is_finished_by_the_next(register, monkeypatch):
    graph = Graph({"P-1": "SITE_001"})  # in the graph, not in the table: its page opened and its events were refused

    out = await _send(register, graph, [_raw("P-1")], monkeypatch)

    assert out["created_asset_ids"] == ["P-1"] and [r["asset_id"] for r in register.tables["assets"]] == ["P-1"]


async def test_a_parent_registered_later_is_linked_when_the_list_is_sent_again(register, monkeypatch):
    graph, pump = Graph(), _raw("P-1", parent_asset_id="TRAIN 1")
    first = await _send(register, graph, [pump], monkeypatch)
    await _send(register, graph, [_raw("TRAIN 1")], monkeypatch)
    await _send(register, graph, [pump], monkeypatch)

    assert first["parents_missing"] == [{"row": 0, "asset_id": "P-1", "parent_asset_id": "TRAIN 1"}]
    assert graph.parents == {"P-1": "TRAIN_1"}


async def test_the_same_tag_at_another_plant_is_not_called_already_registered(register, monkeypatch):
    graph = Graph()
    await _send(register, graph, [_raw("P-101")], monkeypatch)
    out = await _send(register, graph, [_raw("P-101", site_id="SITE_002")], monkeypatch)

    assert out["already_present"] == [] and "another plant" in out["failed"][0]["error"]


async def test_the_tag_beside_a_plants_own_number_finds_the_asset_and_twins_are_named(register, monkeypatch):
    out = await _send(register, Graph(), [_raw("10004532", tag_number="X-H1", Weight="4 t"), _raw("XH01"), _raw("P-10-1"), _raw("P-101")], monkeypatch)

    assert [(a["alias"], a["canonical_asset_id"], a["confirmed"]) for a in register.tables["asset_alias_map"]] == [("X-H1", "10004532", True)]
    assert {r["asset_id"]: r["like"] for r in out["looks_like"]} == {"10004532": ["XH01"], "XH01": ["10004532"]}
    assert out["columns_not_used"] == ["Weight"]


async def test_dropping_signs_never_makes_an_id_of_another_group(register, monkeypatch):
    with pytest.raises(HTTPException):
        await _send(register, Graph(), [_raw("=PUB-X1")], monkeypatch)


async def test_no_id_is_no_machine_and_a_list_sent_twice_at_once_is_stored_once(register, monkeypatch):
    graph = Graph()
    rows = [_raw(t, tag_number=f"P-{i}", parent_asset_id="") for i, t in enumerate(("N/A", "TBD", "", "#N/A", "-", 4711))] + [_raw("N/A"), _raw("not known")]
    first, second = await _send(register, graph, rows, monkeypatch), await _send(register, graph, rows, monkeypatch)

    assert (first["created"], [f["row"] for f in first["failed"]], first["parents_missing"]) == (6, [6, 7], [])
    assert second["created"] == 0 and {a["tag_number"] for a in register.tables["assets"]} == {f"P-{i}" for i in range(6)}
    assert not {"N_A", "TBD"} & set(graph.nodes)

    async def none_yet(*_a):  # the other list was stored after this one looked
        return {}
    monkeypatch.setattr(assets.asset_register, "by_tag", none_yet)
    real, looks = assets.asset_register.standing, []

    async def standing(graph, db, wanted):
        looks.append(wanted)
        return ({}, {}) if len(looks) == 1 else await real(graph, db, wanted)
    monkeypatch.setattr(assets.asset_register, "standing", standing)
    third = await _send(register, graph, rows[:1], monkeypatch)
    assert third["failed"] == [] and len(register.tables["assets"]) == 6


async def test_a_parent_is_the_machine_of_the_childs_own_plant(register, monkeypatch):
    graph = Graph()
    await _send(register, graph, [_raw("B-9", tag_number="U-1", site_id="SITE_002")], monkeypatch)
    out = await _send(register, graph, [_raw("A-9", tag_number="U-1"), _raw("P-1", parent_asset_id="U-1")], monkeypatch)
    assert graph.parents == {"P-1": "A-9"} and out["parents_missing"] == []
    out = await _send(register, graph, [_raw("P-2", parent_asset_id="B-9")], monkeypatch)
    assert graph.parents == {"P-1": "A-9"} and len(out["parents_missing"]) == 1
