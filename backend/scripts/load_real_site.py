"""
Load one real plant's PUBLIC RECORD (docs/real-data.md) into the current stores.

Everything comes from `dataset/real/<folder>/`, typed out by hand from published reports:

  site.json      {"site_id": "SITE_PUB_..."}
  documents.csv  file, title, document_type, authority_level, occurred_at, asset_id, publisher, source_url, licence, sha256
  assets.csv     asset_id, tag_number, name, equipment_class, criticality, facility_id, parent_asset_id, source_file, page
  names.csv      alias, asset_id, source_file, page
  events.csv     event_id, work_order_id, asset_id, occurred_at, failure_code, description, close_notes, priority, source_file, page
  clauses.csv    concept_id, framework, clause_id, requirement_text, applies_to_equipment_class, requires_document_type (split on |), authority_level, source_url
  files/         the documents themselves

  * DRY RUN BY DEFAULT: checks every row, reads the stores for clashes, prints the plan, writes nothing.
  * `--apply` writes, and also needs REAL_SITE_CONFIRM=<site_id>. Run it only on the owner's go-ahead.
  * Dates are the real ones. Unlike the showcase, nothing is moved to today.
  * Every row names the document and page it was read from, and every document its source and licence.
  * Safe to run again: ids are fixed, and rows that exist are left alone.
  * Written straight to the stores: the API refuses every write to a public record (`tenant.guard_asset`).

    python scripts/load_real_site.py ciniza
    REAL_SITE_CONFIRM=SITE_PUB_CINIZA python scripts/load_real_site.py ciniza --apply
"""

import argparse
import asyncio
import csv
import hashlib
import json
import os
import sys
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, "/app")

import structlog

from api.cloud import connect
from api.config import Settings
from api.dsql import every_row
from api.s3_storage import StorageApiError
from api.services import tenant
from api.services.pid import sheet_count
from api.utils.failure_families import failure_family
from api.utils.files import real_type, safe_filename
from scripts.load_showcase import init_stores, insert_rows, wait_for_pipelines

log = structlog.get_logger(__name__)

ROOT = Path("/app/dataset/real")
LOADER = "real_site_loader"
CRITICALITY = {"safety_critical", "critical", "non_critical"}
NEEDED = {
    "documents": ("file", "title", "document_type", "authority_level", "occurred_at", "asset_id", "publisher", "source_url", "licence", "sha256"),
    "assets": ("asset_id", "tag_number", "name", "equipment_class", "criticality", "facility_id", "source_file", "page"),
    "names": ("alias", "asset_id", "source_file", "page"),
    "events": ("event_id", "work_order_id", "asset_id", "occurred_at", "failure_code", "description", "source_file", "page"),
    "clauses": ("concept_id", "framework", "clause_id", "requirement_text", "authority_level", "source_url"),
}
KEYS = {"documents": "file", "assets": "asset_id", "names": "alias", "events": "event_id", "clauses": "concept_id"}


@dataclass
class Site:
    site_id: str
    folder: Path
    documents: list[dict]
    assets: list[dict]
    names: list[dict]
    events: list[dict]
    clauses: list[dict]

    @property
    def prefix(self) -> str:
        return f"{tenant.PUBLIC_PREFIX}{self.site_id.removeprefix('SITE_PUB_')}-"

    def data(self, doc: dict) -> bytes:
        return (self.folder / "files" / doc["file"]).read_bytes()

    def document_id(self, doc: dict) -> str:
        return "DOC-" + hashlib.sha256(f"{self.site_id}:{doc['sha256']}".encode()).hexdigest()[:12].upper()


def read(folder: Path) -> Site:
    def rows(name: str) -> list[dict]:
        path = folder / f"{name}.csv"
        if not path.exists():
            return []
        with path.open(newline="", encoding="utf-8-sig") as f:
            return [{k: (v or "").strip() for k, v in r.items() if k} for r in csv.DictReader(f)]

    return Site(json.loads((folder / "site.json").read_text())["site_id"], folder, *(rows(n) for n in NEEDED))


def when(text: str) -> datetime:
    """The record's own date, UTC. Refuses one that is not a full date or lies in the future."""
    value = datetime.fromisoformat(text) if "T" in text else datetime.combine(date.fromisoformat(text), datetime.min.time())
    value = value if value.tzinfo else value.replace(tzinfo=UTC)
    if value > datetime.now(UTC):
        raise ValueError("is in the future")
    return value


