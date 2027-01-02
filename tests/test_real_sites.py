"""Service-free: real plants' public records. Names of any style are read, a document links only to its own
plant, answers never mix a real plant with an invented one, and the loader refuses a row it cannot vouch for."""

import csv
import hashlib
import json
import sys
import time
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from api.services import search_service, tenant
from api.services.llm import LLMService, query_asset_tags
from api.services.ner import NERService
from api.services.search_service import SearchService
from api.services.tags import names_in, shaped_tags
from scripts import load_real_site as loader
from workflows import document_pipeline as pipeline

# Names from the four plants in docs/real-data.md: 7 of them used to be missed and 6 cut short.
REAL_TAGS = [
    "P-5A", "H-P3D", "81-HE-101", "P-V39", "SV-4", "Z-89-V3", "50-PA-101", "25-PA-102B", "SV-22-108D", "HA-23-0012A",
    "23-PT-92504", "31-ESDV-3104", "HE-301", "FSL-2240A", "DEMO-P-1101A", "SEP-101",
]
REGISTER = [
    {"alias": "P-5A", "canonical_asset_id": "PUB-CINIZA-P-5A"}, {"alias": "P-101", "canonical_asset_id": "EQ-101"},
    {"alias": "the east charge pump", "canonical_asset_id": "PUB-CINIZA-P-5A"},
    {"alias": "PUB-CINIZA-P-5A", "canonical_asset_id": "PUB-CINIZA-P-5A"}, {"alias": "EQ-101", "canonical_asset_id": "EQ-101"},
]


# --- names -------------------------------------------------------------------------------------


@pytest.mark.parametrize("tag", REAL_TAGS)
def test_a_real_tag_is_read_whole(tag):
    assert [t for t, _ in shaped_tags(f"Isolate {tag}, then drain ({tag}).")] == [tag, tag]


@pytest.mark.parametrize("tag", ["GTG4", "20HA101", "81TC4293"])
def test_a_question_may_write_a_tag_without_a_dash(tag):
    assert query_asset_tags(f"What is the trip limit for {tag}?") == {tag}


def test_what_is_not_equipment_is_not_read_as_a_tag():
    text = "CO2 H2S SS316 ISO9001 API 610 OISD-117 SIL-2 ZONE-1 JAN-2025 12-MAR-26 SCH40 A106 UTF-8 CDU-WEEK-1"
    assert [t for t, _ in shaped_tags(text, joined=True)] == []


@pytest.mark.parametrize("text, tag", [("SOP-HE-301-04", "HE-301"), ("DS-P-1101A", "P-1101A"), ("P-101-related", "P-101")])
def test_a_tag_inside_a_document_number_is_still_the_tag(text, tag):
    assert [t for t, _ in shaped_tags(text)] == [tag]


def test_the_register_finds_a_name_the_model_never_saw():
    """The model reads the first 2,000 characters; a pump first named on page 9 was never linked."""
    names = {"P-5A": "PUB-CINIZA-P-5A", "GTG4": "PUB-NEYVELI-GTG4", "A": "X"}
    text = "Summary. " * 900 + "The seal on p-5a failed again, as on GTG4."
    found = NERService().registered_tags(text, names, [])
    assert [(e["text"], text[e["start"]:e["end"]]) for e in found] == [("P-5A", "p-5a"), ("GTG4", "GTG4")]
    already = [{"entity_type": "ASSET_TAG", "text": "P-5A pump", "confidence": 0.9}]
    assert [e["text"] for e in NERService().registered_tags(text, names, already)] == ["GTG4"]


def test_a_file_of_dashes_does_not_stall_the_reader():
    """One 16,000 character word took 1.5 seconds, and four times that at twice the length."""
    started = time.perf_counter()
    assert list(names_in("a" + "-a" * 200_000 + "-1", {"P-101": "x"})) == []
    assert time.perf_counter() - started < 2


def test_a_shorter_registered_name_is_not_found_inside_a_longer_tag():
    assert list(names_in("81-HE-101 and P-5AB", {"HE-101", "P-5A"})) == []


