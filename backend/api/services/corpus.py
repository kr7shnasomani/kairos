"""
Corpus hygiene — telling real vault documents apart from test artifacts.

WHY THIS EXISTS
  The test suite and hand-run sweeps write real rows into the vault. They carry ordinary random
  `DOC-` ids, so **only the file name identifies them**. On 2026-08-23 the active vault held 23
  real corpus documents against 85 test artifacts — 79% noise — and anything that counts or
  renders documents without excluding them is reporting test hygiene rather than the plant.

  `benchmark/run_kg_completeness.py` hit this first: linkage read 70/108 = 64% until the
  artifacts left the denominator, at which point the real figure was 18/23. The harness was
  fixed; every user-facing surface was not, which is why `GET /assets/{id}/knowledge` returned
  60 edges for EQ-101 of which ~53 pointed at `test_*` files.

  This module is the single definition. The benchmark imports it rather than keeping its own
  copy — `benchmark/` already depends on `api/`, so the direction is api → benchmark and never
  the reverse.

WHAT IS DELIBERATELY NOT EXCLUDED
  A `document_id` with **no vault row at all** is never treated as a test artifact. Promotion
  from quarantine mints `PROMOTED-<uuid>` ids for field knowledge that never had a vault
  document (`routers/governance.py`), so "not in `documents`" means "cannot classify", and the
  conservative answer is to keep it. Over-widening this predicate deletes real evidence from a
  view; under-widening merely leaves noise visible.

NEVER SILENTLY
  Callers are expected to report how many they excluded. A filter that hides its own effect is
  precisely how the linkage number was wrong for as long as it was.
"""

import asyncio
import re
from collections.abc import Collection, Iterable

import structlog

from api.services.tenant import DEMO_VISIBLE_CYPHER, SITE_PIN_CYPHER

log = structlog.get_logger(__name__)

# Documents written by the test suite and by hand during sweeps. Anchored at the start of the
# file name. `# Kairos` catches scratch files saved straight from a markdown heading.
#
# `e2e_` and `kairos_`: both name a file after *this system*
# or its test harness, never after plant equipment, and both were verified against the whole
# vault to match exactly their two targets — `e2e_shift_log.txt` and `kairos_ingest_test.pdf` —
# neither of which appears in `dataset/00_Reference/dataset_manifest.csv` or anywhere under
# `dataset/`. A `_test\.ext` stem rule was considered for the second and REJECTED: it would also
# swallow a plausible real document like `hydro_test.pdf`, and hiding plant evidence is the one
# failure this predicate must not have.
#
# Widen this ONLY with evidence: `backend/scripts/purge_test_data.py` has destroyed real
# documents once by widening a match pattern, and while this module deletes nothing, a pattern
# that swallows a real file name makes genuine evidence invisible in the UI, which is its own
# kind of data loss.
# `linked-doc-` is the integration suite's document-linking fixture (`source_system=integration_test`);
# it reached the Documents list and EQ-101's knowledge panel before being added here.
_TEST_FILENAME = re.compile(r"^(ann_test_|dbtest_|test_|e2e_|kairos_|probe|tmp|linked-doc-|# Kairos)", re.I)

# Assets registered by the test suite and by hand during QA sweeps, matched as a PREFIX on
# `asset_id`. The `ASSET-*` entries are the ids the integration suite mints — the same list
# `scripts/purge_test_data.py` holds, kept separate on purpose, because that script DELETES and
# this module only hides. `QA-TEST-` was added 2026-09-22 for the asset a manual QA sweep
# registered through the UI (`QA-TEST-155635`, "QA test pump"): verified to match 1 of the 11
# live assets and 0 of the 10 in `dataset/01_Structured_Backbone/asset_registry.csv`. That asset and
# the rest of its sweep were deleted with the owner's approval on 2026-10-17; the prefix stays as the
# naming rule for a manual sweep, so the next one is hidden without a code change.
# Same evidence bar as `_TEST_FILENAME`: hiding a real asset is the failure this must not have.
TEST_ASSET_PREFIXES = ("QA-TEST-", "ASSET-TEST-", "ASSET-DEDUP-", "ASSET-EV-", "ASSET-ACK-", "ASSET-FRESH-")

# Cypher guard for any query that lists assets bound as `a`. Filtering happens in the query, never
# after it: a Python filter on a paginated or aggregated result breaks `count` and `range`.
# ponytail: inlined rather than passed as a parameter — the prefixes are constants, and inlining
# leaves every call site's signature unchanged.
REAL_ASSET_CYPHER = (
    "NONE(p IN [" + ", ".join(f"'{p}'" for p in TEST_ASSET_PREFIXES) + "] WHERE a.asset_id STARTS WITH p)"
)


