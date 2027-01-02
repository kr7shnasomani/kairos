"""
Knowledge-coverage service — what the platform actually knows, per asset.

Answers the question the deck calls a "knowledge-coverage heatmap": *where is our knowledge thin?*
Every number is read live from the stores that already own it: the graph for facts and linked documents
(the same edges the asset page and the graph view read), DSQL for quarantine. Nothing here is computed speculatively or
cached; a blank cell means "we genuinely hold nothing", which is the finding, not a rendering bug.

Deliberately read-only and model-free: no OCR, NER or embedding call is made, so this costs no
provider quota and can be refreshed as often as the page likes.
"""

from typing import Any

import structlog

from api.services.corpus import REAL_ASSET_CYPHER, document_rows, excluded_test_asset_count, partition_test_artifacts
from api.services.graph import GraphService
from api.services.tenant import DEMO_VISIBLE_CYPHER

log = structlog.get_logger(__name__)

# Authority levels 1-3 are regulatory / engineering / OEM. An asset whose knowledge is entirely
# level 4-5 (site procedure, field observation) is a real coverage weakness even when the raw
# fact count looks healthy — the same distinction the safety refusal gate turns on.
AUTHORITATIVE_LEVEL = 3


class CoverageService:
    """Composes a per-asset coverage picture across Neo4j, DSQL and the compliance layer."""

    def __init__(self, driver, database: str, db):
        self._driver = driver
        self._database = database
        self._db = db

    async def asset_coverage(self, hide_demo: bool = True) -> list[dict[str, Any]]:
        """
        One row per registered asset, counted the way the asset page and the graph count:

        - every current edge the asset holds, once per `edge_id` (re-ingesting a document writes another
          relationship with the same id, and counting those raw put the most re-ingested assets on top);
        - edges sourced from a test-artifact document left out, as `/assets/{id}/knowledge` leaves them out;
        - a fact is a claim (`GraphService.is_asserting_relationship`); a document link is counted under
          `documents`, by distinct document, never as a fact;
        - `authoritative_facts` and `verified_facts` count both kinds, since an engineering manual linked
          to the asset is exactly the authoritative source the column asks about.
        """
        rows = await self._graph_edges(hide_demo)
        doc_ids = {e["document_id"] for r in rows for e in r["edges"] if e.get("document_id")}
        artifacts = partition_test_artifacts(await document_rows(self._db, doc_ids)) if doc_ids else set()
        quarantine = self._count("quarantine_items", "asset_id", eq=("review_status", "pending"))

        out: list[dict[str, Any]] = []
        for r in rows:
            asset_id = r["asset_id"]
            edges = list({e["edge_id"]: e for e in r["edges"] if e.get("document_id") not in artifacts}.values())
            claims = [e for e in edges if GraphService.is_asserting_relationship(e.get("rel"))]
            linked = {
                e["target_doc"] for e in edges
                if e.get("target_doc") and not GraphService.is_asserting_relationship(e.get("rel"))
            }
            out.append({
                "asset_id": asset_id,
                "name": r.get("name") or asset_id,
                "equipment_class": r.get("equipment_class") or "unclassified",
                "criticality": r.get("criticality") or "unknown",
                "facts": len(claims),
                "authoritative_facts": sum(1 for e in edges if (e.get("auth") or 5) <= AUTHORITATIVE_LEVEL),
                "verified_facts": sum(1 for e in edges if e.get("ver") == "verified"),
                "documents": len(linked),
                "pending_quarantine": quarantine.get(asset_id, 0),
            })
        return out

    async def excluded_test_assets(self, hide_demo: bool = True) -> int:
        """Test assets the coverage matrix leaves out, reported beside it."""
        async with self._driver.session(database=self._database) as session:
            return await excluded_test_asset_count(session, hide_demo=hide_demo)

    async def _graph_edges(self, hide_demo: bool = True) -> list[dict[str, Any]]:
        # The asset's own current edges, the same window `get_asset_knowledge_at` reads; the
        # de-duplication on edge_id and the test-document filter happen in `asset_coverage`.
        cypher = f"""
        MATCH (a:Asset) WHERE {REAL_ASSET_CYPHER} AND {DEMO_VISIBLE_CYPHER}
          // A process unit is a grouping, not equipment: it has no manual to be missing, so it
          // would only ever read as a blind spot. The catch-all placeholder is a unit too.
          AND coalesce(a.equipment_class, '') <> 'process_unit'
        OPTIONAL MATCH (a)-[k:KNOWLEDGE_EDGE]->(t)
          WHERE datetime(k.valid_from) <= datetime()
            // Ten limits read from one manual do not make an asset better documented.
            AND k.value IS NULL
            AND (k.valid_to IS NULL OR datetime(k.valid_to) > datetime())
        WITH a, collect(CASE WHEN k IS NULL THEN null ELSE {{
            edge_id: coalesce(k.edge_id, elementId(k)), rel: k.relationship_type, auth: k.authority_level,
            ver: k.verification_status, document_id: k.document_id, target_doc: t.document_id
        }} END) AS edges
        RETURN a.asset_id AS asset_id, a.name AS name, a.equipment_class AS equipment_class,
               a.criticality AS criticality, edges
        ORDER BY a.asset_id
        """
        async with self._driver.session(database=self._database) as session:
            result = await session.run(cypher, hide_demo=hide_demo)
            return await result.data()

    def _count(self, table: str, column: str, eq: tuple[str, str] | None = None) -> dict[str, int]:
        """Group-count a DSQL table by `column`. Failures degrade to {} rather than 500 the
        whole page — a missing quarantine count should not hide the graph coverage beside it."""
        try:
            q = self._db.table(table).select(column)
            if eq:
                q = q.eq(*eq)
            counts: dict[str, int] = {}
            offset = 0
            while True:
                page = q.range(offset, offset + 999).execute().data or []
                for row in page:
                    key = row.get(column)
                    if key:
                        counts[key] = counts.get(key, 0) + 1
                if len(page) < 1000:
                    break
                offset += 1000
            return counts
        except Exception as exc:  # noqa: BLE001 - partial coverage beats no coverage
            log.warning("coverage.count_failed", table=table, error=str(exc))
            return {}
