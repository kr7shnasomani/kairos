"""Service-free: security-review fixes for documents, ingestion and storage (H5, H6, M11-M13, L9, L10, L12, L6).

No stack, secrets or network: DSQL, Neo4j and Temporal are replaced by in-memory fakes.
"""

import hashlib
import io
from datetime import UTC, datetime
from types import SimpleNamespace
from urllib.parse import urlencode

import fitz
import openpyxl
import pytest
from fastapi import HTTPException, Response
from starlette.datastructures import Headers, UploadFile

from api.routers import documents as docs
from api.services import ocr
from api.services.graph import GraphService
from api.services.pid import PIDService
from api.services.pii import PIIService
from workflows import document_pipeline as pipeline

NOW = datetime(2026, 10, 1, tzinfo=UTC)


# ---------------------------------------------------------------------------
# In-memory fakes
# ---------------------------------------------------------------------------

class FakeQuery:
    def __init__(self, db, table):
        self.db, self.table, self.filters, self.op, self.payload = db, table, [], "select", None

    def __getattr__(self, name):
        if name in {"select", "limit", "order", "in_", "range", "not_", "neq", "gte", "lte"}:
            return lambda *a, **k: self
        raise AttributeError(name)

    def eq(self, column, value):
        self.filters.append((column, value))
        self.db.eq_calls.append((self.table, column, value))
        return self

    def insert(self, row):
        self.op, self.payload = "insert", row
        return self

    def update(self, row):
        self.op, self.payload = "update", row
        return self

    def upsert(self, row, **kwargs):
        self.op, self.payload = "upsert", row
        return self

    def execute(self):
        if self.op in ("insert", "update", "upsert"):
            self.db.writes.append((self.op, self.table, self.payload, list(self.filters)))
            row = dict(self.payload)
            if self.table == "extraction_jobs":
                row["job_id"] = "job-1"
            return SimpleNamespace(data=[row])
        rows = [r for r in self.db.tables.get(self.table, []) if all(r.get(c) == v for c, v in self.filters)]
        return SimpleNamespace(data=rows)


class FakeBucket:
    def __init__(self, db):
        self.db = db

    def upload(self, path, data, options=None):
        self.db.uploads.append((path, options))

    def remove(self, paths):
        self.db.removed.extend(paths)

    def create_signed_url(self, path, expires, options):
        return f"https://files.example/{path}?token=t&{urlencode(options)}"


class FakeDb:
    def __init__(self, **tables):
        self.tables, self.writes, self.eq_calls, self.uploads, self.removed = tables, [], [], [], []
        self.vault = FakeBucket(self)

    def table(self, name):
        return FakeQuery(self, name)

    def inserted(self, table):
        return [p for op, t, p, _ in self.writes if op == "insert" and t == table]

    def updated(self, table):
        return [p for op, t, p, _ in self.writes if op == "update" and t == table]


class FakeTemporal:
    def __init__(self):
        self.started = []

    async def start_workflow(self, *args, **kwargs):
        self.started.append(kwargs["args"][0])


def upload(name="note.txt", data=b"hello", content_type="text/plain"):
    return UploadFile(io.BytesIO(data), size=len(data), filename=name,
                      headers=Headers({"content-type": content_type}))


def user(role, user_id="u-1"):
    return {"user_id": user_id, "role": role, "site_id": "SITE_001"}


async def ingest(db, current_user, **form):
    args = {"asset_id": None, "document_type": "procedure", "source_system": "manual_upload",
            "authority_level": 4, "occurred_at": None, "file": upload()}
    args.update(form)
    temporal = FakeTemporal()
    result = await docs.ingest_document(current_user=current_user, db=db, temporal=temporal, **args)
    return result, temporal


# ---------------------------------------------------------------------------
# M12: storage path inputs
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("name,expected", [
    ("../../other-bucket/secret.pdf", "secret.pdf"),
    ("..\\..\\win\\evil.txt", "evil.txt"),
    ("/abs/path/report.pdf", "report.pdf"),
    ("bulletin scan (1).png", "bulletin_scan__1_.png"),
    ("..", "upload"),
    ("", "upload"),
    (None, "upload"),
    (".hidden", "hidden"),
])
def test_filename_is_reduced_to_a_safe_leaf(name, expected):
    assert docs.safe_filename(name) == expected


async def test_ingest_builds_the_storage_path_from_vetted_parts():
    db = FakeDb()
    result, temporal = await ingest(db, user("admin"), file=upload("../../x/../evil name.txt"))
    path = db.uploads[0][0]
    assert path.startswith("procedure/DOC-") and path.endswith("/evil_name.txt")
    assert ".." not in path and path.count("/") == 2
    assert temporal.started[0]["vault_path"] == path == result["vault_path"]


@pytest.mark.parametrize("doc_type", ["../escape", "free text", "", "OEM_MANUAL"])
async def test_ingest_rejects_a_document_type_outside_the_fixed_list(doc_type):
    db = FakeDb()
    with pytest.raises(HTTPException) as exc:
        await ingest(db, user("admin"), document_type=doc_type)
    assert exc.value.status_code == 422
    assert db.uploads == []


# ---------------------------------------------------------------------------
# H5: authority, asset, occurred_at
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("role", ["engineer", "operator", "field_worker"])
async def test_a_non_designated_role_is_capped_to_level_four_and_it_is_disclosed(role):
    db = FakeDb()
    result, temporal = await ingest(db, user(role), authority_level=1)

    assert result["authority_level"] == 4 and result["authority_capped"] is True
    assert result["authority_requested"] == 1
    assert db.inserted("documents")[0]["authority_level"] == 4
    assert temporal.started[0]["authority_level"] == 4
    audit = db.inserted("audit_log")[0]["details"]
    assert audit["authority_requested"] == 1 and audit["authority_level"] == 4
    assert audit["authority_asserted_by"] == "u-1" and audit["uploader_role"] == role


async def test_the_public_demo_account_is_capped_on_a_showcase_asset():
    """`has_role` lets demo pass as reliability, so it filed authority 1 documents that cleared the
    safety gate for every account reading the showcase plant."""
    db = FakeDb(assets=[{"asset_id": "DEMO-P-1101A"}])
    result, _ = await ingest(db, user("demo"), asset_id="DEMO-P-1101A", authority_level=1)
    assert result["authority_level"] == 4 and result["authority_capped"] is True


@pytest.mark.parametrize("role", ["admin", "reliability"])
async def test_a_designated_role_may_assert_levels_one_to_three_and_is_recorded(role):
    db = FakeDb()
    result, temporal = await ingest(db, user(role, "boss-9"), authority_level=1)

    assert result["authority_level"] == 1 and result["authority_capped"] is False
    assert temporal.started[0]["authority_level"] == 1
    audit = db.inserted("audit_log")[0]["details"]
    assert audit["authority_asserted_by"] == "boss-9" and audit["uploader_role"] == role


