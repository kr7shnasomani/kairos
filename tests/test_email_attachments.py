"""Service-free: files attached to an email become vault documents of their own, and the email says which."""

import asyncio
import io
import zipfile
from email.message import EmailMessage
from types import SimpleNamespace

import pytest
from temporalio import workflow
from temporalio.exceptions import WorkflowAlreadyStartedError

from api.s3_storage import StorageApiError
from api.services import email_archive
from api.services.email_archive import file_attachments, read_email, said_in_text
from api.services.ocr import OCRService
from api.utils.files import real_type
from workflows import document_pipeline as pipeline

PDF = b"%PDF-1.4 seal bulletin"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _mail(body="See attached.", files=(), subject="Seal", inside=None) -> EmailMessage:
    msg = EmailMessage()
    msg["Subject"], msg["From"] = subject, "asha@plant.example"
    msg.set_content(body)
    for name, data in files:
        msg.add_attachment(data, maintype="application", subtype="octet-stream", filename=name)
    if inside:
        msg.add_attachment(inside)
    return msg


def _zip(*names) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for n in names:
            z.writestr(n, "x")
    return buf.getvalue()


class Vault:
    """The tables and the bucket, kept in memory, with the rules that matter: a hash is unique, a file is written once."""

    def __init__(self, mail_tags=None, others=()):
        self.files, self.down = {}, False
        self.rows = {
            "documents": [{"document_id": "DOC-MAIL", "document_type": "procedure", "authority_level": 4, "ingested_by": "u-1",
                           "occurred_at": None, "sha256_hash": "mail", "access_tags": mail_tags or {"site_id": "SITE-A"}}, *others],
            "document_asset_links": [{"document_id": "DOC-MAIL", "asset_id": "P-101"}],
            "extraction_jobs": [], "audit_log": [],
        }
        self.vault = self

    def upload(self, path, data, _options):
        if self.down:
            raise ConnectionError("storage down")
        if path in self.files:
            raise StorageApiError("The resource already exists")
        self.files[path] = data

    def table(self, name):
        return Query(self, name)

    def children(self):
        return [d for d in self.rows["documents"] if (d["access_tags"] or {}).get("attached_to") == "DOC-MAIL"]


class Query:
    def __init__(self, vault, name):
        self.vault, self.name, self.filters, self.new = vault, name, [], None

    def eq(self, column, value):
        self.filters.append((column, value))
        return self

    def insert(self, row):
        self.new = row
        return self

    def __getattr__(self, _name):
        return lambda *_a, **_k: self

    def execute(self):
        rows = self.vault.rows[self.name]
        if self.new is None:
            return SimpleNamespace(data=[r for r in rows if all(r.get(c) == v for c, v in self.filters)])
        if self.name == "documents" and any(r["sha256_hash"] == self.new["sha256_hash"] for r in rows):
            raise RuntimeError("23505 unique violation")
        row = {**({"job_id": f"job-{len(rows)}"} if self.name == "extraction_jobs" else {}), **self.new}
        rows.append(row)
        return SimpleNamespace(data=[row])


def _found(msg: EmailMessage):
    return read_email(msg.as_bytes(), str).attachments


# ── What a file is ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("data, name, declared, expected", [
    (PDF, "bulletin.exe", "application/x-msdownload", "application/pdf"),      # its bytes decide, whatever it is called
    (b"MZ\x90\x00", "bulletin.pdf", "application/pdf", None),
    (_zip("xl/workbook.xml"), "log.bin", "", XLSX),
    (_zip("xl/workbook.xml", "xl/vbaProject.bin"), "log.xlsx", XLSX, None),    # carries a program
    (_zip("word/document.xml"), "report.docx", "", None),
    (_zip("a.pdf"), "all.zip", "application/zip", None),                       # never unpacked
    (b"PK\x03\x04broken", "log.xlsx", XLSX, None),
    (b"tag,value\nP-101,4.2", "log.csv", "application/octet-stream", "text/csv"),
    (b"<script>x</script>", "page.html", "text/html", None),
    (b"\x00\x01\x02", "notes.txt", "text/plain", None),
])
def test_a_files_type_comes_from_its_bytes(data, name, declared, expected):
    assert real_type(data, name, declared) == expected


