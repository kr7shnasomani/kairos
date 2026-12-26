"""
Vector store service — Qdrant client wrapper (Layer 11: Semantic Retrieval).
"""

import uuid
from collections.abc import Awaitable, Callable
from typing import Any

import structlog
from qdrant_client import AsyncQdrantClient
from qdrant_client.models import (
    Distance,
    FieldCondition,
    Filter,
    MatchAny,
    MatchValue,
    PointStruct,
    VectorParams,
)

from api.config import Settings
from api.services import tenant

log = structlog.get_logger(__name__)

# In words: about 512 tokens a chunk, with 50 words shared by neighbours.
_CHUNK_WORDS, _CHUNK_OVERLAP = 400, 50


def chunk_words(text: str) -> list[str]:
    words = text.split()
    return [" ".join(words[i: i + _CHUNK_WORDS]) for i in range(0, len(words), _CHUNK_WORDS - _CHUNK_OVERLAP)]


class VectorStoreService:
    """
    Qdrant vector store — semantic search over extracted knowledge fragments.
    One collection, kairos_documents: document chunks for retrieval.
    """

    def __init__(self, client: AsyncQdrantClient, settings: Settings, include_demo: bool = False):
        self.client = client
        self.settings = settings
        # True only for the demo role (and for work on a showcase asset): the documents search then
        # also covers the `_demo` sibling collection, and may cover public records. Real callers never
        # see either.
        self.include_demo = include_demo

    async def ensure_collections(self) -> None:
        """Creates the Qdrant collection if it doesn't exist. Called at startup."""
        existing = await self.client.get_collections()
        collection_names = {c.name for c in existing.collections}
        collection_name = self.settings.QDRANT_COLLECTION_DOCUMENTS
        if collection_name not in collection_names:
            await self.client.create_collection(
                collection_name=collection_name,
                vectors_config=VectorParams(
                    size=self.settings.EMBEDDING_DIMENSION,
                    distance=Distance.COSINE,
                ),
            )
            log.info("qdrant.collection_created", name=collection_name)

    async def upsert(
        self,
        collection: str,
        point_id: str,
        vector: list[float],
        payload: dict[str, Any],
    ) -> None:
        """Upserts a vector point with payload metadata."""
        await self.client.upsert(
            collection_name=collection,
            points=[PointStruct(id=point_id, vector=vector, payload=payload)],
        )

    async def index_document(
        self,
        collection: str,
        document_id: str,
        text: str,
        embed: Callable[[str], Awaitable[list[float]]],
        *,
        asset_id: str | None,
        authority_level: int,
        **extra: Any,
    ) -> int:
        """Chunk, embed and store one approved text; returns the number of chunks. Point ids are derived from
        the document id, so a repeat overwrites. `extra` goes into the payload."""
        chunks = chunk_words(text)
        for idx, chunk in enumerate(chunks):
            vector = await embed(chunk)
            if not vector:
                log.warning("index_vectors.embed_failed", document_id=document_id, chunk=idx,
                            hint="Jina and Ollama both unreachable: check JINA_API_KEY and OLLAMA_BASE_URL")
                # Raise so the caller retries. Skipping the chunk let the pipeline report `complete` with zero
                # vectors: shift_log.txt lost semantic search on the 2026-09-13 reload from one transient Jina
                # failure, and nothing downstream could tell.
                raise RuntimeError(f"embedding failed for {document_id} chunk {idx}")
            await self.upsert(
                collection=collection,
                point_id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"{document_id}:{idx}")),
                vector=vector,
                payload={
                    "document_id": document_id,
                    "asset_id": asset_id,
                    "chunk_index": idx,
                    "authority_level": authority_level,
                    "is_quarantine": False,
                    # Mirrors the vault status so retrieval can drop superseded chunks without a
                    # DSQL round-trip per hit. Flipped by POST /documents/{id}/supersede.
                    "status": "active",
                    "text": chunk,
                    **extra,
                },
            )
        return len(chunks)

    async def mark_superseded(self, collection: str, document_id: str) -> None:
        """
        Flags every chunk of a document as superseded so it drops out of default retrieval.

        Payload update, never a delete: the vault is immutable and a time-travel query still
        has to be able to reach these chunks.
        """
        await self.client.set_payload(
            collection_name=collection,
            payload={"status": "superseded"},
            points=Filter(must=[FieldCondition(key="document_id", match=MatchValue(value=document_id))]),
        )

    async def document_text(self, collection: str, document_id: str, max_chars: int = 2000) -> str:
        """A document's indexed text, its chunks joined in index order, cut at `max_chars`."""
        points, _ = await self.client.scroll(
            collection_name=collection,
            scroll_filter=Filter(must=[FieldCondition(key="document_id", match=MatchValue(value=document_id))]),
            limit=50, with_payload=["text", "content", "chunk_index"],
        )
        points.sort(key=lambda p: (p.payload or {}).get("chunk_index", 0))
        return "\n".join((p.payload or {}).get("text") or (p.payload or {}).get("content") or "" for p in points)[:max_chars]

    async def search(
        self, collection: str, query_vector: list[float], limit: int = 10, public: bool | None = False, **kwargs: Any
    ) -> list[dict[str, Any]]:
        """Semantic search; for the demo role also the showcase sibling of the documents collection.

        `public`: False leaves real plants' public records out, True searches only them, None both. A search
        about one asset always uses that asset's own group.
        A sibling is queried separately and merged by score. A missing one (not loaded yet) is skipped, so
        the demo role degrades to the real data, never to an error.
        """
        if asset_id := kwargs.get("asset_id"):
            public = tenant.asset_group(asset_id) == "public"
        siblings: list[str] = []
        if self.include_demo and collection == self.settings.QDRANT_COLLECTION_DOCUMENTS:
            siblings = [g for g, wanted in (("demo", not public), ("public", public is not False)) if wanted]
        only_public = siblings == ["public"]
        hits = [] if only_public else await self._search_one(collection, query_vector, limit=limit, **kwargs)
        for group in siblings:
            try:
                hits += await self._search_one(tenant.store_for(collection, group), query_vector, limit=limit, **kwargs)
            except Exception as exc:  # noqa: BLE001 — absent until its loader has run
                log.info("qdrant.sibling_collection_unavailable", group=group, error=str(exc)[:120])
        hits.sort(key=lambda h: h["score"], reverse=True)
        return hits[:limit]

    async def _search_one(
        self,
        collection: str,
        query_vector: list[float],
        limit: int = 10,
        asset_id: str | None = None,
        authority_min: int = 5,
        include_quarantine: bool = False,
        quarantine_only: bool = False,
        include_superseded: bool = False,
        document_ids: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """
        Semantic search with optional payload filtering.
        Filters: asset_id (or one of `document_ids`, the documents the graph links to that asset),
        authority_level <= authority_min, quarantine status, document status.
        quarantine_only=True: return only quarantine items (for explicit quarantine retrieval pass).

        `include_superseded=False` (the default) drops chunks whose document has been superseded —
        ARCHITECTURE.md §8: superseded documents "never appear in default query results as if they
        were current". Callers doing a time-travel query pass True, because a document that was
        active at the as-of date is a correct hit for that date.
        """
        must_conditions = []

        if asset_id:
            asset_scope = FieldCondition(key="asset_id", match=MatchValue(value=asset_id))
            if document_ids:
                # Both keys carry a KEYWORD payload index (scripts/init_qdrant.py) — required on Cloud.
                linked = FieldCondition(key="document_id", match=MatchAny(any=document_ids))
                must_conditions.append(Filter(should=[asset_scope, linked]))
            else:
                must_conditions.append(asset_scope)
        if quarantine_only:
            must_conditions.append(FieldCondition(key="is_quarantine", match=MatchValue(value=True)))
        elif not include_quarantine:
            must_conditions.append(FieldCondition(key="is_quarantine", match=MatchValue(value=False)))

        # must_not, not must status="active": points indexed before `status` was added to the
        # payload have no such key, and Qdrant treats a missing key as non-matching. Requiring
        # "active" would silently drop every pre-existing chunk; excluding "superseded" keeps
        # them visible and still removes the ones that were explicitly closed.
        must_not_conditions = (
            [] if include_superseded
            else [FieldCondition(key="status", match=MatchValue(value="superseded"))]
        )

        query_filter = (
            Filter(must=must_conditions, must_not=must_not_conditions)
            if (must_conditions or must_not_conditions)
            else None
        )

        # The authority filter runs here, not in Qdrant: `authority_level` has no payload index, and
        # Qdrant Cloud rejects a filter on an unindexed field (see scripts/init_qdrant.py). Filtering a
        # top-`limit` window dropped authoritative chunks ranked just below it, so over-fetch first.
        # shortcut: 4x over-fetch, until an authority_level payload index exists to filter in-query.
        fetch = limit if authority_min >= 5 else limit * 4
        # qdrant-client 1.20 removed `search`; `query_points` returns the same scored points.
        results = (await self.client.query_points(
            collection_name=collection,
            query=query_vector,
            query_filter=query_filter,
            limit=fetch,
            with_payload=True,
        )).points

        return [
            {
                "point_id": str(r.id),
                "score": r.score,
                "payload": r.payload,
            }
            for r in results
            if r.payload.get("authority_level", 5) <= authority_min
        ][:limit]