async def test_levels_four_and_five_are_open_to_any_uploader():
    db = FakeDb()
    result, _ = await ingest(db, user("engineer"), authority_level=5)
    assert result["authority_level"] == 5 and result["authority_capped"] is False


async def test_an_unknown_asset_is_refused_before_anything_is_stored():
    db = FakeDb(assets=[{"asset_id": "HE-301"}])
    with pytest.raises(HTTPException) as exc:
        await ingest(db, user("admin"), asset_id="HE-999")
    assert exc.value.status_code == 422 and db.uploads == []

    result, _ = await ingest(db, user("admin"), asset_id="HE-301")
    assert result["status"] == "accepted"


@pytest.mark.parametrize("value", ["1990-01-01T00:00:00Z", "2999-01-01T00:00:00Z", "not a date"])
async def test_occurred_at_cannot_backdate_forward_date_or_be_garbage(value):
    db = FakeDb()
    with pytest.raises(HTTPException) as exc:
        await ingest(db, user("admin"), occurred_at=value)
    assert exc.value.status_code == 422 and db.uploads == []


def test_a_plausible_occurred_at_is_normalised_to_utc():
    assert docs.parse_occurred_at("2024-01-15T08:30:00Z", NOW) == "2024-01-15T08:30:00+00:00"
    assert docs.parse_occurred_at("2024-01-15T08:30:00", NOW) == "2024-01-15T08:30:00+00:00"
    assert docs.parse_occurred_at(None, NOW) is None