# ── Reading the email ───────────────────────────────────────────────────────

def test_an_email_inside_an_email_is_read_and_its_file_found():
    inner = _mail("The seal weeps.", [("seal.pdf", PDF)], subject="Inner")
    content = read_email(_mail("Forwarding.", inside=inner).as_bytes(), str)
    for said in ("Forwarding.", "Subject: Inner", "The seal weeps."):
        assert content.text.count(said) == 1
    assert [(a.name, a.data, a.skipped) for a in content.attachments] == [("seal.pdf", PDF, None)]


def test_emails_nested_too_deep_are_named_and_not_opened():
    msg = _mail("innermost", [("deep.pdf", PDF)])
    for _ in range(email_archive.MAX_NESTED + 1):
        msg = _mail("outer", inside=msg)
    content = read_email(msg.as_bytes(), str)
    assert "innermost" not in content.text
    assert [a.skipped is not None for a in content.attachments] == [True]


def test_every_message_of_an_mbox_gives_its_files_and_a_signature_logo_is_not_one():
    logo = EmailMessage()
    logo.set_content("Regards")
    logo.add_related(b"\x89PNG\r\n\x1a\nlogo", "image", "png", cid="<logo>", filename="logo.png", disposition="inline")
    raw = b"From a 1\n" + _mail(files=[("one.pdf", PDF)]).as_bytes() + b"\nFrom b 2\n" + logo.as_bytes()
    found = read_email(raw, str).attachments
    assert [(a.name, bool(a.skipped)) for a in found] == [("one.pdf", False), ("logo.png", True)]


def test_an_attachments_name_is_decoded_and_cannot_add_lines_to_the_text():
    raw = (b'Subject: x\nContent-Type: multipart/mixed; boundary=b\n\n--b\nContent-Type: application/pdf\n'
           b'Content-Disposition: attachment; filename="=?utf-8?q?..=2Fm=C3=BChle=5D=0AFrom=3A_x.pdf?="\n\n%PDF-1\n--b--\n')
    (a,) = read_email(raw, str).attachments
    assert a.name == "mühle From: x.pdf"


# ── Filing them ─────────────────────────────────────────────────────────────

async def test_an_attachment_is_filed_with_the_emails_standing_and_started_once():
    vault = Vault()
    found = _found(_mail(files=[("seal.pdf", PDF), ("tool.exe", b"MZ")]))
    runs, outcome = await file_attachments(vault, "DOC-MAIL", found, give_up=False)
    (child,) = vault.children()
    assert (child["file_name"], child["mime_type"], child["authority_level"], child["ingested_by"]) == ("seal.pdf", "application/pdf", 4, "u-1")
    assert child["access_tags"] == {"site_id": "SITE-A", "attached_to": "DOC-MAIL"}
    assert vault.files == {f"procedure/{child['document_id']}/seal.pdf": PDF}
    assert {"document_id": child["document_id"], "asset_id": "P-101"}.items() <= vault.rows["document_asset_links"][1].items()
    assert [(r["document_id"], r["asset_id"], r["job_id"]) for r in runs] == [(child["document_id"], "P-101", "job-0")]
    assert [(o["name"], o["document_id"], o["skipped"]) for o in outcome] == [
        ("seal.pdf", child["document_id"], None), ("tool.exe", None, "this type of file is not read")]
    text = said_in_text(outcome)
    assert "seal.pdf" in text and "tool.exe (this type of file is not read)" in text and "DOC-" not in text

    # The step runs again after a crash: nothing is filed twice, and the waiting run is named again.
    assert (await file_attachments(vault, "DOC-MAIL", found, give_up=False))[0] == runs
    assert len(vault.children()) == len(vault.rows["extraction_jobs"]) == len(vault.rows["audit_log"]) == 1
    # Once it has been read, a repeat starts nothing.
    vault.rows["extraction_jobs"][0]["pipeline_stage"] = "complete"
    assert (await file_attachments(vault, "DOC-MAIL", found, give_up=False))[0] == []


