"""Service-free: releasing a document held by the OCR gate re-runs extraction from the vault artifact."""

from datetime import UTC, datetime, timedelta

import pytest

from api.config import settings
from api.routers.documents import release_workflow_params, vault_storage_path

URL = "https://files.example/object/authenticated/kairos-vault/oem_manual/DOC-1/bulletin scan.png"


def test_the_vault_path_is_recovered_from_the_stored_url():
    assert vault_storage_path(URL) == "oem_manual/DOC-1/bulletin scan.png"


@pytest.mark.parametrize("url", [None, "", "https://files.example/object/public/other/file.png"])
def test_an_unrecognised_url_yields_no_path(url):
    assert vault_storage_path(url) is None


def test_release_params_mirror_ingestion_and_name_the_reviewer():
    doc = {"document_id": "DOC-1", "vault_url": URL, "mime_type": "image/png",
           "document_type": "oem_manual", "authority_level": 3}

    params = release_workflow_params(doc, "HE-301", "job-2", "reliability-7")

    assert params == {
        "document_id": "DOC-1", "vault_path": "oem_manual/DOC-1/bulletin scan.png", "mime_type": "image/png",
        "asset_id": "HE-301", "document_type": "oem_manual", "authority_level": 3,
        "job_id": "job-2", "ocr_reviewed_by": "reliability-7",
    }


def test_a_release_without_a_recoverable_artifact_is_refused():
    with pytest.raises(ValueError):
        release_workflow_params({"document_id": "DOC-1", "vault_url": None}, None, "job-2", "admin-1")


# =============================================================================
# OCR gate reference: a scan is scored against the one entry it reproduces
# =============================================================================

from api.services.ocr_gate import reference_entry, score_ocr  # noqa: E402

_LOG = """SHIFT LOG

---

Entry: 15-Jan-2026, Night Shift
EQ-101 pump felt more vibration than usual.

---

Entry: 24-Jun-2026, Day Shift
Moisture at the PG-18 gauge bypass.

---

Entry: 15-Jul-2026, Day Shift
New work order for EQ-101 (WO-2026-0714).
"""


def test_reference_entry_picks_the_declared_entry_only():
    block = reference_entry(_LOG, "24-Jun-2026")
    assert "PG-18" in block and "EQ-101" not in block and "WO-2026-0714" not in block


def test_reference_entry_falls_back_to_the_whole_reference():
    assert reference_entry(_LOG, None) == _LOG
    assert reference_entry(_LOG, "01-Feb-2026") == _LOG


def test_a_note_is_not_penalised_for_the_other_notes_event():
    note = "FIELD NOTE Date: 24-Jun-2026 PG-18 bypass gauge moisture"
    assert score_ocr(_LOG, note)["salient_recall"] < 0.5
    assert score_ocr(reference_entry(_LOG, "24-Jun-2026"), note)["salient_recall"] == 1.0


def test_a_misread_date_is_still_a_miss():
    note = "FIELD NOTE Date: 24-Jan-2026 PG-18 bypass gauge moisture"
    assert score_ocr(reference_entry(_LOG, "24-Jun-2026"), note)["salient_recall"] < 1.0


# =============================================================================
# A run that stops, and a document replaced while it was being read
# =============================================================================

from types import SimpleNamespace  # noqa: E402

from fastapi import HTTPException  # noqa: E402

from api.routers import documents as documents_router  # noqa: E402
from workflows import document_pipeline as pipeline  # noqa: E402


class _DB:
    """DSQL stand-in: `rows[table]` for a read; an update returns the row it would change, filtered
    on `pipeline_stage` the way PostgREST does, and is recorded."""

    def __init__(self, **rows):
        self.rows, self.updates = rows, []

    def table(self, name):
        self._name, self._values, self._stage = name, None, None
        return self

    def update(self, values):
        self._values = values
        return self

    def eq(self, column, value):
        if column == "pipeline_stage":
            self._stage = value
        return self

    def __getattr__(self, _filter):
        return lambda *_a, **_k: self

    def execute(self):
        rows = self.rows.get(self._name, [])
        if self._values is None:
            return SimpleNamespace(data=[dict(r) for r in rows])
        rows = [r for r in rows if self._stage in (None, r.get("pipeline_stage"))]
        for r in rows:
            r.update(self._values)
        self.updates.append((self._name, self._values))
        return SimpleNamespace(data=rows)


class _Temporal:
    def __init__(self, down=False):
        self.started, self.down = [], down

    async def start_workflow(self, *_a, args, **_k):
        if self.down:
            raise RuntimeError("temporal down")
        self.started.append(args[0])