def test_a_registered_name_with_no_tag_shape_still_reaches_the_safety_gate():
    question = "What is the maximum pressure of the east charge pump?"
    assert LLMService.classify_query_category(question, REGISTER) is not None
    assert query_asset_tags(question, REGISTER) == {"PUB-CINIZA-P-5A"}


# --- one plant's document, one plant's equipment -------------------------------------------------


class Db:
    def __init__(self, **tables):
        self.tables = tables

    def table(self, name):
        rows = self.tables.get(name, [])
        query = SimpleNamespace(rows=rows)
        for same in ("select", "eq", "order", "limit", "in_", "gte", "insert", "update", "upsert"):
            setattr(query, same, lambda *a, **k: query)

        def cut(start, end):
            query.rows = rows[start:end + 1]
            return query

        query.range = cut
        query.execute = lambda: SimpleNamespace(data=query.rows)
        return query


async def _links(monkeypatch, *, tags, asset_id, named, assets, aliases=()):
    made, held = [], []

    class Graph:
        def __init__(self, driver):
            pass

        async def merge_document_node(self, *a, **k):
            return None

        async def create_knowledge_edge(self, **kw):
            made.append(kw["source_id"])
            return {"edge_id": "e", "written": True}

    async def quarantine(db, row, *a):
        held.append(row)
        return True

    db = Db(documents=[{"document_id": "D", "document_type": "procedure", "access_tags": tags}], assets=assets,
            asset_alias_map=[{"alias": a, "canonical_asset_id": c} for a, c in aliases])
    monkeypatch.setattr(pipeline, "_get_db", lambda: db)
    monkeypatch.setattr(pipeline, "_get_neo4j_driver", lambda: None)
    monkeypatch.setattr(pipeline, "_quarantine_once", quarantine)
    monkeypatch.setattr("api.services.graph.GraphService", Graph)
    entities = [{"text": t, "entity_type": "ASSET_TAG", "confidence": 0.9} for t in named]
    await pipeline.link_to_graph("D", entities, asset_id, 4, "job-1")
    return sorted(set(made)), held


ASSETS = [{"asset_id": "P-1", "site_id": "SITE_001"}, {"asset_id": "P-2", "site_id": "SITE_002"}, {"asset_id": "P-3", "site_id": None},
          {"asset_id": "PUB-CINIZA-P-5A", "site_id": "SITE_PUB_CINIZA"}]


@pytest.mark.parametrize("tags, asset_id, linked", [
    ({"site_id": "SITE_001"}, None, ["P-1", "P-3"]),  # an asset whose site is not known proves nothing
    ({}, None, ["P-1", "P-2", "P-3"]),                # nor does a document with none
    ({}, "P-1", ["P-1", "P-3"]),                      # the equipment it was filed for says which plant it is
    ({"site_id": "SITE_002"}, "P-1", ["P-1", "P-3"]),
])
async def test_a_document_links_only_to_equipment_of_its_own_site(monkeypatch, tags, asset_id, linked):
    made, held = await _links(monkeypatch, tags=tags, asset_id=asset_id, named=["P-1", "P-2", "P-3"], assets=ASSETS)
    assert made == linked and held == []


async def test_a_public_record_links_to_its_own_plant_and_asks_nobody_to_review(monkeypatch):
    made, held = await _links(
        monkeypatch, tags={"site_id": "SITE_PUB_CINIZA"}, asset_id="PUB-CINIZA-P-5A", named=["P-5A", "P-1", "E-77"],
        assets=ASSETS, aliases=[("P-5A", "PUB-CINIZA-P-5A")],
    )
    assert made == ["PUB-CINIZA-P-5A"] and held == []