def problems(site: Site) -> list[str]:
    """Everything wrong with the files, one line each. Empty: the site may be loaded."""
    from api.routers.documents import DOCUMENT_TYPES

    if site.site_id not in tenant.PUBLIC_SITES:
        return [f"site.json: {site.site_id!r} is not in tenant.PUBLIC_SITES"]
    bad: list[str] = []
    assets, pages = {a.get("asset_id") for a in site.assets}, {}
    for table, columns in NEEDED.items():
        seen: set[str] = set()
        for n, row in enumerate(getattr(site, table), start=2):
            at = f"{table}.csv line {n}"
            if missing := [c for c in columns if not row.get(c)]:
                bad.append(f"{at}: no {', '.join(missing)}")
                continue
            key = row[KEYS[table]].upper()
            if key in seen:
                bad.append(f"{at}: {key} is there twice")
            seen.add(key)
            for column in ("asset_id", "parent_asset_id"):
                if row.get(column) and row[column] not in assets:
                    bad.append(f"{at}: {row[column]} is not in assets.csv")
            if table in ("assets", "events") and not row[KEYS[table]].startswith(site.prefix):
                bad.append(f"{at}: {row[KEYS[table]]} does not start with {site.prefix}")
            if row.get("occurred_at"):
                try:
                    when(row["occurred_at"])
                except ValueError as exc:
                    bad.append(f"{at}: date {row['occurred_at']!r}: {exc}")
            if not row.get("source_url", "https://").startswith(("https://", "http://")):
                bad.append(f"{at}: source_url is not a web address")
            if row.get("authority_level", "5") not in set("12345"):
                bad.append(f"{at}: authority_level is 1 to 5")
            if table == "assets" and row["criticality"] not in CRITICALITY:
                bad.append(f"{at}: criticality is one of {', '.join(sorted(CRITICALITY))}")
            if table == "documents":
                if row["document_type"] not in DOCUMENT_TYPES:
                    bad.append(f"{at}: {row['document_type']} is not a document type")
                path = site.folder / "files" / row["file"]
                if Path(row["file"]).name != row["file"] or not path.is_file():
                    bad.append(f"{at}: files/{row['file']} is missing")
                    continue
                data = path.read_bytes()
                if hashlib.sha256(data).hexdigest() != row["sha256"].lower():
                    bad.append(f"{at}: {row['file']} is not the file that was recorded (its checksum differs)")
                mime = real_type(data, row["file"], "")
                if mime is None:
                    bad.append(f"{at}: {row['file']} is not a type the vault reads")
                pages[row["file"]] = sheet_count(data) if mime == "application/pdf" else 1
            if "source_file" in columns:  # documents are checked first, so `pages` is complete here
                last = pages.get(row["source_file"])
                if row["source_file"] not in pages:
                    bad.append(f"{at}: {row['source_file']} is not in documents.csv")
                elif not row["page"].isdigit() or not 1 <= int(row["page"]) <= (last or 10**6):
                    bad.append(f"{at}: {row['source_file']} has no page {row['page']}")
    return bad


def source_of(row: dict) -> str:
    return f"{row['source_file']}, page {row['page']}"


def asset_rows(site: Site) -> list[dict]:
    """Parents before children, so each one exists before something points at it."""
    left, placed, out = list(site.assets), {""}, []
    while left:
        ready = [a for a in left if a.get("parent_asset_id", "") in placed]
        if not ready:
            raise SystemExit(f"assets.csv: these are each other's parent: {[a['asset_id'] for a in left]}")
        placed |= {a["asset_id"] for a in ready}
        left = [a for a in left if a not in ready]
        out += [{
            **{k: a[k] for k in ("asset_id", "tag_number", "name", "equipment_class", "criticality", "facility_id")},
            "site_id": site.site_id, "parent_asset_id": a.get("parent_asset_id") or None,
            "eam_source": source_of(a), "identity_confirmed": True,
        } for a in ready]
    return out


def alias_rows(site: Site) -> list[dict]:
    """The plant's own tag for each machine, and every other name typed out."""
    given = [(a["tag_number"], a) for a in site.assets] + [(n["alias"], n) for n in site.names]
    return list({alias.upper(): {
        "alias": alias, "canonical_asset_id": row["asset_id"], "alias_source": source_of(row), "confidence": 1.0,
        "confirmed": True, "confirmed_by": LOADER,
    } for alias, row in given}.values())