@pytest.mark.parametrize("site, named", [("SITE-A", True), ("SITE-B", False), ("SITE_DEMO", False)])
async def test_a_file_already_in_the_vault_is_not_filed_again_and_another_sites_copy_is_not_named(site, named):
    import hashlib

    held = {"document_id": "DOC-HELD", "sha256_hash": hashlib.sha256(PDF).hexdigest(), "access_tags": {"site_id": site}}
    vault = Vault(others=[held])
    runs, (said,) = await file_attachments(vault, "DOC-MAIL", _found(_mail(files=[("seal.pdf", PDF)])), give_up=False)
    assert runs == [] and vault.children() == []
    assert ("outside this plant's documents" if site == "SITE_DEMO" else "already in the vault") in said["skipped"]
    assert said["document_id"] == ("DOC-HELD" if named else None)


async def test_a_storage_outage_is_tried_again_and_only_the_last_try_skips():
    vault = Vault()
    vault.down = True
    found = _found(_mail(files=[("seal.pdf", PDF)]))
    with pytest.raises(ConnectionError):
        await file_attachments(vault, "DOC-MAIL", found, give_up=False)
    runs, (said,) = await file_attachments(vault, "DOC-MAIL", found, give_up=True)
    assert runs == [] and "upload it by itself" in said["skipped"]


async def test_the_count_is_limited_and_a_showcase_email_stays_in_the_showcase(monkeypatch):
    monkeypatch.setattr(email_archive, "MAX_ATTACHMENTS_SHOWCASE", 2)
    vault = Vault(mail_tags={"site_id": "SITE_DEMO"})
    runs, outcome = await file_attachments(vault, "DOC-MAIL", _found(_mail(files=[(f"{i}.pdf", PDF + bytes([65 + i])) for i in range(4)])), give_up=False)
    assert len(runs) == 2 and {c["access_tags"]["site_id"] for c in vault.children()} == {"SITE_DEMO"}
    assert [bool(o["skipped"]) for o in outcome] == [False, False, True, True]


# ── The pipeline ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("showcase", [False, True])
async def test_the_email_step_says_what_was_read_and_hands_over_the_runs(monkeypatch, showcase):
    vault = Vault(mail_tags={"site_id": "SITE_DEMO"}) if showcase else Vault()
    vault.download = lambda _path: _mail("Confirming the seal.", [("seal.pdf", PDF)]).as_bytes()
    monkeypatch.setattr(pipeline, "_get_db", lambda: vault)
    out = await pipeline.run_ocr("DOC-MAIL", "p", "message/rfc822", "job", "procedure")
    assert "Confirming the seal." in out["text"] and "[Attachments read as their own documents: seal.pdf]" in out["text"]
    assert [r["document_id"] for r in out["attachment_runs"]] == [vault.children()[0]["document_id"]]
    said = [a for a in vault.rows["audit_log"] if a["action"] == "email_attachments_read"]
    assert said[0]["details"]["attachments"][0]["name"] == "seal.pdf"
    assert ("tenant" in said[0]["details"]) is showcase  # what hides it from a real account (`scope_audit`)