_DOC = {"document_id": "DOC-1", "vault_url": URL, "mime_type": "image/png", "document_type": "oem_manual",
        "authority_level": 3, "status": "active"}


async def test_uploading_a_file_whose_run_failed_runs_it_again_once():
    db = _DB(extraction_jobs=[{"job_id": "job-1", "pipeline_stage": "failed", "error": "x"}], document_asset_links=[{"asset_id": "HE-301"}])
    temporal = _Temporal()
    assert await documents_router._retry_failed_extraction(db, temporal, _DOC) == "job-1"
    assert await documents_router._retry_failed_extraction(db, temporal, _DOC) is None  # already running
    assert [p["asset_id"] for p in temporal.started] == ["HE-301"]
    assert temporal.started[0]["ocr_reviewed_by"] is None  # a retry is not a reviewer's release


@pytest.mark.parametrize("stage, status", [("complete", "active"), ("review_required", "active"), ("failed", "superseded")])
async def test_only_a_failed_run_of_a_current_document_is_repeated(stage, status):
    db, temporal = _DB(extraction_jobs=[{"job_id": "j", "pipeline_stage": stage}]), _Temporal()
    assert await documents_router._retry_failed_extraction(db, temporal, {**_DOC, "status": status}) is None
    assert temporal.started == []


async def test_a_failed_document_with_no_readable_vault_path_is_a_duplicate_not_a_500():
    db, temporal = _DB(extraction_jobs=[{"job_id": "job-1", "pipeline_stage": "failed"}]), _Temporal()
    assert await documents_router._retry_failed_extraction(db, temporal, {**_DOC, "vault_url": ""}) is None
    assert temporal.started == [] and db.updates == []


async def test_a_retry_that_cannot_start_stays_retryable():
    db = _DB(extraction_jobs=[{"job_id": "job-1", "pipeline_stage": "failed", "error": "x"}])
    with pytest.raises(HTTPException) as exc:
        await documents_router._retry_failed_extraction(db, _Temporal(down=True), _DOC)
    assert exc.value.status_code == 503
    assert db.rows["extraction_jobs"][0]["pipeline_stage"] == "failed"


@pytest.mark.parametrize("status, closes", [("superseded", 1), ("active", 0)])
async def test_a_document_replaced_while_being_read_ends_up_closed(monkeypatch, status, closes):
    """Superseding closed the edges and both indexes, then the run still in progress wrote them back as
    current, so a replaced procedure went on answering questions."""
    done = []

    class Graph:
        def __init__(self, _d):
            pass

        async def close_validity_windows_for_document(self, document_id, _when):
            done.append(("graph", document_id))

    class Vectors:
        def __init__(self, *_a):
            pass

        async def mark_superseded(self, _collection, document_id):
            done.append(("qdrant", document_id))

    class Es:
        async def update(self, index, id, body):  # noqa: A002
            done.append(("es", id))

    db = _DB(documents=[{"status": status, "access_tags": {}}], extraction_jobs=[{"job_id": "job-1", "pipeline_stage": "indexing"}])
    monkeypatch.setattr(pipeline, "_get_db", lambda: db)
    for getter in ("_get_neo4j_driver", "_get_qdrant_client"):
        monkeypatch.setattr(pipeline, getter, lambda: None)
    monkeypatch.setattr(pipeline, "_get_es_client", Es)
    monkeypatch.setattr("api.services.graph.GraphService", Graph)
    monkeypatch.setattr("api.services.vector_store.VectorStoreService", Vectors)

    await pipeline.mark_complete("job-1", "DOC-1")
    assert len(done) == 3 * closes
    assert db.rows["extraction_jobs"][0]["pipeline_stage"] == "complete"
    done.clear()
    await pipeline.mark_failed("job-1", "DOC-1", "stopped")  # a failed run may have written some of it too
    assert len(done) == 3 * closes
    assert db.rows["extraction_jobs"][0] | {"error": "stopped"} == db.rows["extraction_jobs"][0]
    assert db.rows["extraction_jobs"][0]["pipeline_stage"] == "failed"


async def test_a_held_document_that_was_replaced_cannot_be_released():
    db = _DB(documents=[{**_DOC, "status": "superseded"}],
             extraction_jobs=[{"job_id": "j", "pipeline_stage": "review_required", "review_pending": 1}])
    temporal = _Temporal()
    with pytest.raises(HTTPException) as exc:
        await documents_router.release_held_document(
            "DOC-1", db, temporal, current_user={"user_id": "r", "role": "admin"}
        )
    assert exc.value.status_code == 409 and "superseded" in exc.value.detail
    assert temporal.started == []