async def test_a_tag_of_two_plants_means_the_documents_own_one(monkeypatch):
    """The plant that registered P-101 first had the name, and the other plant's documents linked to nothing."""
    twins = [{"asset_id": "A-1", "site_id": "SITE_A", "tag_number": "P-101"}, {"asset_id": "B-1", "site_id": "SITE_B", "tag_number": "P-101"},
             {"asset_id": "B-2", "site_id": "SITE_B", "tag_number": "P-7"}, {"asset_id": "B-3", "site_id": "SITE_B", "tag_number": "P-7"}]
    for site, own in (("SITE_A", "A-1"), ("SITE_B", "B-1")):
        made, _ = await _links(monkeypatch, tags={"site_id": site}, asset_id=None, named=["P-101"], assets=twins, aliases=[("P-101", "A-1")])
        assert made == [own]
    names, _ = await pipeline._register(Db(assets=twins), None, "SITE_B")
    assert names["P-7"] is None and names["B-2"] == "B-2"
    # The first of the two holds the name in the register, and a limit for the other one was stored on it.
    first = [("P-7", "B-2")]
    assert await _links(monkeypatch, tags={"site_id": "SITE_B"}, asset_id=None, named=["P-7"], assets=twins, aliases=first) == ([], [])
    for filed_for, meant in ((["B-3"], "B-3"), (["B-2", "B-3"], None), (["A-1"], None)):  # the one the document was filed for
        names, _ = await pipeline._register(Db(assets=twins, asset_alias_map=[{"alias": "P-7", "canonical_asset_id": "B-2"}]), None, "SITE_B", filed_for)
        assert names.get("P-7") == meant


async def test_the_register_is_read_past_one_page(monkeypatch):
    many = [{"asset_id": f"P-{i}", "site_id": "SITE_001"} for i in range(2500)]
    names, sites = await pipeline._register(Db(assets=many), None)
    assert names["P-2499"] == "P-2499" and len(sites) == 2500
    monkeypatch.setattr(search_service, "_alias_cache", (float("-inf"), []))
    svc = SearchService(None, None, None, None, db=Db(assets=many))
    assert len(await svc.confirmed_aliases()) == 2500


async def test_a_question_about_a_tag_of_two_plants_means_the_askers_own(monkeypatch):
    monkeypatch.setattr(search_service, "_alias_cache", (float("-inf"), []))
    twins = [{"asset_id": "A-1", "site_id": "SITE_A", "tag_number": "P-101"}, {"asset_id": "B-1", "site_id": "SITE_B", "tag_number": "P-101"}]
    db = Db(assets=twins, asset_alias_map=[{"alias": "P-101", "canonical_asset_id": "A-1", "confirmed": True}])
    for site, meant in (("SITE_A", "A-1"), ("SITE_B", "B-1"), (None, "A-1")):
        aliases = await SearchService(None, None, None, None, db=db, site_id=site).confirmed_aliases()
        assert search_service.expand_query_aliases("max pressure of p-101", aliases) == f"max pressure of p-101 {meant}"


async def test_a_question_about_a_tag_of_two_machines_of_one_plant_means_neither(monkeypatch):
    """The first one registered holds the name, and its limit was the answer for the second."""
    twins = [{"asset_id": f"B-{i}", "site_id": "SITE_B", "tag_number": "FEED PUMP"} for i in (1, 2)]
    db = Db(assets=twins, asset_alias_map=[{"alias": "FEED PUMP", "canonical_asset_id": "B-1", "confirmed": True}])
    for site in ("SITE_B", None):
        monkeypatch.setattr(search_service, "_alias_cache", (float("-inf"), []))
        aliases = await SearchService(None, None, None, None, db=db, site_id=site).confirmed_aliases()
        assert search_service.expand_query_aliases("max pressure of feed pump", aliases) == "max pressure of feed pump"


# --- answers use one group -----------------------------------------------------------------------


class Store:
    include_demo = True

    def __init__(self, own=0.5, public=0.9):
        self.scores, self.asked = {False: own, True: public}, []

    async def search(self, *a, public=False, **k):
        self.asked.append(public)
        doc = "DOC-PUB" if public else "DOC-OWN"
        return [{"document_id": doc, "score": self.scores[bool(public)], "payload": {"document_id": doc, "text": doc}}]


async def _answer_sources(query, register, *, own=0.5, public=0.9, one_group=True, asset_id=None):
    async def embed(*a, **k):
        return [0.0]

    async def aliases():
        return register

    async def knowledge(*a, **k):
        return []

    vector, engine = Store(own, public), Store(own, public)
    svc = SearchService(SimpleNamespace(get_asset_knowledge_at=knowledge), vector, engine, SimpleNamespace(embed=embed))
    svc.confirmed_aliases = aliases
    hits = await svc.hybrid_search(query, "docs", asset_id, 5, False, None, 6, one_group=one_group)
    return {h.document_id for h in hits}, vector.asked


