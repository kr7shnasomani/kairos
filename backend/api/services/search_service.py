"""
Search service — hybrid retrieval pipeline (Layer 11).
Parallel ES exact + Qdrant semantic + Neo4j graph traversal, authority re-ranked.
"""

import asyncio
import time
from datetime import datetime
from typing import Any

import structlog
from fastapi import HTTPException

from api.dsql import every_row
from api.models.document import SearchResult
from api.services.corpus import UNVERIFIED_AUTHORITY, document_rows, partition_test_artifacts, vault_authority
from api.services.field_notes import note_rows, without_item
from api.services.graph import GraphService
from api.services.llm import LLMService, query_asset_tags
from api.services.search_engine import SearchEngineService
from api.services.tags import mentions
from api.services.tenant import asset_group
from api.services.timeline import as_utc
from api.services.vector_store import VectorStoreService

log = structlog.get_logger(__name__)

# Reciprocal Rank Fusion constant. 60 is the value from the original Cormack et al.
# paper and the de-facto default; it damps the gap between rank 1 and rank 2 so a
# single source cannot dominate the fused ordering on its own.
_RRF_K = 60

# Confirmed aliases change only when a human confirms one, so a short cache keeps a DSQL round
# trip off every search. ponytail: process-local TTL, stale for at most this long after a confirm.
_ALIAS_TTL_SECONDS = 60.0
_alias_cache: tuple[float, list[dict[str, str]]] = (0.0, [])


def expand_query_aliases(query: str, aliases: list[dict[str, str]]) -> str:
    """Append the canonical asset id for every confirmed alias the query names.

    Documents are indexed under the canonical id ("EQ-101"), while people ask with the name they
    use on site ("P-101", "Feed Pump A", "the old Fischer"). Without this, exact match finds nothing
    and the answer is built from whatever semantic search happens to return. The original wording is
    kept so nothing the user typed stops matching; matching is whole-phrase and case-insensitive.
    """
    canonical: list[str] = []
    upper = query.upper()
    for row in aliases:
        alias, target = row.get("alias") or "", row.get("canonical_asset_id") or ""
        if not alias or not target or target in canonical:
            continue
        if mentions(upper, alias.upper()) and not mentions(upper, target.upper()):
            canonical.append(target)
    return f"{query} {' '.join(canonical)}" if canonical else query