def test_a_release_accepts_text_never_a_missing_page(monkeypatch):
    """A reviewer's release says the text is right. For a page that was not read there is no text."""
    import asyncio

    class Ocr:
        async def extract_text(self, *_a, **_k):
            return {"text": "page 1", "page_unread": 2, "page_count": 3, "overall_confidence": 0.95}

    db = _DB(extraction_jobs=[{"job_id": "j", "pipeline_stage": "ocr_running"}])
    db.vault = SimpleNamespace(download=lambda _p: b"x")
    monkeypatch.setattr(pipeline, "_get_db", lambda: db)
    monkeypatch.setattr(pipeline, "_get_redis", lambda: SimpleNamespace(xadd=lambda *_a: None))
    monkeypatch.setattr("api.services.ocr.OCRService", Ocr)
    out = asyncio.run(pipeline.run_ocr("DOC-1", "p", "image/png", "j", "oem_manual", "reliability-7"))
    assert out["requires_review"] is True
    assert "Page 2 of 3" in db.rows["extraction_jobs"][0]["error"]


def test_every_activity_the_workflow_runs_is_registered_on_the_worker():
    import inspect
    import re

    from workers import temporal_worker

    used = set(re.findall(r"execute_activity\(\s*(\w+)", inspect.getsource(pipeline)))
    registered = inspect.getsource(temporal_worker)
    assert used and all(len(re.findall(rf"\b{name}\b", registered)) >= 2 for name in used)


@pytest.mark.parametrize("stops_at, says", [("run_ocr", "reading the document"), ("link_to_graph", "knowledge graph"), (None, "not linked")])
def test_a_run_that_stops_says_so(monkeypatch, stops_at, says):
    """The workflow failed and the job went on saying "extracting" for good; a run whose linking was
    paused said "complete"."""
    import asyncio

    from temporalio import workflow
    from temporalio.exceptions import ActivityError, ApplicationError

    failed = []

    async def execute(act, args=(), **_k):
        name = act.__name__
        if name == "mark_failed":
            failed.append(args)
        elif name == stops_at:
            error = ActivityError("x", scheduled_event_id=1, started_event_id=2, identity="", activity_type=name, activity_id="1", retry_state=None)
            raise error from ApplicationError("boom")
        return {"run_ocr": {"text": "t", "overall_confidence": 1.0, "requires_review": False}, "run_ner": {"entities": []},
                "link_to_graph": {"circuit_breaker_halted": True, "halted_classes": ["pump"]}}.get(name, {})

    monkeypatch.setattr(workflow, "execute_activity", execute)
    monkeypatch.setattr(workflow, "logger", SimpleNamespace(info=lambda *_a: None, warning=lambda *_a: None, error=lambda *_a: None))
    params = {"document_id": "DOC-1", "vault_path": "p", "mime_type": "image/png", "asset_id": None,
              "document_type": "oem_manual", "authority_level": 3, "job_id": "job-1"}
    run = pipeline.DocumentIngestionWorkflow().run(params)
    if stops_at:
        with pytest.raises(ActivityError):
            asyncio.run(run)
    else:
        assert asyncio.run(run)["status"] == "failed"
    assert len(failed) == 1 and failed[0][:2] == ["job-1", "DOC-1"] and says in failed[0][2]


async def test_a_scan_a_person_released_is_not_held_again_by_a_retry():
    db = _DB(extraction_jobs=[{"job_id": "job-1", "pipeline_stage": "failed", "error": "x"}], audit_log=[{"performed_by": "u-rel"}])
    temporal = _Temporal()
    await documents_router._retry_failed_extraction(db, temporal, _DOC)
    assert temporal.started[0]["ocr_reviewed_by"] == "u-rel"


@pytest.mark.parametrize("source, age_hours, runs", [("email_attachment", 2, 1), ("email_attachment", 0, 0), ("api", 2, 0)])
async def test_an_attachment_its_email_never_started_is_started_by_uploading_it(source, age_hours, runs):
    queued = {"job_id": "job-1", "pipeline_stage": "queued", "created_at": (datetime.now(UTC) - timedelta(hours=age_hours)).isoformat()}
    temporal = _Temporal()
    await documents_router._retry_failed_extraction(_DB(extraction_jobs=[queued]), temporal, {**_DOC, "source_system": source})
    assert len(temporal.started) == runs