@pytest.mark.parametrize("query, scores, expected", [
    ("Why did P-5A leak?", {"own": 0.9, "public": 0.1}, {"DOC-PUB"}),   # the named pump decides, not the score
    ("Why did P-101 leak?", {"own": 0.1, "public": 0.9}, {"DOC-OWN"}),
    ("Why do seals leak?", {"own": 0.4, "public": 0.8}, {"DOC-PUB"}),   # nothing named: the closest passage does
    ("Why do seals leak?", {"own": 0.8, "public": 0.4}, {"DOC-OWN"}),
])
async def test_an_answer_never_mixes_a_real_plant_with_an_invented_one(query, scores, expected):
    assert (await _answer_sources(query, REGISTER, **scores))[0] == expected


async def test_nothing_extra_is_searched_until_a_public_record_is_loaded():
    register = [r for r in REGISTER if "PUB" not in r["canonical_asset_id"]]
    assert await _answer_sources("Why do seals leak?", register) == ({"DOC-OWN"}, [False])


async def test_a_search_scoped_to_one_machine_uses_its_own_group():
    assert (await _answer_sources("seal", REGISTER, asset_id="PUB-CINIZA-P-5A", one_group=False))[1] == [True]
    assert (await _answer_sources("seal", REGISTER, asset_id="EQ-101", one_group=False))[1] == [False]


@pytest.mark.parametrize("asset_id, public, stores", [
    ("PUB-CINIZA-P-5A", False, ["docs_public"]),  # an investigation passes only the asset
    ("EQ-101", None, ["docs", "docs_demo"]),
    (None, False, ["docs", "docs_demo"]),
    (None, True, ["docs_public"]),
    (None, None, ["docs", "docs_demo", "docs_public"]),
])
async def test_each_store_is_picked_by_the_asset_first(monkeypatch, asset_id, public, stores):
    from api.services.search_engine import SearchEngineService
    from api.services.vector_store import VectorStoreService

    settings = SimpleNamespace(QDRANT_COLLECTION_DOCUMENTS="docs", ELASTICSEARCH_INDEX_DOCUMENTS="docs", ELASTICSEARCH_INDEX_ASSETS="docs")
    asked, indices = [], []

    async def one(self, collection, *a, **k):
        asked.append(collection)
        return []

    async def es(index, **k):
        indices.append(index)
        return {"hits": {"hits": []}}

    monkeypatch.setattr(VectorStoreService, "_search_one", one)
    await VectorStoreService(None, settings, include_demo=True).search("docs", [0.0], asset_id=asset_id, public=public)
    await SearchEngineService(SimpleNamespace(search=es), settings, include_demo=True).search("q", asset_id=asset_id, public=public)
    assert asked == stores and sorted(set(indices[0].split(","))) == stores
    await VectorStoreService(None, settings, include_demo=False).search("docs", [0.0], public=True)
    assert asked[-1] == "docs"  # an account that may not read them never reaches them


# --- nobody writes to a public record --------------------------------------------------------------


@pytest.mark.parametrize("role", ["admin", "engineer", "demo"])
def test_no_role_writes_to_a_public_record(role):
    user = {"user_id": "u", "role": role, "site_id": "SITE_DEMO"}
    for guard, value in ((tenant.guard_asset, "PUB-CINIZA-P-5A"), (tenant.guard_site, "SITE_PUB_CINIZA"),
                         (tenant.guard_document, {"access_tags": {"site_id": "SITE_PUB_CINIZA"}})):
        with pytest.raises(HTTPException) as refused:
            guard(user, value)
        assert refused.value.status_code == 403
    assert tenant.takes_real_tag(user, "P-5A", "PUB-CINIZA-P-5A")  # nor through the plant's own name for it