class SearchService:
    site_id: str | None = None

    def __init__(
        self,
        graph: GraphService,
        vector: VectorStoreService,
        engine: SearchEngineService,
        llm: LLMService,
        db: Any = None,
        site_id: str | None = None,
    ):
        """`site_id` is the plant of the person who asks: two plants both have a P-101, and they mean their own."""
        self.site_id = site_id
        self.graph = graph
        self.vector = vector
        self.engine = engine
        self.llm = llm
        # Optional: without it, test-artifact filtering below is skipped (fails open, same as
        # corpus.document_rows itself) rather than breaking callers that predate this param.
        self.db = db

    async def hybrid_search(
        self,
        query: str,
        collection: str,
        asset_id: str | None,
        authority_min: int,
        include_quarantine: bool,
        as_of: datetime | None,
        limit: int,
        one_group: bool = False,
    ) -> list[SearchResult]:
        """
        Parallel retrieval from ES + Qdrant + Neo4j.
        Deduplicates by document_id (lowest authority_level wins, then highest score).
        Keeps the `limit` most relevant, ordered authority_level ASC, relevance_score DESC.

        `one_group` is for an answer: the hits come from public records of real plants or from everything
        else, never both, so an invented document can never support a statement about a real plant.
        """
        aliases = await self.confirmed_aliases()
        query = expand_query_aliases(query, aliases)
        query_vector = await self.llm.embed(query, task="retrieval.query")

        # Time-travel: a document superseded *today* was the current one at an earlier as_of, so the
        # indexes must return it. Which ones really were current then is decided below, from the vault.
        include_superseded = as_of is not None
        # Time-travel also drops documents dated after `as_of` (below, before fusion), so ask each
        # text search for more than `limit` or the filter can leave too few to rank.
        # shortcut: fixed 3x over-fetch, until the indexes carry a document date to filter in-query.
        fetch = limit * 3 if as_of is not None else limit

        # A document is indexed under one primary `asset_id`, but often concerns several assets: the
        # EQ-1xx work-order CSV is filed under EQ-102 yet holds EQ-101's own seal-failure history, and
        # SOP-HE-GEN-11 is filed under no asset at all. The graph already links every asset a document
        # speaks about, so resolve those links first and let the text searches match either.
        # ponytail: one Neo4j round trip before the parallel searches, instead of a second search pass.
        graph_raw: list[dict[str, Any]] = []
        linked_ids: list[str] = []
        if asset_id:
            try:
                graph_raw = await self.graph.get_asset_knowledge_at(asset_id, as_of=as_of, authority_min=authority_min)
            except Exception as e:  # noqa: BLE001 — one of three sources; degrade to primary-asset scope
                log.error("search.graph_failed", error=str(e))
            linked_ids = sorted({d for h in graph_raw if (d := (h.get("edge") or {}).get("document_id"))})

        def text_searches(public: bool | None) -> list[Any]:
            return [
                self.engine.search(
                    query, asset_id=asset_id, limit=fetch, include_superseded=include_superseded,
                    document_ids=linked_ids, public=public,
                ),
                self.vector.search(
                    collection, query_vector, limit=fetch, asset_id=asset_id,
                    authority_min=authority_min, include_superseded=include_superseded,
                    document_ids=linked_ids, public=public,
                ),
            ]

        public = self._public_records(query, asset_id, aliases, one_group)
        coros = text_searches(False if public == "ask" else public)
        if include_quarantine:
            coros.append(
                self.vector.search(
                    collection, query_vector, limit=fetch, asset_id=asset_id,
                    authority_min=authority_min, quarantine_only=True,
                    include_superseded=include_superseded, document_ids=linked_ids,
                )
            )

        gathered = await asyncio.gather(*coros, *(text_searches(True) if public == "ask" else ()), return_exceptions=True)
        if public == "ask":
            # The question names no equipment, so the closest passage decides which group it is about.
            *gathered, es_public, qdrant_public = gathered
            if self._best(qdrant_public) > self._best(gathered[1]):
                gathered[:2] = es_public, qdrant_public

        es_raw = gathered[0] if not isinstance(gathered[0], Exception) else []
        qdrant_raw = gathered[1] if not isinstance(gathered[1], Exception) else []

        quarantine_raw: list[dict[str, Any]] = []
        if include_quarantine:
            quarantine_raw = gathered[2] if not isinstance(gathered[2], Exception) else []

        if isinstance(gathered[0], Exception):
            log.error("search.es_failed", error=str(gathered[0]))
        if isinstance(gathered[1], Exception):
            log.error("search.qdrant_failed", error=str(gathered[1]))

        # Test-artifact filtering — MUST happen before _fuse truncates to `limit`, not after.
        # The graph source in particular returns one hit per DOCUMENTED_BY edge with no
        # relevance signal of its own beyond RRF rank, so on an asset with many test-sweep
        # edges (see services/corpus.py's module docstring) it was filling every result slot
        # with content-free "documented by" stubs before real evidence was ever ranked.
        vault: dict[str, dict[str, Any]] = {}
        if self.db is not None:
            all_ids = (
                [h.get("document_id") for h in es_raw]
                + [h.get("payload", {}).get("document_id") for h in qdrant_raw]
                + [h.get("edge", {}).get("document_id") for h in graph_raw]
                + [h.get("payload", {}).get("document_id") for h in quarantine_raw]
            )
            rows = await document_rows(self.db, all_ids, columns="document_id, file_name, occurred_at, authority_level, status")
            rows += await note_rows(self.db, all_ids)
            vault = {r["document_id"]: r for r in rows}
            # The level that ranks a hit and clears the safety gate is the vault's, never the index copy's;
            # a hit with no row is unverified. Graph hits keep their edge's own level (Neo4j, not an index).
            levels = vault_authority(rows)
            # A field note is a source only while its item reads promoted (`note_rows`).
            withdrawn = without_item(all_ids, rows)
            es_raw = [h for h in es_raw if h.get("document_id") not in withdrawn]
            qdrant_raw = [h for h in qdrant_raw if (h.get("payload") or {}).get("document_id") not in withdrawn]
            graph_raw = [h for h in graph_raw if (h.get("edge") or {}).get("document_id") not in withdrawn]
            es_raw = [
                {**h, "authority_level": lvl}
                for h in es_raw
                if (lvl := levels.get(h.get("document_id"), UNVERIFIED_AUTHORITY)) <= authority_min
            ]
            qdrant_raw, quarantine_raw = (
                [
                    {**h, "payload": {**(h.get("payload") or {}), "authority_level": lvl}}
                    for h in hits
                    if (lvl := levels.get((h.get("payload") or {}).get("document_id"), UNVERIFIED_AUTHORITY)) <= authority_min
                ]
                for hits in (qdrant_raw, quarantine_raw)
            )
            artifact_ids = partition_test_artifacts(rows)
            # The text searches ignore `as_of`, so a question "as of 2024" could cite a 2025
            # bulletin. Time-travel drops documents whose own date (`documents.occurred_at`) is after
            # it. An undated document is kept: unknown is not "later".
            later_ids: set[str] = set()
            # A replaced document is not evidence, whatever status its index copy carries. A past date
            # brings back only the versions that were still current on it.
            replaced_ids = {r["document_id"] for r in rows if r.get("status") == "superseded"}
            if as_of is not None:
                cutoff = as_utc(as_of)
                later_ids = {r["document_id"] for r in rows if (d := as_utc(r.get("occurred_at"))) and d > cutoff}
                replaced_ids -= await self._replaced_after(replaced_ids, cutoff)
            excluded_ids = artifact_ids | later_ids | replaced_ids
            if excluded_ids:
                before = len(es_raw) + len(qdrant_raw) + len(graph_raw) + len(quarantine_raw)
                es_raw = [h for h in es_raw if h.get("document_id") not in excluded_ids]
                qdrant_raw = [h for h in qdrant_raw if h.get("payload", {}).get("document_id") not in excluded_ids]
                graph_raw = [h for h in graph_raw if h.get("edge", {}).get("document_id") not in excluded_ids]
                quarantine_raw = [
                    h for h in quarantine_raw if h.get("payload", {}).get("document_id") not in excluded_ids
                ]
                after = len(es_raw) + len(qdrant_raw) + len(graph_raw) + len(quarantine_raw)
                log.info("search.documents_excluded", hits_removed=before - after, remaining=after,
                         test_artifacts=len(artifact_ids), dated_after_as_of=len(later_ids), replaced=len(replaced_ids))

        results = self._fuse(
            [
                self._normalize_es(es_raw),
                self._normalize_qdrant(qdrant_raw, is_quarantine=False),
                self._normalize_graph(self._rankable_graph_hits(graph_raw, es_raw, qdrant_raw), asset_id),
                self._normalize_qdrant(quarantine_raw, is_quarantine=True),
            ],
            limit,
            asset_id=asset_id,
        )
        # "Nothing found" is only true when both text searches looked. shortcut: with one of them down and hits from
        # the other, the answer does not say that it is incomplete, until the pages have a place for it.
        if not results and (failed := [g for g in gathered[:2] if isinstance(g, Exception)]):
            raise HTTPException(503, "Search is not available right now, so nothing could be looked up. Try again in a minute.") from failed[0]
        # The indexes carry the document id as the title, so a cited source read "DOC-KUXNJRUQYXYQ".
        # The vault file name is already in hand from the artifact lookup above — no extra query.
        # Status and date come from the same row: the index copy of either can be stale or missing.
        for r in results:
            row = vault.get(r.document_id, {})
            if row.get("file_name") and (not r.title or r.title == r.document_id):
                r.title = row["file_name"]
            r.status = row.get("status") or r.status
            r.occurred_at = row.get("occurred_at")
        return results

    def _public_records(
        self, query: str, asset_id: str | None, aliases: list[dict[str, str]], one_group: bool
    ) -> bool | str | None:
        """Which text stores to search: False leaves public records of real plants out, True searches only them,
        None both, "ask" each on its own so the caller can pick. Nothing extra runs while none is loaded."""
        if asset_id:
            return asset_group(asset_id) == "public"
        public = {a["canonical_asset_id"].upper() for a in aliases if asset_group(a.get("canonical_asset_id")) == "public"}
        if not public or not self.vector.include_demo:
            return False
        if not one_group:
            return None
        named = query_asset_tags(query, aliases)
        if named & public:
            return True
        return False if named else "ask"

    @staticmethod
    def _best(hits: Any) -> float:
        """The top score of a semantic search; a failed or empty one never wins."""
        return hits[0]["score"] if isinstance(hits, list) and hits else float("-inf")

    async def _replaced_after(self, superseded: set[str], cutoff: datetime) -> set[str]:
        """The superseded documents that were still current at `cutoff`: their replacement is dated later.

        The replacement points at the old version (`version_chain`). Its own date decides, or the day it
        was filed when it has none. No replacement found, or a failed lookup, proves nothing, so the old
        version stays out: a missing source is safer than an outdated limit given as current.
        shortcut: a document that replaces two keeps only the last pointer, until the vault stores a list.
        """
        if not superseded:
            return set()
        try:
            res = await asyncio.to_thread(
                lambda: self.db.table("documents")
                .select("version_chain, occurred_at, ingested_at")
                .in_("version_chain", sorted(superseded))
                .execute()
            )
        except Exception as exc:  # noqa: BLE001 (search still answers, without the old versions)
            log.warning("search.replacement_lookup_failed", error=str(exc))
            return set()
        replaced_on = {
            r["version_chain"]: as_utc(r.get("occurred_at") or r.get("ingested_at")) for r in res.data or []
        }
        return {d for d, when in replaced_on.items() if when and when > cutoff}

    async def confirmed_aliases(self) -> list[dict[str, str]]:
        """The equipment register: confirmed alias → canonical rows, and every asset id under itself, cached.
        Fails open to no expansion, never to an error."""
        global _alias_cache
        if self.db is None:
            return []
        fetched_at, rows = _alias_cache
        if time.monotonic() - fetched_at < _ALIAS_TTL_SECONDS:
            return self._at_my_plant(rows)
        try:
            named, assets = await asyncio.gather(
                asyncio.to_thread(every_row, self.db.table("asset_alias_map").select("alias, canonical_asset_id")
                                  .eq("confirmed", True).order("alias")),
                asyncio.to_thread(every_row, self.db.table("assets").select("asset_id, site_id, tag_number").order("asset_id")),
            )
            rows = named + [{"alias": a["asset_id"], "canonical_asset_id": a["asset_id"]} for a in assets] + [
                {"alias": a["tag_number"], "canonical_asset_id": a["asset_id"], "site_id": a["site_id"]} for a in assets if a.get("tag_number") and a.get("site_id")]
        except Exception as exc:  # noqa: BLE001 — search must still answer without aliases
            log.warning("search.alias_lookup_failed", error=str(exc))
            return self._at_my_plant(rows)
        _alias_cache = (time.monotonic(), rows)
        return self._at_my_plant(rows)

    def _at_my_plant(self, rows: list[dict[str, str]]) -> list[dict[str, str]]:
        """The register with the tags of the asker's own plant before any other meaning of the same name. A tag that two
        machines of one plant carry stays a name of equipment and means neither: the limit of the first was the answer for both."""
        carried: dict[tuple[str, str], set[str]] = {}
        for r in rows:
            if r.get("site_id") and self.site_id in (None, r["site_id"]):
                carried.setdefault((r["site_id"], r["alias"].upper()), set()).add(r["canonical_asset_id"])
        own = {tag: tag if len(ids) > 1 else next(iter(ids)) for (_, tag), ids in carried.items() if self.site_id or len(ids) > 1}
        return [{"alias": tag, "canonical_asset_id": asset} for tag, asset in own.items()] + [
            r for r in rows if not r.get("site_id") and r["alias"].upper() not in own]

    def _fuse(
        self, ranked_lists: list[list[SearchResult]], limit: int, asset_id: str | None = None
    ) -> list[SearchResult]:
        """
        Reciprocal Rank Fusion across the retrieval sources, then relevance picks the `limit` documents and authority-first ordering presents them.

        RRF replaces a direct comparison of ES relevance against Qdrant cosine similarity:
        those are different scales (BM25 is unbounded, cosine is 0–1), so comparing them
        numerically ranked by whichever source happened to emit bigger numbers. RRF uses
        each source's *rank*, which is scale-free, and rewards documents that more than one
        source agrees on.

        Authority stays the primary *ordering* key — a regulatory source outranking a field
        observation is a deliberate safety property, not a relevance artefact. RRF decides
        order *within* an authority level, which is where the scale bug actually did damage, and
        which documents are kept at all.
        """
        fused: dict[str, float] = {}
        best: dict[str, SearchResult] = {}

        for results in ranked_lists:
            # Each source ranks documents, not chunks: a long document used to collect a score for every
            # chunk that matched, and beat a short one that answered better.
            ranks: dict[str, int] = {}
            for r in results:
                if not r.document_id:
                    continue
                ranks.setdefault(r.document_id, len(ranks) + 1)
                best[r.document_id] = self._better(best.get(r.document_id), r)
            for document_id, rank in ranks.items():
                fused[document_id] = fused.get(document_id, 0.0) + 1.0 / (_RRF_K + rank)

        # Which documents make the cut is decided by relevance; authority only orders the ones that did.
        # Cutting after an authority sort let a dozen manuals and procedures of a well-documented asset fill
        # the window and push out the one record that answered the question (its dated failure history, an
        # L5 card, sat 8th of 9 and never reached synthesis although it was the second most relevant).
        # Within an authority level the queried asset's own documents come before documents that are only
        # graph-linked to it (filed under another asset, or none): benchmark Q36.
        kept = sorted(best.values(), key=lambda x: -fused.get(x.document_id, 0.0))[:limit]
        ranked = sorted(
            kept,
            key=lambda x: (x.authority_level, bool(asset_id) and x.asset_id != asset_id, -fused.get(x.document_id, 0.0)),
        )
        for r in ranked:
            r.relevance_score = round(fused.get(r.document_id, 0.0), 6)
        return ranked

    @staticmethod
    def _better(existing: SearchResult | None, candidate: SearchResult) -> SearchResult:
        """
        Picks the representative record for a document seen by several sources.

        Lowest authority_level wins (most authoritative). Text is merged rather than
        dropped: collapsing duplicates by document_id used to discard the losing record's
        snippet, so a semantic chunk containing the answer could be replaced by an ES hit
        with a shorter excerpt — and synthesis then never saw the fact.
        """
        if existing is None:
            return candidate

        winner, loser = (
            (candidate, existing) if candidate.authority_level < existing.authority_level else (existing, candidate)
        )
        # Keep the longest available snippet and any title/vault_url either side resolved.
        if len(loser.snippet or "") > len(winner.snippet or ""):
            winner.snippet = loser.snippet
        winner.title = winner.title or loser.title
        winner.vault_url = winner.vault_url or loser.vault_url
        # Surfaced by more than one method — record it rather than hiding one.
        if loser.retrieval_method not in winner.retrieval_method:
            winner.retrieval_method = f"{winner.retrieval_method}+{loser.retrieval_method}"
        winner.is_quarantine = winner.is_quarantine and loser.is_quarantine
        return winner

    def _normalize_es(self, hits: list[dict]) -> list[SearchResult]:
        return [
            SearchResult(
                document_id=h.get("document_id") or "",
                asset_id=h.get("asset_id"),
                document_type=h.get("document_type", "unknown"),
                title=h.get("title") or "",
                snippet=h.get("snippet") or "",
                authority_level=h.get("authority_level", 5),
                # Real indexed status, not a hardcoded "active" — a superseded document reached
                # via time-travel must say so rather than presenting itself as current.
                status=h.get("status") or "active",
                relevance_score=float(h.get("score") or 0),
                retrieval_method="exact",
                is_quarantine=False,
            )
            for h in hits
        ]

    def _normalize_qdrant(self, hits: list[dict], is_quarantine: bool) -> list[SearchResult]:
        return [
            SearchResult(
                document_id=p.get("document_id") or "",
                asset_id=p.get("asset_id"),
                document_type=p.get("document_type", "unknown"),
                title="",
                snippet=(p.get("text") or "")[:1800],  # full semantic chunk so synthesis sees facts not near the query terms
                authority_level=p.get("authority_level", 5),
                status=p.get("status") or "active",
                relevance_score=float(h.get("score") or 0),
                retrieval_method="semantic",
                is_quarantine=is_quarantine,
            )
            for h in hits
            for p in [h.get("payload", {})]
        ]

    @staticmethod
    def _rankable_graph_hits(graph_raw: list[dict], es_raw: list[dict], qdrant_raw: list[dict]) -> list[dict]:
        """Graph hits that may compete for a result slot.

        A provenance edge (`GraphService.NON_ASSERTING_RELATIONSHIPS`: "EQ-101 documented by X") states
        no fact, so on its own it renders a content-free stub that ranks by the *edge's* authority. Once
        extraction linked every document an asset is mentioned in, a level-1 regulation stub and level-4
        PTW/checklist stubs filled the top of an EQ-101 search and pushed the asset's own closeout form —
        the document holding the answer — out of the limit (benchmark Q14, Q15, 2026-09-13). Such an
        edge still widens the text-search scope (`linked_ids`) and still boosts a document that text
        search also found; it just never takes a slot by itself.
        """
        text_ids = {h.get("document_id") for h in es_raw} | {(h.get("payload") or {}).get("document_id") for h in qdrant_raw}
        return [
            h for h in graph_raw
            if (h.get("edge") or {}).get("relationship_type") not in GraphService.NON_ASSERTING_RELATIONSHIPS
            or (h.get("edge") or {}).get("document_id") in text_ids
        ]

    def _normalize_graph(self, hits: list[dict], asset_id: str | None) -> list[SearchResult]:
        return [
            SearchResult(
                document_id=edge.get("document_id") or "",
                asset_id=asset_id,
                document_type=target.get("document_type", "unknown"),
                # A graph-only hit's target node often carries no `title` property (assets,
                # concepts, and some Document nodes never got one set). "" used to flow straight
                # through every caller's `title ?? fallback` — `??` only catches null/undefined,
                # not empty string — leaving copilot source cards with a blank line where the
                # title belongs. document_id is always present and is what every other retrieval
                # method already falls back to.
                title=target.get("title") or edge.get("document_id") or "",
                # A graph hit used to carry snippet="" — it entered the ranking but gave
                # synthesis nothing to read, so a fact that existed only as an edge was
                # invisible to the answer. Render the relationship as text instead.
                snippet=self._edge_snippet(edge, target, asset_id),
                # A fact a reviewer rejected vouches for nothing.
                authority_level=UNVERIFIED_AUTHORITY if edge.get("verification_status") == "disputed" else edge.get("authority_level", 5),
                status="active",  # replaced by the vault row's status in `hybrid_search`
                relevance_score=float(edge.get("confidence") or 0.5),
                retrieval_method="graph",
                is_quarantine=edge.get("verification_status") != "verified",
            )
            for h in hits
            for edge in [h.get("edge", {})]
            for target in [h.get("target", {})]
        ]

    @staticmethod
    def _edge_snippet(edge: dict[str, Any], target: dict[str, Any], asset_id: str | None) -> str:
        """Renders a knowledge edge as a readable fact line for the synthesis context."""
        relationship = str(edge.get("relationship_type") or "related to").replace("_", " ").lower()
        label = (
            target.get("title")
            or target.get("label")
            or target.get("tag_number")
            or target.get("document_id")
            or target.get("concept_id")
            or "unnamed entity"
        )
        parts = [f"{asset_id or 'Asset'} {relationship} {label}."]
        if edge.get("valid_from"):
            parts.append(f"Valid from {edge['valid_from']}.")
        if edge.get("verification_status"):
            parts.append(f"Verification: {edge['verification_status']}.")
        if edge.get("confidence") is not None:
            parts.append(f"Confidence {edge['confidence']}.")
        return " ".join(parts)