def real_assets(query, column: str):
    """PostgREST twin of `REAL_ASSET_CYPHER`: hide rows on a test asset, keep rows with no asset.

    A bare `not.like` drops NULLs, and a row with no asset is real, so the prefixes sit inside an
    `or` with `is.null`. PostgREST ANDs repeated `or` params, so this composes with `tenant.scope`.
    """
    not_test = ",".join(f"{column}.not.like.{p}*" for p in TEST_ASSET_PREFIXES)
    return query.or_(f"{column}.is.null,and({not_test})")


_TEST_ASSET_COUNT_CYPHER = (
    f"MATCH (a:Asset) WHERE NOT {REAL_ASSET_CYPHER} AND {DEMO_VISIBLE_CYPHER} "
    f"AND {SITE_PIN_CYPHER} RETURN count(a) AS n"
)


async def excluded_test_asset_count(session, site_id: str | None = None, hide_demo: bool = True) -> int:
    """How many assets `REAL_ASSET_CYPHER` hides, for a caller to report beside its own result.

    Every endpoint that applies the guard returns this as `excluded_test_assets` (see NEVER
    SILENTLY above). `site_id=None` counts across sites, matching the queries that do the same.
    """
    record = await (await session.run(_TEST_ASSET_COUNT_CYPHER, site_id=site_id, hide_demo=hide_demo)).single()
    return record["n"] if record else 0

# The query builder puts every `.in_()` value in the URL, so a huge list becomes an over-long
# query string. Asset knowledge graphs are bounded (60 edges on the largest corpus asset), but
# chunking keeps this safe for any caller.
_LOOKUP_CHUNK = 200


# Quarantine items written by `tools/e2e_flows.sh --mutate` (a deviation flag on a real asset whose
# text starts "E2E check"). Hidden on read in the review queue, never deleted. A PostgREST `like`
# pattern, so `*` is the wildcard.
TEST_QUARANTINE_CONTENT = "E2E check*"


def is_test_artifact(file_name: str | None) -> bool:
    """True when a vault file name identifies a test/sweep artifact rather than corpus evidence."""
    return bool(_TEST_FILENAME.match(file_name or ""))


def partition_test_artifacts(rows: Iterable[dict]) -> set[str]:
    """Given `documents` rows (needing `document_id` + `file_name`), return the test-artifact ids."""
    return {
        r["document_id"]
        for r in rows
        if r.get("document_id") and is_test_artifact(r.get("file_name"))
    }


UNVERIFIED_AUTHORITY = 5


def vault_authority(rows: Iterable[dict]) -> dict[str, int]:
    """Each document's authority level as its `documents` row records it.

    The search indexes (the Qdrant payload, the Elasticsearch source) hold a copy written at ingest,
    and the level decides what clears the safety gate. A copy in a hosted store is not trusted for that
    (Qdrant Cloud breach notice, 2026-12): readers of an indexed hit take the level from here, and a hit
    whose document has no row counts as `UNVERIFIED_AUTHORITY`.
    """
    return {r["document_id"]: int(r["authority_level"]) for r in rows if r.get("document_id") and r.get("authority_level")}


async def interview_material(db, documents: list[dict]) -> tuple[list[str], list[str]]:
    """(verified, unverified) document names for an interview prompt, from `GraphService.interview_documents`.
    Test artifacts and ids with no vault row are left out: neither tells an expert anything."""
    rows = await document_rows(db, [d["document_id"] for d in documents])
    artifacts = partition_test_artifacts(rows)
    names = {r["document_id"]: r["file_name"] for r in rows if r.get("file_name") and r["document_id"] not in artifacts}
    verified, unverified = [], []
    for d in documents:
        if name := names.get(d["document_id"]):
            (verified if d["verified"] else unverified).append(name)
    return verified, unverified


async def document_rows(
    db, document_ids: Collection[str], columns: str = "document_id, file_name"
) -> list[dict]:
    """`documents` rows (`document_id`, `file_name`, plus any extra `columns`) for the given ids, chunked.

    Shared by the test-artifact filter and by callers that need a readable source name, so one
    lookup serves both. Returns `[]` on any failure — callers fail open (see `partition_test_artifacts`).
    """
    ids = [d for d in dict.fromkeys(document_ids) if d]
    rows: list[dict] = []
    for start in range(0, len(ids), _LOOKUP_CHUNK):
        chunk = ids[start : start + _LOOKUP_CHUNK]
        try:
            res = await asyncio.to_thread(
                lambda c=chunk: db.table("documents")
                .select(columns)
                .in_("document_id", c)
                .execute()
            )
            rows.extend(res.data or [])
        except Exception as exc:  # noqa: BLE001 — a hygiene filter must never fail a read
            log.warning("corpus.test_artifact_lookup_failed", error=str(exc), chunk_size=len(chunk))
            return []
    return rows