@pytest.mark.parametrize("role", ["admin", "engineer", "demo"])
async def test_no_role_acts_on_a_stored_public_record(role):
    user = {"user_id": "u", "role": role}
    db = Db(documents=[{"document_id": "D1", "access_tags": {"site_id": "SITE_PUB_CINIZA"}}])
    with pytest.raises(HTTPException) as refused:
        await tenant.guard_row(db, user, "documents", "D1")
    assert refused.value.detail == tenant.PUBLIC_DENIED
    if role != "demo":  # a held scan may be released, or the record could never finish loading
        await tenant.guard_row(db, user, "documents", "D1", public_ok=True)


def test_a_public_record_is_hidden_with_the_showcase_and_feeds_no_statistics(monkeypatch):
    monkeypatch.setattr(tenant, "VISIBLE_TO_ALL", False)
    engineer = {"role": "engineer", "site_id": "SITE_001"}
    assert not tenant.on_visible_site(engineer, "SITE_PUB_CINIZA", "SITE_001")
    assert not tenant.feeds_statistics({"role": "admin"}, "PUB-CINIZA-P-5A")
    assert tenant.audit_marker("PUB-CINIZA-P-5A") == {"tenant": "public"}
    monkeypatch.setattr(tenant, "VISIBLE_TO_ALL", True)
    assert tenant.on_visible_site(engineer, "SITE_PUB_CINIZA", "SITE_001")
    assert not tenant.on_visible_site(engineer, "SITE_002", "SITE_001")


# --- the loader --------------------------------------------------------------------------------------

REPORT = b"Final report. The seal of P-5A leaked.\n"


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "files").mkdir()
    (tmp_path / "files" / "report.txt").write_bytes(REPORT)
    (tmp_path / "site.json").write_text(json.dumps({"site_id": "SITE_PUB_CINIZA"}))
    seen = {"source_file": "report.txt", "page": "1"}
    pump = {"tag_number": "P-5A", "name": "Charge pump, electric", "equipment_class": "pump", "criticality": "critical", "facility_id": "ALKY", **seen}
    order = {"asset_id": "PUB-CINIZA-P-5A", "failure_code": "SEAL-FAIL", "description": "Seal leaking", **seen}
    tables = {
        "documents": [{"file": "report.txt", "title": "Final report", "document_type": "incident_report", "authority_level": "2",
                       "occurred_at": "2005-10-01", "asset_id": "PUB-CINIZA-P-5A", "publisher": "CSB", "source_url": "https://example.org/r",
                       "licence": "Public domain", "sha256": hashlib.sha256(REPORT).hexdigest()}],
        "assets": [{"asset_id": "PUB-CINIZA-P-5A", "parent_asset_id": "PUB-CINIZA-ALKY", **pump},
                   {"asset_id": "PUB-CINIZA-ALKY", "parent_asset_id": "", **pump, "tag_number": "ALKY-1", "name": "Alkylation unit"}],
        "names": [{"alias": "the east charge pump", "asset_id": "PUB-CINIZA-P-5A", **seen}],
        "events": [{"event_id": f"PUB-CINIZA-{n}", "work_order_id": n, "occurred_at": day, **order}
                   for n, day in (("WO-3", "2004-04-01"), ("WO-1", "2003-05-01"), ("WO-2", "2004-02-20"))],
        "clauses": [{"concept_id": "OSHA-119-J", "framework": "OSHA_1910_119", "clause_id": "j", "requirement_text": "Keep written procedures.",
                     "requires_document_type": "procedure|oem_manual", "authority_level": "1", "source_url": "https://example.org/c"}],
    }
    for name, rows in tables.items():
        with (tmp_path / f"{name}.csv").open("w", newline="") as f:
            out = csv.DictWriter(f, fieldnames=list(rows[0]))
            out.writeheader()
            out.writerows(rows)
    return tmp_path


def test_a_complete_site_passes_and_keeps_its_real_dates(folder):
    site = loader.read(folder)
    assert loader.problems(site) == []
    assert [a["asset_id"] for a in loader.asset_rows(site)] == ["PUB-CINIZA-ALKY", "PUB-CINIZA-P-5A"]  # parents first
    events = loader.event_rows(site)
    assert [(e["occurred_at"][:10], e["event_subtype"]) for e in events] == [
        ("2003-05-01", None), ("2004-02-20", None), ("2004-04-01", "recurring")]
    assert events[0]["payload"]["source"] == "report.txt, page 1"
    assert {a["alias"] for a in loader.alias_rows(site)} == {"P-5A", "ALKY-1", "the east charge pump"}
    [clause] = loader.clause_rows(site)
    assert clause["applies_to_sites"] == ["SITE_PUB_CINIZA"] and clause["requires_document_type"] == ["procedure", "oem_manual"]
    for row in [*loader.asset_rows(site), *events]:
        assert tenant.asset_group(row["asset_id"]) == "public" and tenant.site_group(row["site_id"]) == "public"