def test_the_workflow_starts_one_run_per_attachment_and_goes_on_when_one_is_already_running(monkeypatch):
    started = []

    async def execute(act, args=(), **_k):
        return {"run_ocr": {"text": "t", "overall_confidence": 1.0, "requires_review": False,
                            "attachment_runs": [{"document_id": "DOC-A"}, {"document_id": "DOC-B"}]},
                "store_in_vault": {"sha256": "x"}, "run_ner": {"entities": []}, "link_to_graph": {"edges_created": 0},
                "index_vectors": {"chunks_indexed": 1}}.get(act.__name__, {})

    async def start(_run, args, id, **_k):
        started.append(id)
        if id == "ingest-DOC-A":
            raise WorkflowAlreadyStartedError(id, "DocumentIngestionWorkflow")

    monkeypatch.setattr(workflow, "execute_activity", execute)
    monkeypatch.setattr(workflow, "start_child_workflow", start)
    monkeypatch.setattr(workflow, "logger", SimpleNamespace(info=lambda *_a: None, warning=lambda *_a: None))
    params = {"document_id": "DOC-MAIL", "vault_path": "p", "mime_type": "message/rfc822", "job_id": "job-1"}
    assert asyncio.run(pipeline.DocumentIngestionWorkflow().run(params))["status"] == "complete"
    assert started == ["ingest-DOC-A", "ingest-DOC-B"]


async def test_the_document_page_gets_the_attachments_and_the_way_back_to_the_email():
    from api.routers.documents import get_document

    vault = Vault()
    whole = {"file_name": "m.eml", "file_size_bytes": 1, "source_system": "manual_upload", "status": "active", "ingested_at": "2026-12-01T00:00:00+00:00"}
    vault.rows["documents"][0].update(whole, mime_type="message/rfc822")
    said = [{"name": "seal.pdf", "document_id": "DOC-A", "skipped": None}]
    vault.rows["audit_log"].append({"action": "email_attachments_read", "entity_id": "DOC-MAIL", "details": {"attachments": said}})
    vault.rows["documents"].append({**vault.rows["documents"][0], "document_id": "DOC-A", "mime_type": "application/pdf",
                                    "sha256_hash": "a", "access_tags": {"site_id": "SITE-A", "attached_to": "DOC-MAIL"}})
    admin = {"user_id": "u-adm", "role": "admin"}
    assert (await get_document("DOC-MAIL", admin, vault)).attachments == said
    child = await get_document("DOC-A", admin, vault)
    assert (child.attached_to, child.attachments) == ("DOC-MAIL", [])


async def test_a_broken_message_does_not_lose_the_rest_of_the_archive(monkeypatch):
    real = email_archive.message_from_bytes
    monkeypatch.setattr(email_archive, "message_from_bytes", lambda raw, **k: 1 / 0 if b"broken" in raw else real(raw, **k))
    raw = b"From a 1\nSubject: broken\n\nx\n" + b"\nFrom b 2\n" + _mail("Still here.").as_bytes()
    assert "Still here." in (await OCRService().extract_text(raw, "application/mbox"))["text"]


@pytest.mark.timeout(20)
@pytest.mark.parametrize("raw", [
    b"Content-Type: text/plain; charset=PunyCode_\n\n" + b"abc9" * 250_000,
    b"Content-Type: text/plain; charset*=punycode''" + b"abc9" * 250_000 + b"\n\nx",
    b"Content-Disposition: attachment; filename*=punycode''" + b"abc9" * 250_000 + b"\n\nx",
    b"".join(b"H%d: \xc3\xa9\n" % i for i in range(80_000)) + b"\nx",
], ids=["body charset", "coded charset", "coded file name", "many headers"])
def test_a_crafted_email_cannot_hold_the_worker(raw):
    """Each of these took minutes or hours, on a thread nothing can stop."""
    read_email(b"Subject: Seal\n" + raw, str)


def test_a_name_written_straight_in_utf8_is_readable():
    raw = "Subject: Dichtung für P-101\nContent-Disposition: attachment; filename=\"Prüfung.pdf\"\n\nx".encode()
    content = read_email(raw, str)
    assert "Dichtung für P-101" in content.text and content.attachments[0].name == "Prüfung.pdf"
