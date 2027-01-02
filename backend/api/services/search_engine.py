"""
Search engine service — Elasticsearch exact search (Layer 11).
Handles tag number, part number, document ID, and regulatory clause lookup.
"""

import re
from datetime import UTC, datetime
from typing import Any

import structlog
from elasticsearch import AsyncElasticsearch

from api.config import Settings
from api.services import tenant

log = structlog.get_logger(__name__)


# Hyphenated identifiers: document numbers, bulletins, permits, asset tags (FP-SB-2025-04, EQ-101).
_DOCUMENT_NUMBER_RE = re.compile(r"\b[A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)+\b")


class SearchEngineService:
    """
    Elasticsearch-backed exact and keyword search.
    Handles structured queries where precision matters over recall:
    - Equipment tag numbers (P-101, EQ-247)
    - Part numbers and material codes
    - Document IDs and revision references
    - Regulatory clause references (OISD-117 Clause 4.2.1)
    """

    def __init__(self, client: AsyncElasticsearch, settings: Settings, include_demo: bool = False):
        self.client = client
        self.settings = settings
        # True only for the demo role (and for work on a showcase asset): searches also cover the
        # `_demo` sibling indices, and a search may cover public records. Real callers never query them.
        self.include_demo = include_demo

    async def ensure_group_indices(self, group: str) -> None:
        """Creates the sibling indices of `group`. Called by the loaders and before such a write,
        never from `ensure_indices`, so a deploy creates nothing for them."""
        for base, mapping in (
            (self.settings.ELASTICSEARCH_INDEX_ASSETS, self._asset_mapping()),
            (self.settings.ELASTICSEARCH_INDEX_DOCUMENTS, self._document_mapping()),
        ):
            name = tenant.store_for(base, group)
            if not await self.client.indices.exists(index=name):
                await self.client.indices.create(index=name, body=mapping)
                log.info("elasticsearch.index_created", index=name)

    async def ensure_indices(self) -> None:
        """Creates ES indices with mappings if they don't exist."""
        indices = {
            self.settings.ELASTICSEARCH_INDEX_ASSETS: self._asset_mapping(),
            self.settings.ELASTICSEARCH_INDEX_DOCUMENTS: self._document_mapping(),
        }
        for index_name, mapping in indices.items():
            exists = await self.client.indices.exists(index=index_name)
            if not exists:
                await self.client.indices.create(index=index_name, body=mapping)
                log.info("elasticsearch.index_created", index=index_name)

    async def index_document(
        self, document_id: str, text: str, *, group: str | None, asset_id: str | None, title: str,
        document_type: str, authority_level: int,
    ) -> None:
        """Store one document's full text for keyword search. The id is the document's, so a repeat overwrites."""
        await self.ensure_indices()
        if group:
            await self.ensure_group_indices(group)
        await self.client.index(
            index=tenant.store_for(self.settings.ELASTICSEARCH_INDEX_DOCUMENTS, group),
            id=document_id,
            document={
                "document_id": document_id,
                "asset_id": asset_id,
                "title": title,
                "content": text,
                "document_type": document_type,
                "authority_level": authority_level,
                "status": "active",
                "ingested_at": datetime.now(UTC).isoformat(),
            },
        )

    async def texts(self, document_ids: list[str], group: str | None) -> dict[str, str]:
        """The full text of each document the index holds. One it does not hold is left out."""
        if not document_ids:
            return {}
        # A search, not an mget: the lock in front of the live store lets only a few calls through (infra/caddy/stores).
        found = await self.client.search(
            index=tenant.store_for(self.settings.ELASTICSEARCH_INDEX_DOCUMENTS, group), ignore_unavailable=True,
            body={"query": {"ids": {"values": document_ids}}, "size": len(document_ids), "_source": ["content"]},
        )
        return {h["_id"]: h["_source"].get("content") or "" for h in found["hits"]["hits"]}

    async def search(
        self,
        query: str,
        index: str | None = None,
        asset_id: str | None = None,
        limit: int = 10,
        include_superseded: bool = False,
        document_ids: list[str] | None = None,
        public: bool | None = False,
    ) -> list[dict[str, Any]]:
        """
        Exact and full-text search. Prioritizes exact tag number matches.

        With `asset_id`, a hit must be filed under that asset **or** be one of `document_ids` — the
        documents the graph links to it (see `SearchService.hybrid_search`).

        `include_superseded=False` (the default) drops superseded documents — ARCHITECTURE.md §8:
        they "never appear in default query results as if they were current". Time-travel callers
        pass True, because a document active at the as-of date is a correct hit for that date.

        `public`: False leaves real plants' public records out, True searches only them, None both. A search
        about one asset always uses that asset's own group.
        """
        if asset_id:
            public = tenant.asset_group(asset_id) == "public"
        names = [self.settings.ELASTICSEARCH_INDEX_DOCUMENTS, self.settings.ELASTICSEARCH_INDEX_ASSETS]
        if self.include_demo:
            own, records = names + [tenant.demo_store(n) for n in names], [tenant.store_for(n, "public") for n in names]
            names = records if public else own if public is False else own + records
        indices = index or ",".join(names)

        must_clauses: list[Any] = [
            {
                "multi_match": {
                    "query": query,
                    "fields": ["tag_number^3", "document_id^3", "clause_ref^3", "title^2", "content"],
                    "type": "best_fields",
                }
            }
        ]
        if asset_id:
            scope: list[Any] = [{"term": {"asset_id": asset_id}}]
            if document_ids:
                scope.append({"terms": {"document_id": document_ids}})
            must_clauses.append({"bool": {"should": scope, "minimum_should_match": 1}})

        bool_query: dict[str, Any] = {"must": must_clauses}
        # A document number in the question ("SOP-HE-GEN-11") is analysed into common tokens
        # (sop, he, gen, 11), so every procedure matched it equally and the right one could rank
        # below the top six. The exact number as a phrase lifts the document that carries it.
        numbers = sorted({m.group(0) for m in _DOCUMENT_NUMBER_RE.finditer(query) if any(c.isdigit() for c in m.group(0))})
        if numbers:
            bool_query["should"] = [
                {"match_phrase": {field: {"query": n, "boost": boost}}}
                for n in numbers for field, boost in (("title", 6), ("content", 4))
            ]
        if not include_superseded:
            # must_not, not must status=active: this query also spans kairos_assets, whose
            # documents carry no `status` field at all. Requiring "active" would exclude every
            # asset hit; excluding "superseded" leaves them untouched.
            bool_query["must_not"] = [{"term": {"status": "superseded"}}]

        body = {
            "query": {"bool": bool_query},
            "size": limit,
            # Many fragments spanning the whole doc so the snippet captures facts far from the
            # query terms (e.g. an OISD/PESO list under a "regulatory standards" header the query
            # matched), not just the top-scoring header cluster. Feeds richer context to synthesis.
            "highlight": {
                # The snippet is shown as plain text and fed to synthesis, so ES's default <em> markup
                # printed literally on every source card.
                "pre_tags": [""],
                "post_tags": [""],
                "fields": {
                    "content": {"fragment_size": 240, "number_of_fragments": 8},
                    "title": {},
                }
            },
        }

        # A search that fails raises: an empty list says that nothing is on file.
        # ignore_unavailable: the showcase indices do not exist until the showcase is loaded.
        response = await self.client.search(index=indices, body=body, ignore_unavailable=True)
        hits = response["hits"]["hits"]
        return [
            {
                "document_id": h["_source"].get("document_id"),
                "asset_id": h["_source"].get("asset_id"),
                "title": h["_source"].get("title"),
                "document_type": h["_source"].get("document_type", "unknown"),
                "snippet": " … ".join(h.get("highlight", {}).get("content", [])) or (h["_source"].get("content", "")[:220]),
                "score": h["_score"],
                "authority_level": h["_source"].get("authority_level", 5),
                "status": h["_source"].get("status", "active"),
            }
            for h in hits
        ]

    def _asset_mapping(self) -> dict:
        return {
            "mappings": {
                "properties": {
                    "asset_id": {"type": "keyword"},
                    "tag_number": {"type": "keyword"},
                    "name": {"type": "text"},
                    "equipment_class": {"type": "keyword"},
                    "site_id": {"type": "keyword"},
                }
            }
        }

    def _document_mapping(self) -> dict:
        return {
            "mappings": {
                "properties": {
                    "document_id": {"type": "keyword"},
                    "asset_id": {"type": "keyword"},
                    "title": {"type": "text"},
                    "content": {"type": "text", "analyzer": "standard"},
                    "document_type": {"type": "keyword"},
                    "authority_level": {"type": "integer"},
                    "status": {"type": "keyword"},
                    "ingested_at": {"type": "date"},
                }
            }
        }