# ---------------------------------------------------------------------------
# L10 / L6: content type, signed URL, error text
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("name,data,sent", [
    ("page.html", b"<script>1</script>", "text/html"), ("x.svg", b"<svg onload=x>", "image/svg+xml"), ("r.pdf", b"<html>", "application/pdf"),
    ("empty.txt", b"", "text/plain"), ("report.docx", b"PK\x03\x04", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
])
async def test_a_file_that_is_not_read_is_refused_and_nothing_is_stored(name, data, sent):
    db = FakeDb()
    with pytest.raises(HTTPException) as refused:
        await ingest(db, user("admin"), file=upload(name, data, sent))
    assert refused.value.status_code == 422 and refused.value.detail.endswith(".") and not db.uploads and not db.inserted("documents")


async def test_the_stored_content_type_is_what_the_file_is_and_not_what_the_browser_says():
    """A PDF sent as text was read as text, and its noise went into search."""
    db = FakeDb()
    await ingest(db, user("admin"), file=upload("scan.txt", b"%PDF-1.7 x", "text/plain"))
    assert db.uploads[0][1] == {"content-type": "application/pdf"} and db.inserted("documents")[0]["mime_type"] == "application/pdf"


async def test_signed_urls_force_a_download():
    url = "https://files.example/object/authenticated/kairos-vault/procedure/DOC-1/a.pdf"
    db = FakeDb(documents=[{"document_id": "DOC-1", "vault_url": url, "file_name": "../a b.pdf"}])
    out = await docs.get_artifact_url("DOC-1", current_user=user("engineer"), db=db)
    assert out["signed_url"].endswith("&download=a_b.pdf")


@pytest.mark.parametrize("mime,shown_as", [
    ("application/pdf", "application/pdf"),
    ("text/csv", "text/plain; charset=utf-8"),
    ("text/html", None),
    ("application/octet-stream", None),
    ("application/vnd.ms-excel", None),
])
async def test_a_preview_shows_only_types_that_run_nothing(mime, shown_as):
    url = "https://files.example/object/authenticated/kairos-vault/procedure/DOC-1/a.x"
    asked = []
    db = FakeDb(documents=[{"document_id": "DOC-1", "vault_url": url, "file_name": "a.x", "mime_type": mime}])
    db.vault = SimpleNamespace(create_signed_url=lambda _path, _ttl, options: asked.append(options) or "https://signed")
    out = await docs.get_artifact_url("DOC-1", current_user=user("engineer"), db=db, inline=True)
    assert out["shown_as"] == shown_as
    assert asked == [{"content_type": shown_as} if shown_as else {"download": "a.x"}]


async def test_a_storage_failure_returns_no_exception_text():
    class Boom(FakeDb):
        def __init__(self):
            super().__init__()
            self.vault = SimpleNamespace(
                upload=lambda *a, **k: (_ for _ in ()).throw(RuntimeError("secret-bucket-detail")))

    with pytest.raises(HTTPException) as exc:
        await ingest(Boom(), user("admin"))
    assert exc.value.status_code == 502 and "secret-bucket-detail" not in exc.value.detail


class _FailingInsert(FakeDb):
    """Fails the insert into one table, as a dropped connection would."""

    def __init__(self, failing):
        super().__init__()
        self.failing = failing

    def table(self, name):
        query = super().table(name)
        if name == self.failing:
            def insert(_row):
                return SimpleNamespace(execute=lambda: (_ for _ in ()).throw(RuntimeError("connection reset")))
            query.insert = insert
        return query


async def test_a_failed_vault_insert_removes_the_orphaned_file():
    db = _FailingInsert("documents")
    with pytest.raises(HTTPException) as exc:
        await ingest(db, user("admin"))
    assert exc.value.status_code == 500 and db.removed == [db.uploads[0][0]]


async def test_a_failed_job_insert_keeps_the_file_of_a_stored_document():
    """The vault record already points at the file; removing it left an active record with no file."""
    db = _FailingInsert("extraction_jobs")
    with pytest.raises(HTTPException) as exc:
        await ingest(db, user("admin"))
    assert db.inserted("documents") and db.removed == []
    assert exc.value.status_code == 500 and db.inserted("documents")[0]["document_id"] in exc.value.detail


class _DuplicateInsert(_FailingInsert):
    def table(self, name):
        query = FakeDb.table(self, name)
        if name == self.failing:
            query.insert = lambda _row: SimpleNamespace(
                execute=lambda: (_ for _ in ()).throw(RuntimeError("{'code': '23505', 'message': 'duplicate key'}")))
        return query


async def test_the_same_file_filed_twice_at_once_is_a_conflict_not_a_server_error():
    db = _DuplicateInsert("documents")
    with pytest.raises(HTTPException) as exc:
        await ingest(db, user("admin"))
    assert exc.value.status_code == 409 and db.removed == [db.uploads[0][0]]


async def test_a_showcase_copy_does_not_stop_the_real_plant_filing_its_own():
    import hashlib

    demo_copy = {"document_id": "DOC-DEMO", "sha256_hash": hashlib.sha256(b"hello").hexdigest(), "file_name": "m.txt",
                 "status": "active", "access_tags": {"site_id": "SITE_DEMO"}}
    db = FakeDb(documents=[demo_copy])
    result, _ = await ingest(db, user("admin"))
    assert result["status"] == "accepted" and db.inserted("documents")
    # The same plant's own copy is still a duplicate.
    db = FakeDb(documents=[{**demo_copy, "document_id": "DOC-REAL", "access_tags": {}}])
    result, _ = await ingest(db, user("admin"))
    assert result["status"] == "duplicate" and not db.inserted("documents")


# ---------------------------------------------------------------------------
# H6: supersede
# ---------------------------------------------------------------------------

class FakeGraph:
    closed: list[str] = []

    def __init__(self, driver):
        pass

    async def limits_of_document(self, _document_id):
        return []

    async def limits_on(self, _assets):
        return {}

    async def isolates(self, _document_id):
        return []

    async def assets_of(self, _document_id):
        return []

    async def get_blast_radius(self, document_id):
        return {"affected": [], "affected_count": 0}

    async def close_validity_windows_for_document(self, document_id, when):
        FakeGraph.closed.append(document_id)
        return 3

    async def replace_document(self, document_id, when, may):
        assert may([], {}) == []
        return await self.close_validity_windows_for_document(document_id, when)


class OkIndex:
    async def update(self, **kwargs):
        return {}


class OkVectors:
    def __init__(self, *a):
        pass

    async def mark_superseded(self, *a):
        return None


@pytest.fixture
def supersede_env(monkeypatch):
    FakeGraph.closed = []
    monkeypatch.setattr(docs, "GraphService", FakeGraph)
    monkeypatch.setattr(docs, "VectorStoreService", OkVectors)


async def supersede(db, role, old="DOC-OLD", new="DOC-NEW"):
    response = Response()
    body = await docs.supersede_document(
        old, current_user=user(role), response=response, db=db, driver=None, es=OkIndex(),
        qdrant=None, settings_dep=docs.settings, new_document_id=new,
    )
    return body, response


def vault(old_authority=1, new_status="active", **extra):
    return FakeDb(documents=[
        {"document_id": "DOC-OLD", "status": "active", "authority_level": old_authority},
        {"document_id": "DOC-NEW", "status": new_status, "authority_level": 4, "ingested_by": "u-2"},
    ], **extra)


async def test_a_document_cannot_supersede_itself(supersede_env):
    with pytest.raises(HTTPException) as exc:
        await supersede(vault(), "admin", old="DOC-OLD", new="DOC-OLD")
    assert exc.value.status_code == 400


async def test_the_replacement_must_be_active(supersede_env):
    with pytest.raises(HTTPException) as exc:
        await supersede(vault(new_status="superseded"), "admin")
    assert exc.value.status_code == 409


async def test_an_engineer_cannot_supersede_a_regulatory_document(supersede_env):
    db = vault(old_authority=1)
    with pytest.raises(HTTPException) as exc:
        await supersede(db, "engineer")
    assert exc.value.status_code == 403
    assert db.writes == [] and FakeGraph.closed == []


async def test_a_gated_supersede_creates_the_moc_and_closes_nothing(supersede_env):
    db = vault(old_authority=2)
    body, response = await supersede(db, "reliability")

    assert response.status_code == 202 and body["status"] == "pending_moc_approval"
    moc = db.inserted("moc_items")[0]
    assert moc["status"] == "pending_approval" and moc["moc_id"] == body["moc_id"]
    assert db.updated("documents") == [] and FakeGraph.closed == []


async def test_repeating_a_pending_request_does_not_create_a_second_moc(supersede_env):
    moc_id = docs.supersede_moc_id("DOC-OLD", "DOC-NEW")
    db = vault(old_authority=1, moc_items=[{"moc_id": moc_id, "status": "pending_approval"}])
    body, response = await supersede(db, "admin")

    assert response.status_code == 202 and body["moc_id"] == moc_id
    assert db.inserted("moc_items") == [] and FakeGraph.closed == []


async def test_an_approved_moc_lets_the_supersession_apply(supersede_env):
    moc_id = docs.supersede_moc_id("DOC-OLD", "DOC-NEW")
    db = vault(old_authority=1, moc_items=[{"moc_id": moc_id, "status": "approved"}])
    body, _ = await supersede(db, "admin")

    assert body["status"] == "superseded" and body["moc_id"] == moc_id
    assert set(FakeGraph.closed) == {"DOC-OLD"}
    assert {"status": "superseded"} in db.updated("documents")


async def test_asking_again_after_a_rejection_opens_a_new_moc(supersede_env):
    """The rejection stays, and nothing is closed until the new MoC is approved."""
    moc_id = docs.supersede_moc_id("DOC-OLD", "DOC-NEW")
    db = vault(old_authority=1, moc_items=[{"moc_id": moc_id, "status": "rejected"}])
    body, response = await supersede(db, "admin")
    assert response.status_code == 202 and FakeGraph.closed == []
    assert body["moc_id"] == db.inserted("moc_items")[0]["moc_id"] == f"{moc_id}-2"


async def test_an_operational_document_still_supersedes_immediately(supersede_env):
    db = vault(old_authority=4)
    body, _ = await supersede(db, "engineer")
    assert body["status"] == "superseded" and set(FakeGraph.closed) == {"DOC-OLD"}


# ---------------------------------------------------------------------------
# M11: PDF, XLSX and retry limits
# ---------------------------------------------------------------------------

def pdf_bytes(pages, size=(595, 842)):
    doc = fitz.open()
    for i in range(pages):
        doc.new_page(width=size[0], height=size[1]).insert_text((72, 72), f"page {i}")
    data = doc.tobytes()
    doc.close()
    return data


def test_a_pdf_with_too_many_pages_is_not_rasterised(monkeypatch):
    monkeypatch.setattr(ocr, "MAX_PDF_PAGES", 2)
    svc = ocr.OCRService()
    assert svc._to_images(pdf_bytes(3), "application/pdf") == []
    assert svc._extract_native_pdf(pdf_bytes(3))["blocks"] == []
    assert len(svc._to_images(pdf_bytes(2), "application/pdf")) == 2


def test_page_size_and_dpi_are_capped():
    a4 = ocr.capped_dpi(595, 842, 96)
    assert a4 == 96
    assert ocr.capped_dpi(595, 842, 600) == ocr.MAX_RASTER_DPI
    a0 = ocr.capped_dpi(2384, 3370, 150)
    assert a0 < 150 and (2384 / 72) * (3370 / 72) * a0 * a0 <= ocr.MAX_RASTER_PIXELS
    assert ocr.capped_dpi(14400, 14400, 150) is None
    assert ocr.capped_dpi(0, 100, 96) is None


def test_an_oversized_pdf_page_is_rejected_rather_than_rendered():
    assert ocr.OCRService()._to_images(pdf_bytes(1, size=(14400, 14400)), "application/pdf") == []


def test_the_pid_rasteriser_applies_the_same_ceiling():
    assert PIDService._first_image(pdf_bytes(1, size=(14400, 14400)), "application/pdf") is None
    png, mime = PIDService._first_image(pdf_bytes(1), "application/pdf")
    assert mime == "image/png" and png[:4] == b"\x89PNG"


def xlsx_bytes(rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    for i in range(rows):
        ws.append([f"row {i}", i])
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def test_a_spreadsheet_over_the_row_cap_is_rejected_not_truncated(monkeypatch):
    monkeypatch.setattr(ocr, "MAX_SPREADSHEET_ROWS", 10)
    assert ocr.OCRService._extract_spreadsheet(xlsx_bytes(11)) == ""
    assert "row 9" in ocr.OCRService._extract_spreadsheet(xlsx_bytes(10))


def test_a_spreadsheet_that_inflates_past_the_cap_is_rejected(monkeypatch):
    monkeypatch.setattr(ocr, "MAX_SPREADSHEET_UNZIPPED_BYTES", 100)
    assert ocr.OCRService._extract_spreadsheet(xlsx_bytes(5)) == ""


def test_bad_file_failures_are_not_retried():
    assert "BadFile" in pipeline.DEFAULT_RETRY.non_retryable_error_types
    assert pipeline.DEFAULT_RETRY.maximum_attempts == 5  # transient failures keep their retries


async def test_an_integrity_failure_is_raised_as_non_retryable(monkeypatch):
    from temporalio.exceptions import ApplicationError

    db = FakeDb(documents=[{"document_id": "DOC-1", "sha256_hash": "0" * 64}])
    db.vault = SimpleNamespace(download=lambda path: b"tampered")
    monkeypatch.setattr(pipeline, "_get_db", lambda: db)
    with pytest.raises(ApplicationError) as exc:
        await pipeline.store_in_vault("DOC-1", "p/DOC-1/a.txt", "text/plain", "job-1")
    assert exc.value.non_retryable and exc.value.type == "BadFile"


# ---------------------------------------------------------------------------
# M13: only confirmed aliases link
# ---------------------------------------------------------------------------

async def test_the_pipeline_loads_confirmed_aliases_only(monkeypatch):
    db = FakeDb(documents=[{"document_id": "DOC-1", "document_type": "procedure"}])
    monkeypatch.setattr(pipeline, "_get_db", lambda: db)
    monkeypatch.setattr(pipeline, "_get_neo4j_driver", lambda: None)

    class Graph:
        def __init__(self, driver):
            pass

        async def merge_document_node(self, *a, **k):
            return None

    monkeypatch.setattr("api.services.graph.GraphService", Graph)
    await pipeline.link_to_graph("DOC-1", [], None, 4, "job-1")

    assert ("asset_alias_map", "confirmed", True) in db.eq_calls


@pytest.mark.parametrize("tags, own, linked", [
    ({}, [], []), ({}, [{"asset_id": "P-1101A"}], ["P-1101A"]), ({"site_id": "SITE_DEMO"}, [], ["DEMO-P-1101A"]),
])
async def test_a_showcase_alias_captures_a_tag_only_in_a_showcase_document(monkeypatch, tags, own, linked):
    """`asset_alias_map` is shared, so a real document naming P-1101A was linked to DEMO-P-1101A."""
    db = FakeDb(
        documents=[{"document_id": "DOC-1", "document_type": "procedure", "access_tags": tags}],
        asset_alias_map=[{"alias": "P-1101A", "canonical_asset_id": "DEMO-P-1101A", "confirmed": True}], assets=own,
    )
    edges = []

    class Graph:
        def __init__(self, driver):
            pass

        async def merge_document_node(self, *a, **k):
            return None

        async def create_knowledge_edge(self, **kw):
            edges.append(kw["source_id"])
            return {"edge_id": "e", "written": True}

    monkeypatch.setattr(pipeline, "_get_db", lambda: db)
    monkeypatch.setattr(pipeline, "_get_neo4j_driver", lambda: None)
    monkeypatch.setattr("api.services.graph.GraphService", Graph)
    entity = {"text": "P-1101A", "entity_type": "ASSET_TAG", "confidence": 0.95}
    await pipeline.link_to_graph("DOC-1", [entity], None, 4, "job-1")
    assert sorted(set(edges)) == linked


def test_an_unconfirmed_alias_never_overwrites_an_existing_one():
    source = open(pipeline.__file__).read()
    assert 'on_conflict="alias", ignore_duplicates=True' in source


# ---------------------------------------------------------------------------
# L12: graph node ids are scoped to the drawing
# ---------------------------------------------------------------------------

def test_topology_node_ids_differ_across_drawings():
    a = GraphService.topology_node_id("DOC-A", "TOPO-EQ-001")
    b = GraphService.topology_node_id("DOC-B", "TOPO-EQ-001")
    assert a != b and a.startswith("DOC-A:") and a.endswith("TOPO-EQ-001")


# ---------------------------------------------------------------------------
# L9: wider PII patterns
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("leaked", ["1234-5678-9012", "+91 98765 43210", "+91-98765-43210", "(+91) 98765 43210",
                                    "91 9876543210", "98765 43210", "09876543210"])
def test_identifiers_in_other_common_formats_are_masked(leaked):
    out = PIIService().redact(f"Contact {leaked} for access.")
    assert leaked not in out["redacted_text"] and out["pii_found"]


def test_names_first_mentioned_late_in_a_long_document_are_masked():
    text = ("Routine inspection of pump EQ-101. " * 400) + "Closed out by Mr. Rajesh Kumar. Signed by: Anita Rao."
    out = PIIService().redact(text, person_names=[])
    assert "Rajesh Kumar" not in out["redacted_text"] and "Anita Rao" not in out["redacted_text"]
    assert out["counts"]["PERSON"] == 2


def test_operational_content_is_still_untouched():
    text = "Pump EQ-101 seal P/N MS-4471-B per OISD-117. Engineer: signoff required. Valve XV-203, loop 1234-56."
    assert PIIService().redact(text)["redacted_text"] == text


def test_voice_note_content_type_is_allow_listed():
    from api.routers.elicitation import _audio_type

    assert _audio_type("audio/webm;codecs=opus") == "audio/webm"
    # Anything else is refused (415) before upload, rather than stored under a generic type.
    assert _audio_type("text/html") is None
    assert _audio_type(None) is None


def test_event_free_text_is_bounded():
    from api.models.event import WorkOrderEvent

    base = dict(source_system="SAP_PM", site_id="SITE_001", work_order_id="WO-1", asset_id="EQ-101", failure_code="SEAL")
    assert WorkOrderEvent(**base, description="x" * 4000).description == "x" * 4000
    cut = WorkOrderEvent(**base, description="x" * 90_000).description  # a source system's long text is cut and says so, never refused
    assert len(cut) <= 4000 and "cut here, 90000 letters" in cut


async def test_a_duplicate_upload_does_not_name_another_sites_document():
    """The same bytes uploaded on site A returned site B's document id: an existence oracle."""
    import io
    from types import SimpleNamespace

    from fastapi import UploadFile

    from api.routers import documents as documents_router

    stored = {"document_id": "DOC-SITE-B", "sha256_hash": "x", "status": "active", "access_tags": {"site_id": "SITE_B"}}

    class _Q:
        def select(self, *_a):
            return self

        def eq(self, *_a):
            return self

        def order(self, *_a, **_k):
            return self

        def limit(self, *_a):
            return self

        def execute(self):
            return SimpleNamespace(data=[stored])

    sb = SimpleNamespace(table=lambda _n: _Q())

    async def upload(user):
        return await documents_router.ingest_document(
            current_user=user, db=sb, temporal=None,
            file=UploadFile(io.BytesIO(b"%PDF-1.4 same bytes"), filename="a.pdf"),
            asset_id=None, document_type="procedure", source_system="manual_upload", authority_level=4, occurred_at=None,
        )

    other = await upload({"user_id": "e-a", "role": "engineer", "site_id": "SITE_A"})
    same = await upload({"user_id": "e-b", "role": "engineer", "site_id": "SITE_B"})
    assert other["status"] == "duplicate" and other["document_id"] is None
    assert same["document_id"] == "DOC-SITE-B"


async def test_a_failed_showcase_lookup_is_raised_not_guessed_real(monkeypatch):
    """Guessing "real" indexed a showcase document into the real collection; raising lets the
    indexing activity retry."""
    def broken():
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(pipeline, "_get_db", broken)
    with pytest.raises(RuntimeError):
        await pipeline._group_of("DOC-1", {})
    assert await pipeline._group_of("DOC-2", {"asset_id": "DEMO-P-101"}) == "demo"  # the asset alone decides


# ---------------------------------------------------------------------------
# Names masked whole, other identifier shapes, supersede that can be finished
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("text, leaked", [
    ("Mr. Ravi Kumar checked the seal.", "umar"),  # the optional initial took the surname's "K"
    ("Signed by: Anil Sharma", "harma"),
    ("Inspector - Priya Nair Menon", "Menon"),
    ("Prepared by: RAVI KUMAR", "KUMAR"),
    ("PREPARED BY: Ravi Kumar", "Kumar"),
    ("Approved by: ravi kumar", "kumar"),
    ("Dr. A. Kumar", "Kumar"),
    ("Mr. O'Brien", "Brien"),
    ("Call 0265-2345678.", "2345678"),
    ("Call +1 415 555 0100.", "555 0100"),
    ("Employee ID: E-4521", "4521"),
])
def test_a_name_or_identifier_is_masked_whole(text, leaked):
    assert leaked not in PIIService().redact(text)["redacted_text"]


def test_a_known_name_index_matches_whole_words_in_any_case():
    from api.services.pii import name_index

    idx = name_index(["Kiran Joshi"])
    spans = PIIService().detect("kiran joshi met Kiran Joshii", idx)
    assert [s["text"] for s in spans] == ["kiran joshi"]


def test_the_audit_export_masks_a_performer_recorded_by_name():
    from api.routers.audit_log import _kept_plain

    assert _kept_plain("performed_by", "3f2504e0-4f89-11d3-9a0c-0305e82c3301")
    assert not _kept_plain("performed_by", "Suresh Yadav")
    assert not _kept_plain("performed_by", "suresh@plant.example")
    assert not _kept_plain("details", "anything")


class _SupersedeGraph:
    fail = False

    def __init__(self, *_a):
        pass

    async def limits_of_document(self, _document_id):
        return []

    async def limits_on(self, _assets):
        return {}

    async def isolates(self, _document_id):
        return []

    async def assets_of(self, _document_id):
        return []

    async def close_validity_windows_for_document(self, *_a):
        if self.fail:
            raise RuntimeError("neo4j unreachable")
        return 2

    async def replace_document(self, document_id, when, _may):
        return await self.close_validity_windows_for_document(document_id, when)

    async def get_blast_radius(self, document_id):
        return {"document_id": document_id, "affected_count": 0, "affected": []}


class _Store:
    def __init__(self):
        self.calls = []

    async def update(self, **kw):
        self.calls.append(kw)

    async def mark_superseded(self, *a):
        self.calls.append(a)


def _supersede(monkeypatch, old_status="active", chain=None, graph_fails=False):
    graph = type("G", (_SupersedeGraph,), {"fail": graph_fails})
    store = _Store()
    monkeypatch.setattr(docs, "GraphService", graph)
    monkeypatch.setattr(docs, "VectorStoreService", lambda *_a: store)
    db = FakeDb(documents=[
        {"document_id": "DOC-OLD", "status": old_status, "authority_level": 5, "access_tags": {}},
        {"document_id": "DOC-NEW", "status": "active", "authority_level": 5, "ingested_by": "u-1", "version_chain": chain},
    ])
    settings = SimpleNamespace(ELASTICSEARCH_INDEX_DOCUMENTS="docs", QDRANT_COLLECTION_DOCUMENTS="docs")
    call = docs.supersede_document("DOC-OLD", user("admin"), Response(), db, None, store, None, settings, new_document_id="DOC-NEW")
    return db, store, call


async def test_a_supersede_whose_graph_step_fails_leaves_the_document_active(monkeypatch):
    """Superseded first, a graph failure left the old edges open and the retry refused as done."""
    db, _store, call = _supersede(monkeypatch, graph_fails=True)
    with pytest.raises(RuntimeError):
        await call
    assert not [u for u in db.updated("documents") if u.get("status") == "superseded"]


async def test_repeating_an_applied_supersede_re_flags_the_indexes(monkeypatch):
    """Its response asks for a re-run when an index was unreachable; that re-run answered 409."""
    db, store, call = _supersede(monkeypatch, old_status="superseded", chain="DOC-OLD")
    db.tables["audit_log"] = [{"action": "document_superseded", "entity_id": "DOC-OLD", "details": {"moc_created": None}}]
    out = await call
    assert out["status"] == "superseded" and store.calls
    assert [a["action"] for a in db.inserted("audit_log")] == ["document_supersede_reapplied"]
    assert not db.inserted("moc_items")


async def test_no_moc_exists_without_the_row_that_says_who_asked(supersede_env):
    """The MoC was saved first. When the audit row then failed, approval found no requester and let the same
    person approve their own change."""
    db = _FailingInsert("audit_log")
    db.tables = vault().tables
    with pytest.raises(RuntimeError):
        await supersede(db, "admin")
    assert not db.inserted("moc_items")


@pytest.mark.parametrize("recorded, action", [
    (None, "document_superseded"),                              # the first try did not get as far as its audit row
    ({"moc_created": "MOC-1"}, "document_supersede_reapplied"),  # it did, but the MoC it names was not saved
])
async def test_a_repeat_adds_the_moc_that_the_first_try_did_not_save(monkeypatch, recorded, action):
    db, _store, call = _supersede(monkeypatch, old_status="superseded", chain="DOC-OLD")
    if recorded:
        db.tables["audit_log"] = [{"action": "document_superseded", "entity_id": "DOC-OLD", "details": recorded}]

    async def blast(self, document_id):
        return {"affected_count": 1, "affected": [{"edge": {"authority_level": 2}}]}

    monkeypatch.setattr(docs.GraphService, "get_blast_radius", blast)
    out = await call
    [audit], [moc] = db.inserted("audit_log"), db.inserted("moc_items")
    assert audit["action"] == action and audit["details"]["moc_created"] == moc["moc_id"] == out["moc_id"]
    assert not recorded or moc["moc_id"] == "MOC-1"


async def test_superseding_again_with_another_replacement_is_refused(monkeypatch):
    _db, _store, call = _supersede(monkeypatch, old_status="superseded", chain=None)
    with pytest.raises(HTTPException) as exc:
        await call
    assert exc.value.status_code == 409


async def test_a_drawing_set_is_refused_rather_than_read_in_part():
    """Only the first sheet was read, so permits listed the isolation points of one sheet as if complete."""
    import io

    from fastapi import HTTPException, UploadFile
    from starlette.datastructures import Headers

    from api.routers import documents as documents_router

    with pytest.raises(HTTPException) as exc:
        await documents_router.ingest_document(
            current_user={"user_id": "e", "role": "engineer", "site_id": "SITE_A"}, db=None, temporal=None,
            file=UploadFile(io.BytesIO(pdf_bytes(3)), filename="set.pdf", headers=Headers({"content-type": "application/pdf"})),
            asset_id=None, document_type="pid_drawing", source_system="manual_upload", authority_level=4, occurred_at=None,
        )
    assert exc.value.status_code == 422 and "has 3" in exc.value.detail
    with pytest.raises(HTTPException) as exc:
        await ingest(None, {"user_id": "e", "role": "engineer", "site_id": "SITE_A"}, document_type="pid_drawing",
                     file=upload("set.tif", tiff_bytes(3), "image/tiff"))
    assert exc.value.status_code == 422 and "has 3" in exc.value.detail


def tiff_bytes(pages):
    from PIL import Image

    out = io.BytesIO()
    sheets = [Image.new("L", (40, 30), 40 * n) for n in range(pages)]
    sheets[0].save(out, format="TIFF", save_all=True, append_images=sheets[1:])
    return out.getvalue()


async def test_the_worker_refuses_a_drawing_set_the_upload_route_could_not_count(monkeypatch):
    """The route counts PDF sheets only where the PDF library is installed, so the worker checks too."""
    from temporalio.exceptions import ActivityError, ApplicationError

    db = FakeDb(documents=[{"document_id": "DOC-1", "authority_level": 4, "access_tags": {}}], quarantine_items=[])
    db.vault = SimpleNamespace(download=lambda _p: pdf_bytes(3))
    monkeypatch.setattr(pipeline, "_get_db", lambda: db)

    async def model_call(*_a):
        raise AssertionError("no model call for a file that is refused")

    monkeypatch.setattr(PIDService, "extract_topology", model_call)
    with pytest.raises(ApplicationError) as exc:
        await pipeline.run_ocr("DOC-1", "p", "application/pdf", "job", "pid_drawing")
    assert exc.value.non_retryable

    failed = ActivityError("x", scheduled_event_id=1, started_event_id=1, identity="", activity_type="run_ocr",
                           activity_id="1", retry_state=None)
    failed.__cause__ = exc.value
    assert "Split it" in pipeline._failure_reason(failed)  # not "upload the same file again", which fails again


def test_a_tiff_is_counted_only_to_one_past_the_page_limit():
    """An 8 MB file can hold 80,000 empty pages, and counting them all took half a minute."""
    import struct
    import time

    from api.services.ocr import MAX_PDF_PAGES, tiff_pages

    tags = [(256, 3, 1, 1), (257, 3, 1, 1), (258, 3, 1, 1), (259, 3, 1, 1), (262, 3, 1, 1), (273, 4, 1, 8), (278, 3, 1, 1), (279, 4, 1, 1)]
    size, pages = 2 + 12 * len(tags) + 4, 40_000
    out = bytearray(b"II*\0" + struct.pack("<I", 16) + b"\0" * 8)
    for i in range(pages):
        out += struct.pack("<H", len(tags)) + b"".join(struct.pack("<HHII", *t) for t in tags)
        out += struct.pack("<I", 16 + (i + 1) * size if i < pages - 1 else 0)
    start = time.perf_counter()
    assert tiff_pages(bytes(out)) == MAX_PDF_PAGES + 1
    assert time.perf_counter() - start < 2
    assert [tiff_pages(tiff_bytes(n)) for n in (1, 3)] == [1, 3]


def test_every_page_of_a_tiff_is_read(monkeypatch):
    """Scanners save a whole document as one TIFF. Only page 1 was sent and the document passed."""
    from api.services import ocr

    service = ocr.OCRService.__new__(ocr.OCRService)
    pages = service._to_images(tiff_bytes(3), "image/tiff")
    assert len(pages) == 3 and all(mime == "image/png" for _b, mime in pages)
    one = tiff_bytes(1)
    assert service._to_images(one, "image/tiff") == [(one, "image/tiff")]
    assert service._to_images(b"not an image", "image/tiff") == []
    monkeypatch.setattr(ocr, "MAX_PDF_PAGES", 2)
    assert service._to_images(tiff_bytes(3), "image/tiff") == []  # over the limit: held, never cut short


def test_a_hostile_html_mail_body_is_read_in_linear_time():
    import time

    from api.services.ocr import _html_text

    start = time.perf_counter()
    for unit in ("<", "<style ", "<script>", "<br", "</p"):
        _html_text(unit * (400_000 // len(unit)))
    assert time.perf_counter() - start < 5  # 16 times over 3 s each before
    page = "<head><title>t</title></head><STYLE>p{}</style ><p>Pump<br/>tripped</p><script>x()</script>at 5 &lt; 6 bar"
    assert _html_text(page).split() == ["Pump", "tripped", "at", "5", "<", "6", "bar"]


@pytest.mark.parametrize("data", ["85 °C ± 2".encode("cp1252"), "85 °C ± 2".encode("utf-16"),
                                  "85 °C ± 2".encode("utf-8-sig"), "85 °C ± 2".encode()])
def test_a_text_file_saved_by_a_windows_tool_keeps_its_characters(data):
    from api.services.ocr import _decode_text

    assert _decode_text(data) == ("85 °C ± 2", True)


async def test_supersede_closes_the_graph_again_after_the_status_changes(monkeypatch):
    """An extraction that wrote its edges between the first close and the status change read "active"
    and left them open, so the replaced document stayed current in the graph."""
    db, _store, call = _supersede(monkeypatch)
    seen = []

    async def close(self, *_a):
        seen.append(any(u.get("status") == "superseded" for u in db.updated("documents")))
        return 1

    monkeypatch.setattr(docs.GraphService, "close_validity_windows_for_document", close)
    out = await call
    assert seen == [False, True] and out["edges_closed"] == 2


# ---------------------------------------------------------------------------
# Direct uploads: the browser puts a big file in a holding folder, the API reads it from there
# ---------------------------------------------------------------------------


class HoldingBucket(FakeBucket):
    """Storage that keeps its files, with the calls a direct upload makes."""

    def __init__(self, db, files):
        super().__init__(db)
        self.files = files  # path -> (bytes, created_at)

    def create_signed_upload_url(self, path, size):
        return {"signed_url": f"https://files.example/{path}?token=t&size={size}", "headers": {"If-None-Match": "*"}}

    def list(self, folder):
        return [{"name": p.rsplit("/", 1)[1], "created_at": c} for p, (_, c) in self.files.items() if p.rsplit("/", 1)[0] == folder]

    def info(self, path):
        from api.s3_storage import StorageApiError

        if path not in self.files:
            raise StorageApiError("Object not found")
        return {"size": len(self.files[path][0])}

    def download(self, path):
        return self.files[path][0]

    def remove(self, paths):
        super().remove(paths)
        for path in paths:
            self.files.pop(path, None)


UPLOAD_ID = "A" * 22


def _upload_client(files, user_id="u-1", max_mb=25):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from api import dependencies as deps
    from api.config import Settings

    db, temporal = FakeDb(), FakeTemporal()
    db.vault = HoldingBucket(db, files)
    app = FastAPI()
    app.include_router(docs.router, prefix="/documents")
    app.dependency_overrides.update({
        deps.get_current_user: lambda: user("engineer", user_id), deps.get_db: lambda: db,
        deps.get_temporal_client: lambda: temporal, deps.get_redis: lambda: None,
        deps.get_settings: lambda: Settings(MAX_UPLOAD_MB=max_mb),
    })
    return TestClient(app), db, temporal


def _ingest_held(client, upload_id=UPLOAD_ID, name="../../big report.pdf", content_type="text/html"):
    return client.post("/documents/ingest", data={
        "document_type": "procedure", "upload_id": upload_id, "file_name": name, "content_type": content_type,
    })


def test_a_held_file_is_filed_exactly_like_an_attached_one_and_leaves_the_holding_folder():
    now = datetime.now(UTC).isoformat()
    files = {f"uploads/u-1/{UPLOAD_ID}": (b"step 1: isolate", now)}
    client, db, temporal = _upload_client(files)
    out = _ingest_held(client)
    assert out.status_code == 202, out.text
    assert out.json()["sha256"] == hashlib.sha256(b"step 1: isolate").hexdigest()
    path, options = db.uploads[0]
    assert path.startswith("procedure/DOC-") and path.endswith("/big_report.pdf")
    assert options == {"content-type": "text/plain"}  # the caller's text/html is not kept
    assert files == {} and len(temporal.started) == 1
    assert _ingest_held(client).status_code == 422  # used once


def test_a_held_file_can_only_be_named_by_the_user_who_put_it_there():
    now = datetime.now(UTC).isoformat()
    files = {f"uploads/u-1/{UPLOAD_ID}": (b"x", now), "procedure/DOC-1/sop.txt": (b"vault", now)}
    client, db, _ = _upload_client(files, user_id="u-2")
    assert _ingest_held(client).status_code == 422
    for path in ("../u-1/" + UPLOAD_ID, "../../procedure/DOC-1/sop.txt", "A" * 21, ""):
        assert _ingest_held(client, upload_id=path).status_code == 422, path
    assert len(files) == 2 and not db.uploads and not db.removed


def test_a_held_file_over_the_limit_is_refused_unread_and_removed():
    files = {f"uploads/u-1/{UPLOAD_ID}": (b"\0" * (1024 * 1024 + 1), datetime.now(UTC).isoformat())}
    client, db, _ = _upload_client(files, max_mb=1)
    assert _ingest_held(client).status_code == 413
    assert files == {} and not db.uploads


def test_an_upload_link_points_at_the_callers_folder_and_clears_only_abandoned_files():
    old, new = datetime(2026, 1, 1, tzinfo=UTC).isoformat(), datetime.now(UTC).isoformat()
    files = {"uploads/u-1/old": (b"", old), "uploads/u-1/new": (b"", new), "uploads/u-2/old": (b"", old)}
    client, _, _ = _upload_client(files)
    link = client.post("/documents/upload-link", json={"size": 5_000_000}).json()
    assert f"/uploads/u-1/{link['upload_id']}?token=" in link["url"]
    assert set(files) == {"uploads/u-1/new", "uploads/u-2/old"}


@pytest.mark.parametrize(("body", "code"), [({"size": 1024 * 1024}, 200), ({"size": 1024 * 1024 + 1}, 413), ({"size": 0}, 422), ({}, 422)])
def test_an_upload_link_is_only_given_for_a_size_within_the_limit(body, code):
    client, _, _ = _upload_client({}, max_mb=1)
    assert client.post("/documents/upload-link", json=body).status_code == code


def test_an_upload_with_no_file_at_all_is_refused():
    client, _, _ = _upload_client({})
    assert client.post("/documents/ingest", data={"document_type": "procedure"}).status_code == 422


# ---------------------------------------------------------------------------
# Ingestion steps that lost work quietly
# ---------------------------------------------------------------------------

async def test_a_failed_graph_link_fails_the_step_after_the_rest_is_written(monkeypatch):
    """The step logged the failure and finished, so the document read "complete" with links missing."""
    db = FakeDb(documents=[{"document_id": "DOC-1", "document_type": "procedure"}],
                assets=[{"asset_id": "P-1"}, {"asset_id": "P-2"}])
    linked, down = [], {"P-1"}

    class Graph:
        def __init__(self, _driver):
            pass

        async def merge_document_node(self, *_a, **_k):
            return None

        async def create_knowledge_edge(self, **kw):
            if kw["source_id"] in down:
                raise RuntimeError("graph busy")
            linked.append(kw["source_id"])
            return {"edge_id": "e", "written": kw["source_id"] != "P-2"}

    monkeypatch.setattr(pipeline, "_get_db", lambda: db)
    monkeypatch.setattr(pipeline, "_get_neo4j_driver", lambda: None)
    monkeypatch.setattr("api.services.graph.GraphService", Graph)
    entities = [{"text": t, "entity_type": "ASSET_TAG", "confidence": 0.95} for t in ("P-1", "P-2")]
    with pytest.raises(RuntimeError, match="1 graph link"):
        await pipeline.link_to_graph("DOC-1", entities, None, 4, "job-1")
    assert linked == ["P-2"]
    down.clear()
    out = await pipeline.link_to_graph("DOC-1", entities, None, 4, "job-1")
    assert set(linked) == {"P-1", "P-2"}
    assert out["edges_created"] == 1  # P-2 has no node in the graph, so nothing was written for it


async def test_redis_down_does_not_fail_an_ingestion(monkeypatch):
    def down():
        raise ConnectionError("redis is down")

    monkeypatch.setattr(pipeline, "_get_redis", down)
    await pipeline._announce_review({"document_id": "DOC-1", "reason": "x"})


@pytest.mark.parametrize("text, fits", [("a" * 1_800_000, True), ("a" * 2_000_000, False), ("प" * 400_000, False)])
async def test_a_text_too_long_for_one_run_is_refused_with_its_reason(monkeypatch, text, fits):
    """Temporal refuses a step result over 2 MB, so the run failed five times and then said "try again"."""
    from temporalio.exceptions import ActivityError, ApplicationError

    from api.services.ocr import OCRService

    db = FakeDb(documents=[{"document_id": "DOC-1"}], extraction_jobs=[])
    db.vault = SimpleNamespace(download=lambda _p: b"x")

    async def read(self, *_a, **_k):
        return {"text": text, "overall_confidence": 1.0, "block_count": 1, "extraction_method": "text"}

    monkeypatch.setattr(pipeline, "_get_db", lambda: db)
    monkeypatch.setattr(OCRService, "extract_text", read)
    run = pipeline.run_ocr("DOC-1", "p", "text/plain", "job", "procedure")
    if fits:
        assert (await run)["text"] == text
        return
    with pytest.raises(ApplicationError) as exc:
        await run
    assert exc.value.non_retryable
    failed = ActivityError("x", scheduled_event_id=1, started_event_id=1, identity="", activity_type="run_ocr",
                           activity_id="1", retry_state=None)
    failed.__cause__ = exc.value
    assert "Split it" in pipeline._failure_reason(failed)


async def test_a_step_that_runs_again_adds_no_second_audit_row():
    """One document could leave five identical date-gap rows, one for each try."""
    row = {"action": "ingest_lag_recorded", "entity_id": "DOC-1"}
    db = FakeDb(audit_log=[])
    await pipeline._audit_once(db, row)
    db.tables["audit_log"] = db.inserted("audit_log")
    await pipeline._audit_once(db, row)
    await pipeline._audit_once(db, {**row, "entity_id": "DOC-2"})
    assert [r["entity_id"] for r in db.inserted("audit_log")] == ["DOC-1", "DOC-2"]


async def test_a_mention_writes_the_person_and_the_link():
    """The backfill made the person and left them linked to nothing."""
    graph, calls = GraphService(None, "neo4j"), []

    async def node(node_id, props):
        calls.append((node_id, props["name"]))

    async def edge(**kw):
        calls.append(kw)
        return {"written": kw["target_id"] != "PERSON-NOBODY"}

    graph.merge_person_node, graph.create_knowledge_edge = node, edge
    with pytest.raises(RuntimeError, match="not linked"):  # counted as linked before, so nothing tried again
        await graph.link_mention("DOC-1", "PERSON", "Nobody", source="backfill", valid_from=NOW, authority_level=4, confidence=0.9)
    calls.clear()
    await graph.link_mention("DOC-1", "PERSON", "R. Iyer", source="backfill", valid_from=NOW, authority_level=4, confidence=0.9)
    (node_id, name), link = calls
    assert name == "R. Iyer" and link["target_id"] == node_id and link["source_id"] == link["document_id"] == "DOC-1"
    assert link["relationship_type"] == "MENTIONS_PERSON" and link["verification_status"] == "unverified"


def test_the_backfill_dates_a_link_as_the_pipeline_does():
    from scripts.backfill_graph_nodes import _valid_from

    now, uploaded = datetime(2026, 12, 1, tzinfo=UTC), "2026-11-01T00:00:00+00:00"
    assert _valid_from({"occurred_at": "2024-05-01T00:00:00+00:00", "ingested_at": uploaded}, now).year == 2024
    assert _valid_from({"occurred_at": "3000-01-01T00:00:00+00:00", "ingested_at": uploaded}, now).month == 11
    assert _valid_from({"occurred_at": None, "ingested_at": uploaded}, now).month == 11


# =============================================================================
# What the document page is told: what replaced it, and how much of it was read
# =============================================================================

class _Rows:
    """Answers each table with the rows that match its `.eq` filters."""

    def __init__(self, **tables):
        self.tables = tables

    def table(self, name):
        q = _Rows(**self.tables)
        q.rows = self.tables.get(name, [])
        return q

    def eq(self, col, value):
        self.rows = [r for r in self.rows if col not in r or r[col] == value]
        return self

    def __getattr__(self, _name):
        return lambda *a, **k: self

    def execute(self):
        return SimpleNamespace(data=self.rows)


def _doc_row(document_id, status, version_chain=None):
    return {
        "document_id": document_id, "sha256_hash": "h", "file_name": "f.pdf", "file_size_bytes": 1, "mime_type": "application/pdf",
        "document_type": "procedure", "authority_level": 4, "source_system": "upload", "ingested_at": "2026-01-01T00:00:00+00:00",
        "ingested_by": "loader", "status": status, "version_chain": version_chain,
    }


async def test_a_superseded_document_names_the_version_that_replaced_it():
    """The pointer is on the newer version, so the older one's page never said what replaced it."""
    db = _Rows(documents=[_doc_row("DOC-OLD", "superseded"), _doc_row("DOC-NEW", "active", "DOC-OLD")])
    old = await docs.get_document("DOC-OLD", user("engineer"), db)
    new = await docs.get_document("DOC-NEW", user("engineer"), db)
    assert (old.superseded_by, old.version_chain) == ("DOC-NEW", None)
    assert (new.superseded_by, new.version_chain) == (None, "DOC-OLD")


@pytest.mark.parametrize("hits, read, total", [
    ([{"_source": {"content": "x" * 14_300}}], 2000, 14_300),
    ([{"_source": {"content": "short"}}], 5, 5),
    ([], None, None),  # a drawing, or a scan held for review: no text is indexed
    (RuntimeError("search is down"), None, None),
])
async def test_extraction_says_how_much_of_the_document_was_read(monkeypatch, hits, read, total):
    class Graph:
        def __init__(self, *_a):
            pass

        async def get_blast_radius(self, _id):
            return {"affected": []}

    class Es:
        async def search(self, **_kw):
            if isinstance(hits, Exception):
                raise hits
            return {"hits": {"hits": hits}}

    monkeypatch.setattr(docs, "GraphService", Graph)
    db = _Rows(documents=[_doc_row("DOC-1", "active")])
    out = await docs.get_extraction_results("DOC-1", user("engineer"), db, None, Es())
    assert (out.characters_read, out.characters_total) == (read, total)