@pytest.mark.parametrize("table, column, value, says", [
    ("events", "page", "", "no page"),
    ("events", "source_file", "other.pdf", "is not in documents.csv"),
    ("events", "occurred_at", "2003", "date"),
    ("events", "occurred_at", "2999-01-01", "in the future"),
    ("events", "asset_id", "PUB-CINIZA-P-9", "is not in assets.csv"),
    ("events", "event_id", "WO-1", "does not start with PUB-CINIZA-"),
    ("assets", "criticality", "high", "criticality"),
    ("documents", "licence", "", "no licence"),
    ("documents", "sha256", "0" * 64, "checksum"),
    ("documents", "document_type", "inspection", "not a document type"),
    ("documents", "file", "../site.json", "is missing"),
    ("documents", "source_url", "javascript:alert(1)", "not a web address"),
])
def test_the_loader_refuses_a_row_it_cannot_vouch_for(folder, table, column, value, says):
    site = loader.read(folder)
    getattr(site, table)[0][column] = value
    assert any(says in line for line in loader.problems(site)), loader.problems(site)


def test_the_loader_reports_a_name_another_plant_holds(folder):
    db = Db(asset_alias_map=[{"alias": "p-5a", "canonical_asset_id": "EQ-101"}], documents=[])
    assert loader.clashes(db, loader.read(folder)) == ["the name p-5a already belongs to EQ-101"]


@pytest.mark.parametrize("job, starts", [([], True), ([{"job_id": "j", "pipeline_stage": "failed"}], True),
                                         ([{"job_id": "j", "pipeline_stage": "complete"}], False)])
def test_a_document_is_filed_with_its_source_and_read_once(folder, job, starts):
    written = []

    class Table:
        def __init__(self, name):
            self.name, self.found = name, job if name == "extraction_jobs" else []

        def upsert(self, rows, **k):
            written.append((self.name, rows, k))
            return self

        def insert(self, row):
            written.append((self.name, row, {}))
            self.found = [{"job_id": "new"}]
            return self

        def __getattr__(self, name):
            return (lambda: SimpleNamespace(data=self.found)) if name == "execute" else (lambda *a, **k: self)

    stored = []
    db = SimpleNamespace(table=Table, vault=SimpleNamespace(upload=lambda path, data, options: stored.append((path, data))))
    site = loader.read(folder)
    run = loader.file_document(db, SimpleNamespace(S3_VAULT_HOST="vault.s3.example"), site, site.documents[0])
    assert (run is not None) == starts and stored[0][1] == REPORT
    [row] = written[0][1]
    assert written[0][2]["ignore_duplicates"] and row["occurred_at"].startswith("2005-10-01")
    assert row["access_tags"]["source"]["licence"] == "Public domain" and tenant.document_group(row) == "public"


def test_the_loader_writes_nothing_without_both_the_flag_and_the_confirmation(folder, monkeypatch, capsys):
    def never(*a, **k):
        raise AssertionError("it wrote")

    monkeypatch.setattr(loader, "ROOT", folder.parent)
    monkeypatch.setattr(loader, "connect", lambda: Db())
    for write in ("init_stores", "insert_rows", "file_document", "write_graph", "start_pipelines"):
        monkeypatch.setattr(loader, write, never)
    monkeypatch.delenv("REAL_SITE_CONFIRM", raising=False)
    monkeypatch.setattr("sys.argv", ["x", folder.name])
    loader.main()
    assert "nothing was written" in capsys.readouterr().out
    monkeypatch.setattr("sys.argv", ["x", folder.name, "--apply"])
    with pytest.raises(SystemExit, match="REAL_SITE_CONFIRM=SITE_PUB_CINIZA"):
        loader.main()