def event_rows(site: Site) -> list[dict]:
    """Work orders on their real dates. One is a repeat when the same machine had the same kind of failure in the
    90 days before it, the rule a live work order meets (`routers/events.py`)."""
    out: list[dict] = []
    for e in sorted(site.events, key=lambda e: when(e["occurred_at"])):
        at, family = when(e["occurred_at"]), failure_family(e["failure_code"])
        repeat = bool(family) and any(
            p["asset_id"] == e["asset_id"] and failure_family(p["payload"]["failure_code"]) == family
            and p["payload"]["work_order_id"] != e["work_order_id"]
            and at - datetime.fromisoformat(p["occurred_at"]) <= timedelta(days=90)
            for p in out
        )
        out.append({
            "event_id": e["event_id"], "event_type": "work_order_created", "source_system": "public_record",
            "site_id": site.site_id, "asset_id": e["asset_id"], "occurred_at": at.isoformat(),
            "event_subtype": "recurring" if repeat else None,
            "payload": {
                "work_order_id": e["work_order_id"], "asset_id": e["asset_id"], "failure_code": e["failure_code"],
                "description": e["description"], "close_notes": e.get("close_notes") or None,
                "priority": e.get("priority") or "normal", "source": source_of(e),
            },
        })
    return out


def clause_rows(site: Site) -> list[dict]:
    return [{
        "concept_id": c["concept_id"], "framework": c["framework"], "clause_id": c["clause_id"],
        "requirement_text": c["requirement_text"], "authority_level": int(c["authority_level"]), "source": c["source_url"],
        "applies_to_equipment_class": c.get("applies_to_equipment_class") or None, "applies_to_sites": [site.site_id],
        "requires_document_type": [t for t in c.get("requires_document_type", "").split("|") if t] or None,
    } for c in site.clauses]


def clashes(db, site: Site) -> list[str]:
    """Names and files another plant already holds: both are unique across every plant."""
    wanted = {a["alias"].upper(): a["canonical_asset_id"] for a in alias_rows(site)}
    held = every_row(db.table("asset_alias_map").select("alias, canonical_asset_id").order("alias"))
    out = [f"the name {r['alias']} already belongs to {r['canonical_asset_id']}" for r in held
           if wanted.get(r["alias"].upper(), r["canonical_asset_id"]) != r["canonical_asset_id"]]
    ids = {d["sha256"].lower(): site.document_id(d) for d in site.documents}
    for r in db.table("documents").select("document_id, sha256_hash").in_("sha256_hash", list(ids)).execute().data or []:
        if ids[r["sha256_hash"]] != r["document_id"]:
            out.append(f"{r['document_id']} is already the same file as {ids[r['sha256_hash']]}")
    return out


def file_document(db, settings: Settings, site: Site, doc: dict) -> dict | None:
    """Store one document. The pipeline run to start, or None when an earlier load already read it."""
    data, document_id, now = site.data(doc), site.document_id(doc), datetime.now(UTC).isoformat()
    path = f"{doc['document_type']}/{document_id}/{safe_filename(doc['file'])}"
    mime = real_type(data, doc["file"], "")
    try:
        db.vault.upload(path, data, {"content-type": mime})
    except StorageApiError as exc:
        if "already exists" not in str(exc):  # stored by an earlier load
            raise
    insert_rows(db, "documents", [{
        "document_id": document_id, "sha256_hash": doc["sha256"].lower(), "file_name": doc["file"], "file_size_bytes": len(data),
        "mime_type": mime, "document_type": doc["document_type"], "authority_level": int(doc["authority_level"]),
        "source_system": "public_record", "vault_url": f"s3://{settings.S3_VAULT_HOST.split('.')[0]}/{path}", "status": "active",
        "ingested_at": now, "ingested_by": LOADER, "occurred_at": when(doc["occurred_at"]).isoformat(),
        "access_tags": {"site_id": site.site_id, "source": {k: doc[k] for k in ("title", "publisher", "source_url", "licence")}},
    }], "document_id")
    if not db.table("document_asset_links").select("asset_id").eq("document_id", document_id).limit(1).execute().data:
        db.table("document_asset_links").insert({"document_id": document_id, "asset_id": doc["asset_id"], "linked_at": now}).execute()
    job = db.table("extraction_jobs").select("job_id, pipeline_stage").eq("document_id", document_id).order("created_at", desc=True).limit(1).execute().data
    if job and job[0]["pipeline_stage"] not in ("queued", "failed"):
        return None
    if not job:
        job = db.table("extraction_jobs").insert({"document_id": document_id, "pipeline_stage": "queued", "progress_pct": 0, "created_at": now}).execute().data
    return {"document_id": document_id, "vault_path": path, "mime_type": mime, "asset_id": doc["asset_id"],
            "document_type": doc["document_type"], "authority_level": int(doc["authority_level"]), "job_id": str(job[0]["job_id"])}


async def write_graph(settings: Settings, assets: list[dict], events: list[dict], clauses: list[dict]) -> None:
    from elasticsearch import AsyncElasticsearch
    from neo4j import AsyncGraphDatabase

    from api.services.graph import GraphService
    from scripts.seed_regulations import CYPHER

    driver = AsyncGraphDatabase.driver(settings.NEO4J_URI, auth=(settings.NEO4J_USERNAME, settings.NEO4J_PASSWORD))
    auth = {"basic_auth": (settings.ELASTICSEARCH_USERNAME, settings.ELASTICSEARCH_PASSWORD)} if settings.ELASTICSEARCH_USERNAME else {}
    es = AsyncElasticsearch(hosts=[settings.ELASTICSEARCH_URL], **auth)
    try:
        graph = GraphService(driver, settings.NEO4J_DATABASE)
        for a in assets:
            await graph.create_asset_node(a)
            await es.index(index=tenant.store_for(settings.ELASTICSEARCH_INDEX_ASSETS, "public"), id=a["asset_id"], document=a)
        for e in events:
            await graph.merge_event_node(event_id=e["event_id"], event_type=e["event_type"], occurred_at=e["occurred_at"], asset_id=e["asset_id"])
        async with driver.session(database=settings.NEO4J_DATABASE) as session:
            for c in clauses:
                await (await session.run(CYPHER, **c)).consume()
    finally:
        await es.close()
        await driver.close()


async def start_pipelines(settings: Settings, runs: list[dict]) -> None:
    from api.dependencies import get_temporal_client
    from workflows.document_pipeline import DocumentIngestionWorkflow

    client = await get_temporal_client(settings)
    for run in runs:
        await client.start_workflow(DocumentIngestionWorkflow.run, args=[run], id=f"ingest-{run['document_id']}", task_queue=settings.TEMPORAL_TASK_QUEUE)


def main() -> None:
    parser = argparse.ArgumentParser(description="Load one real plant's public record.")
    parser.add_argument("folder", help="folder under dataset/real/")
    parser.add_argument("--apply", action="store_true", help="write (also needs REAL_SITE_CONFIRM)")
    args = parser.parse_args()

    site = read(ROOT / args.folder)
    if bad := problems(site):
        raise SystemExit("\n".join([f"{len(bad)} problem(s), nothing was written:", *bad]))
    assets, aliases, events, clauses = asset_rows(site), alias_rows(site), event_rows(site), clause_rows(site)
    settings, db = Settings(), connect()
    if held := clashes(db, site):
        raise SystemExit("\n".join(["Already used by another plant, nothing was written:", *held]))
    print(f"{tenant.PUBLIC_SITES[site.site_id]}: {len(site.documents)} documents, {len(assets)} assets, {len(aliases)} names, "
          f"{len(events)} work orders ({sum(e['event_subtype'] == 'recurring' for e in events)} repeats), {len(clauses)} clauses")
    if not args.apply:
        print(f"Dry run: nothing was written. To load: REAL_SITE_CONFIRM={site.site_id} and --apply.")
        return
    if os.getenv("REAL_SITE_CONFIRM") != site.site_id:
        raise SystemExit(f"--apply needs REAL_SITE_CONFIRM={site.site_id}")

    init_stores(settings, "public")
    for row in assets:  # one by one: a child's row points at its parent's
        insert_rows(db, "assets", [row], "asset_id")
    insert_rows(db, "asset_alias_map", aliases, "alias")  # before the documents: the pipeline reads names through it
    insert_rows(db, "operational_events", events, "event_id")
    asyncio.run(write_graph(settings, assets, events, clauses))
    runs = [r for d in site.documents if (r := file_document(db, settings, site, d))]
    asyncio.run(start_pipelines(settings, runs))
    if runs:
        wait_for_pipelines(db, [r["document_id"] for r in runs])
    print(f"Loaded. {len(runs)} document(s) read now, {len(site.documents) - len(runs)} were there already.")


if __name__ == "__main__":
    main()