# --- repeats are counted from the failure's own date ---------------------------------------------------


async def test_the_failure_history_of_a_brief_ends_at_the_failure():
    from api.services.brief_engine import BriefEngine

    asked = []

    class Query:
        def __getattr__(self, name):
            return lambda *a, **k: (asked.append((name, *a)), self)[1]

        def execute(self):
            return SimpleNamespace(data=[])

    engine = object.__new__(BriefEngine)
    engine.db = SimpleNamespace(table=lambda _n: Query())
    await engine._get_failure_timeline("P-1", datetime(2004, 4, 8, tzinfo=UTC).isoformat(), "SEAL-FAIL")
    assert ("gte", "occurred_at", "2004-01-09T00:00:00+00:00") in asked
    assert ("lte", "occurred_at", "2004-04-08T00:00:00+00:00") in asked


async def test_a_repeat_is_counted_in_the_90_days_before_the_failure_itself(monkeypatch):
    """Counted back from today, a work order filed late or an old history never repeated."""
    from api.models.event import WorkOrderEvent
    from api.routers import events

    rows = [{"occurred_at": at, "payload": {"work_order_id": wo, "failure_code": "SEAL-FAIL"}} for at, wo in (
        ("2003-12-15", "WO-1"), ("2004-02-20", "WO-2"), ("2004-05-01", "WO-3"))]  # too old, counts, later

    class Query:
        def __init__(self):
            self.rows = rows

        def gte(self, _c, value):
            self.rows = [r for r in self.rows if r["occurred_at"] >= value[:10]]
            return self

        def lte(self, _c, value):
            self.rows = [r for r in self.rows if r["occurred_at"] <= value[:10]]
            return self

        def __getattr__(self, name):
            return (lambda: SimpleNamespace(data=self.rows)) if name == "execute" else (lambda *a, **k: self)

    class Stop(Exception):
        pass

    async def store(_db, row):
        raise Stop(row["event_subtype"])

    async def same(value, *a, **k):
        return value

    async def no(*a, **k):
        return False

    monkeypatch.setattr(events, "_canonical_asset", same)
    monkeypatch.setattr(events, "_store_event", store)
    monkeypatch.setattr(events, "EventBusService", lambda *a: SimpleNamespace(is_duplicate=no))
    admin = {"user_id": "u", "role": "admin"}
    db, settings = SimpleNamespace(table=lambda _n: Query()), SimpleNamespace(LATE_ARRIVAL_WINDOW_MINUTES=5)
    counted = []
    count = events._count_recurrences
    monkeypatch.setattr(events, "_count_recurrences", lambda *a: counted.append(count(*a)) or counted[-1])
    for at, expected in (("2004-04-01", "recurring"), ("2003-12-14", None)):
        event = WorkOrderEvent(source_system="CMMS", site_id="SITE_001", work_order_id="WO-9", asset_id="P-1",
                               failure_code="SEAL-FAIL", description="Leak", occurred_at=f"{at}T00:00:00Z")
        with pytest.raises(Stop) as stored:
            await events.ingest_work_order(event, admin, None, db, settings, None, None, None)
        assert stored.value.args == (expected,)
    assert counted[0] == 1


# --- the clauses shown as law --------------------------------------------------------------------------------


def test_seeded_clauses_are_unique_sourced_and_the_ones_the_benchmark_scores():
    sys.path.insert(0, "/app/benchmark")
    from run_compliance_eval import CLAUSES
    from scripts.seed_regulations import REGULATIONS

    assert len({r["concept_id"] for r in REGULATIONS}) == len(REGULATIONS) == 12
    assert not {r["concept_id"] for r in REGULATIONS} & {r.get("replaces") for r in REGULATIONS}
    # OISD-117 is about fire protection at depots; eight machine clauses once carried its number.
    assert {r["framework"] for r in REGULATIONS} == {"PNGRB_2023", "ISO_45001"}
    assert all("PDF page" in r["source"] for r in REGULATIONS if r["framework"] == "PNGRB_2023")
    seeded = {(r["clause_id"], r["applies_to_equipment_class"], *r["requires_document_type"]) for r in REGULATIONS}
    assert seeded == set(CLAUSES)
