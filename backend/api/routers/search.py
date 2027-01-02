"""
Search router — Layer 11: Reasoning and Synthesis Layer.
Hybrid retrieval: exact match (ES) + semantic vector (Qdrant) + graph traversal (Neo4j).
"""

import asyncio
import json
from datetime import timedelta

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse

from api.dependencies import (
    CurrentUserDep,
    DbDep,
    ElasticsearchDep,
    Neo4jDep,
    QdrantDep,
    SettingsDep,
    demo_llm_budget,
    demo_search_cap,
    site_scope,
)
from api.models.document import (
    AnswerFeedbackRequest,
    RCAPackRequest,
    RCAPackResponse,
    SearchResponse,
    SynthesizeRequest,
    SynthesizeResponse,
)
from api.routers.assets import parse_as_of, scoped_asset
from api.services import tenant
from api.services.corpus import UNVERIFIED_AUTHORITY, document_rows, partition_test_artifacts, vault_authority
from api.services.field_notes import approved_hits, note_rows
from api.services.graph import GraphService
from api.services.llm import (
    SAFETY_CRITICAL_CATEGORIES,
    LLMService,
    disclosed_sources,
    query_asset_tags,
    rca_refusal,
    valid_citations,
)
from api.services.old_values import quoted_old_values
from api.services.ot_readings import operating_conditions
from api.services.rca_agent import RcaAgent
from api.services.search_engine import SearchEngineService
from api.services.search_service import SearchService
from api.services.timeline import as_utc, merge_timeline, rca_window_end
from api.services.topology import fixture_document_ids, fixture_exclusions, trusted_topology
from api.services.vector_store import VectorStoreService

log = structlog.get_logger(__name__)

router = APIRouter()


async def pending_moc_warnings(db, sources: list[dict]) -> list[dict]:
    """
    Engineering-track conflicts nobody has settled yet, for any asset cited in an answer.

    ARCHITECTURE.md Layer 7 and Flow C both require it: while a parameter conflict is in the MoC
    queue the canonical graph is deliberately NOT updated, so an answer drawn from that asset is
    reporting a value that is under formal dispute. Without this the user sees a confident answer
    and no indication that engineering is actively resolving a contradiction on it.

    Returns [] on any lookup failure — a warning that cannot be fetched must not take the answer
    down with it, but the failure is logged rather than hidden.
    """
    asset_ids = sorted({s.get("asset_id") for s in sources if s.get("asset_id")})
    if not asset_ids:
        return []
    try:
        conflicts = await asyncio.to_thread(
            lambda: db.table("knowledge_conflicts")
            .select("conflict_id, asset_id, parameter, severity, sla_deadline")
            # `open` too: a rejected change puts the conflict back to open, and the sources still disagree.
            .eq("track", "engineering").in_("status", ["open", "pending_moc"])
            .in_("asset_id", asset_ids)
            .execute()
        )
        rows = conflicts.data or []
        if not rows:
            return []

        # Identify the MoC "by number" — moc_items.conflict_id is the link.
        mocs = await asyncio.to_thread(
            lambda: db.table("moc_items")
            .select("moc_id, conflict_id, status")
            .in_("conflict_id", [r["conflict_id"] for r in rows])
            .execute()
        )
        by_conflict = {m["conflict_id"]: m for m in (mocs.data or [])}
    except Exception as exc:  # noqa: BLE001
        log.warning("synthesis.pending_moc_lookup_failed", error=str(exc))
        return []

    return [
        {
            "conflict_id": r["conflict_id"],
            "asset_id": r["asset_id"],
            "parameter": r["parameter"],
            "severity": r["severity"],
            "moc_id": (by_conflict.get(r["conflict_id"]) or {}).get("moc_id"),
            "moc_status": (by_conflict.get(r["conflict_id"]) or {}).get("status"),
        }
        for r in rows
    ]


@router.get("/", dependencies=[Depends(demo_search_cap)], response_model=SearchResponse, summary="Hybrid knowledge search")
async def search(
    settings: SettingsDep,
    current_user: CurrentUserDep,
    driver: Neo4jDep,
    qdrant: QdrantDep,
    es: ElasticsearchDep,
    db: DbDep,
    q: str = Query(..., max_length=2000, description="Natural language or structured query"),
    asset_id: str | None = Query(None, description="Scope search to a specific asset"),
    authority_min: int = Query(5, ge=1, le=5, description="Minimum authority level to include (1=Regulatory only, 5=all)"),
    include_quarantine: bool = Query(False, description="Include unverified quarantine layer items"),
    as_of: str | None = Query(None, description="ISO8601 timestamp for time-travel search"),
    limit: int = Query(10, ge=1, le=50),
) -> SearchResponse:
    """
    Hybrid retrieval using three parallel methods:
    1. Exact match (ES) — tag numbers, part numbers, clause refs, document IDs
    2. Semantic vector search (Qdrant) — conceptual queries
    3. Graph traversal (Neo4j) — relationship and time-travel queries (requires asset_id)

    Results are authority-ranked: regulatory requirements (level 1) outrank field observations (level 5).
    Phase 1: retrieval only. synthesis=None until Phase 2.
    """
    as_of_dt = parse_as_of(as_of)
    if asset_id:
        # The graph arm reads that asset's facts directly, so the asset must be one the caller may see:
        # a site-pinned role could otherwise read another site's (or, with the showcase hidden, the
        # showcase plant's) graph by naming it. Same 404 as every asset route.
        await scoped_asset(GraphService(driver, settings.NEO4J_DATABASE), asset_id, current_user)

    svc = SearchService(
        graph=GraphService(driver, settings.NEO4J_DATABASE),
        vector=VectorStoreService(qdrant, settings, include_demo=tenant.sees_showcase(current_user)),
        engine=SearchEngineService(es, settings, include_demo=tenant.sees_showcase(current_user)),
        llm=LLMService(settings),
        db=db,
        site_id=(current_user or {}).get("site_id"),
    )
    results = await svc.hybrid_search(
        query=q,
        collection=settings.QDRANT_COLLECTION_DOCUMENTS,
        asset_id=asset_id,
        authority_min=authority_min,
        include_quarantine=include_quarantine,
        as_of=as_of_dt,
        limit=limit,
    )

    # The same lookup gives the site pin and the "view source" links.
    results, vault_map = await _site_visible(results, db, current_user)
    for r in results:
        r.vault_url = vault_map.get(r.document_id)

    methods = sorted({r.retrieval_method for r in results})
    return SearchResponse(
        query=q,
        results=results,
        total=len(results),
        retrieval_methods=methods,
        pending_moc=await pending_moc_warnings(db, [{"asset_id": r.asset_id} for r in results]),
    )


@router.get("/assets/{asset_id}", dependencies=[Depends(demo_search_cap)], summary="Search within a specific asset's knowledge")
async def search_asset(
    asset_id: str,
    current_user: CurrentUserDep,
    driver: Neo4jDep,
    qdrant: QdrantDep,
    es: ElasticsearchDep,
    settings: SettingsDep,
    db: DbDep,
    q: str = Query(..., max_length=2000),
    limit: int = Query(10, ge=1, le=50),
) -> SearchResponse:
    """Asset-scoped hybrid search: the main search with asset_id locked."""
    # Same site check as GET /search/?asset_id=: without it a site-pinned role could read another
    # site's documents and graph by naming one of its assets.
    await scoped_asset(GraphService(driver, settings.NEO4J_DATABASE), asset_id, current_user)
    svc = SearchService(
        graph=GraphService(driver, settings.NEO4J_DATABASE),
        vector=VectorStoreService(qdrant, settings, include_demo=tenant.sees_showcase(current_user)),
        engine=SearchEngineService(es, settings, include_demo=tenant.sees_showcase(current_user)),
        llm=LLMService(settings),
        db=db,
        site_id=(current_user or {}).get("site_id"),
    )
    results = await svc.hybrid_search(
        query=q,
        collection=settings.QDRANT_COLLECTION_DOCUMENTS,
        asset_id=asset_id,
        authority_min=5,
        include_quarantine=False,
        as_of=None,
        limit=limit,
    )
    results, _ = await _site_visible(results, db, current_user)
    methods = sorted({r.retrieval_method for r in results})
    return SearchResponse(
        query=q,
        results=results,
        total=len(results),
        retrieval_methods=methods,
        pending_moc=await pending_moc_warnings(db, [{"asset_id": asset_id}]),
    )


_TOPOLOGY_EVIDENCE_CATEGORIES = {"isolation_interlock_sequence"}


async def _verified_topology_evidence(
    query: str, graph: GraphService, aliases: list[dict[str, str]] | None = None, db=None,
    user: dict | None = None,
) -> list[dict]:
    """Engineer-verified P&ID elements for the assets the query names, as gate-eligible evidence.

    Layer 3 → Layer 11. An isolation question ("which valves make up the isolation boundary for
    V-247?") is answerable from the drawing, but retrieval only ever returned *documents* — so the
    best available evidence was the authority-4 site PTW, the gate correctly refused it, and the
    verified drawing sat unused in the graph. That was a wiring gap presenting as a safety refusal.

    Two properties make this safe to admit:

    - **Verified only.** `get_verified_topology_for_asset` returns nothing that an engineer has not
      confirmed element-by-element, so an unverified vision reading can never reach the gate.
    - **The edge's own authority, not an invented one.** `authority_level` and `confidence` are
      read off the `CONTAINS_TOPOLOGY_ELEMENT` edge. Topology does not get a privileged authority
      for being topology; it clears the gate only if the edge it came from already would.

    `asset_id` is set to the queried tag so `_authority_candidates`' same-asset filter matches, and
    `relevance_score` is set high because this evidence was selected *by* asset rather than ranked
    into position — an item with no score would drop the whole context out of the scored branch.
    """
    tags = query_asset_tags(query, aliases)
    if not tags:
        return []
    results = await asyncio.gather(
        *[graph.get_verified_topology_for_asset(
            t, aliases=[a["alias"] for a in aliases or [] if a["canonical_asset_id"] == t]
        ) for t in sorted(tags)],
        return_exceptions=True,
    )
    pinned = site_scope(user, None) if user else None
    evidence: list[dict] = []
    for tag, found in zip(sorted(tags), results, strict=False):
        if isinstance(found, Exception):
            log.warning("synthesis.topology_evidence_failed", asset=tag, error=str(found))
            continue
        if user and tenant.asset_group(tag) and tenant.hides_demo(user):
            continue
        # If we cannot tell which drawings may be trusted, none goes in (fail closed).
        rows = await trusted_topology(db, tag, found) if db is not None else None
        if rows is None:
            log.warning("synthesis.topology_evidence_skipped", asset=tag, reason="drawing lookup unavailable")
            continue
        for r in rows:
            if user and not tenant.on_visible_site(user, r.get("site_id"), pinned):
                continue
            label = r.get("label") or r.get("element_id")
            element_type = (r.get("element_type") or "element").replace("_", " ").rstrip("s")
            evidence.append({
                "document_id": r.get("document_id"),
                "asset_id": tag,
                "authority_level": r.get("authority_level"),
                "confidence": r.get("confidence"),
                "relevance_score": 1.0,
                "verification_status": r.get("verification_status"),
                "source_type": "verified_pid_topology",
                "title": f"P&ID topology, {label} ({element_type})",
                "content": (
                    f"{element_type.capitalize()} {label} appears on the P&ID drawing containing "
                    f"{tag}, engineer-verified by {r.get('verified_by') or 'unknown'}."
                ),
            })
    if evidence:
        log.info("synthesis.topology_evidence_added", assets=sorted(tags), elements=len(evidence))
    return evidence


def _alias_evidence(query: str, aliases: list[dict[str, str]], include_demo: bool) -> list[dict]:
    """One evidence item per asset the question names, listing its confirmed aliases.

    The alias map was used to recognise a nickname in the question but never shown to the model,
    so "what are the aliases for EQ-102?" retrieved documents that mention EQ-102 and answered from
    those, while the register that holds the answer stayed out of the prompt. Authority 5 and no
    `relevance_score`: `_authority_candidates` only credits scored items, so this can never clear
    the safety gate. A showcase asset's aliases are shown only to a caller who reads the showcase.
    """
    by_asset: dict[str, list[str]] = {}
    for row in aliases:
        if row["alias"] != row.get("canonical_asset_id"):  # the register lists each id under itself too
            by_asset.setdefault((row.get("canonical_asset_id") or "").upper(), []).append(row["alias"])
    evidence = []
    for tag in sorted(query_asset_tags(query, aliases)):
        names = by_asset.get(tag)
        if not names or (tenant.asset_group(tag) and not include_demo):
            continue
        evidence.append({
            "document_id": f"ALIAS-REGISTER-{tag}",
            "asset_id": tag,
            "authority_level": 5,
            "source_type": "asset_alias_register",
            "title": f"Asset alias register, {tag}",
            "text": f"Confirmed aliases for {tag}: {', '.join(sorted(set(names)))}.",
        })
    return evidence


# What the Copilot has always retrieved before it asked for an answer (`synthesize()` in api.ts).
_SYNTH_EVIDENCE_LIMIT = 6

_PHASE_1_MESSAGE = (
    "Synthesis is not enabled in Phase 1 (shadow / retrieval mode). "
    "The retrieved source documents are returned for direct review."
)


async def _site_visible(results: list, db, user: dict | None) -> tuple[list, dict]:
    """The results the caller's site may read, and each document's `vault_url`.

    Search had no site pin while every other read did: a site-pinned account searched, and the Copilot
    answered from, another real site's documents. A document's site is its `access_tags.site_id`. For a
    pinned caller a document result with no readable row is dropped (fail closed); a result with no
    document (a graph fact on an asset the caller already passed `scoped_asset` for) is kept.
    """
    doc_ids = [r.document_id for r in results if r.document_id]
    rows = await document_rows(db, doc_ids, "document_id, vault_url, access_tags") if doc_ids else []
    rows += await note_rows(db, doc_ids)
    vault = {row["document_id"]: row.get("vault_url") for row in rows}
    pinned = site_scope(user, None) if user else None
    if pinned is None:
        return results, vault
    site = {row["document_id"]: (row.get("access_tags") or {}).get("site_id") for row in rows}
    kept = [
        r for r in results
        if not r.document_id or (r.document_id in site and tenant.on_visible_site(user, site[r.document_id], pinned))
    ]
    return kept, vault


async def _server_evidence(
    payload: SynthesizeRequest,
    settings,
    db,
    driver,
    qdrant,
    es,
    include_demo: bool = False,
    user: dict | None = None,
) -> tuple[list[dict], str | None, list[dict[str, str]]]:
    """The evidence, safety category and alias map a synthesis request is judged on.

    All three are produced here, never read from the request body. The gate used to take the
    caller's `context` (with its `authority_level` and `confidence`) and `query_category` at face
    value, so any signed-in role could clear it with a made-up document. The
    request's `context` and `query_category` are accepted for compatibility and ignored.
    """
    as_of = parse_as_of(payload.as_of)

    svc = SearchService(
        graph=GraphService(driver, settings.NEO4J_DATABASE),
        vector=VectorStoreService(qdrant, settings, include_demo=include_demo),
        engine=SearchEngineService(es, settings, include_demo=include_demo),
        llm=LLMService(settings),
        db=db,
        site_id=(user or {}).get("site_id"),
    )
    results = await svc.hybrid_search(
        query=payload.query,
        collection=settings.QDRANT_COLLECTION_DOCUMENTS,
        asset_id=None,
        authority_min=5,
        include_quarantine=False,
        as_of=as_of,
        limit=_SYNTH_EVIDENCE_LIMIT,
        one_group=True,
    )
    results, vault_map = await _site_visible(results, db, user)
    evidence = [
        {
            "text": r.snippet,
            "document_id": r.document_id,
            "title": r.title,
            "asset_id": r.asset_id,
            "authority_level": r.authority_level,
            "relevance_score": r.relevance_score,
            "retrieval_method": r.retrieval_method,
            # The client no longer runs its own search first, so the answer's sources must carry
            # what a source card shows: title, excerpt and the stored-file reference.
            "vault_url": vault_map.get(r.document_id),
            # Told to the model and shown on the card: a past date can bring back a replaced version.
            "status": r.status,
            "occurred_at": r.occurred_at,
        }
        for r in results
    ]
    aliases = await svc.confirmed_aliases()

    # Derived here, for every caller, so none can opt out of the gate by omitting or lying about it.
    category = LLMService.classify_query_category(payload.query, aliases)
    if payload.query_category and payload.query_category != category:
        log.info("synthesis.client_category_ignored", sent=payload.query_category, derived=category)

    evidence += _alias_evidence(payload.query, aliases, include_demo)

    # Admit engineer-verified drawing topology alongside the retrieved documents.
    if category in _TOPOLOGY_EVIDENCE_CATEGORIES:
        evidence += await _verified_topology_evidence(
            payload.query, GraphService(driver, settings.NEO4J_DATABASE), aliases, db, user
        )
    return evidence, category, aliases


def _synthesis_payload(result: dict, category: str | None) -> dict:
    """Project the service result onto `SynthesizeResponse`'s fields, for both routes.

    A StreamingResponse has no `response_model`, so nothing filters its payload the way the
    non-streaming endpoint is filtered; the first live run shipped the provider's entire raw
    chat-completion object to the client under `raw`. Whitelisted, not blacklisted, so a new
    internal key added to the service result never leaks by default.
    """
    sources = result.get("sources", []) or []
    parsed = LLMService.parse_synthesis_response(result["answer"]) if result.get("answer") else {}
    # Strip the `ANSWER:`/`CONFIDENCE:` scaffolding, so a client switching between the two routes
    # never sees raw markers.
    return {
        "answer": parsed.get("answer") or result.get("answer"),
        "sources": sources,
        # `is not None`, not `or`: a parsed confidence of 0.0 is a real score, not a missing one.
        "confidence": parsed["confidence"] if parsed.get("confidence") is not None else result.get("confidence"),
        "refused": bool(result.get("refused")),
        "refusal_reason": result.get("refusal_reason"),
        "safety_critical": category in SAFETY_CRITICAL_CATEGORIES if category else False,
        # Citations to a source the answer was not given are dropped, not displayed.
        "sources_used": valid_citations(parsed.get("sources_used", []), len(sources)),
        "uncertainty": parsed.get("uncertainty") or result.get("uncertainty"),
        "model": result.get("model"),
        "message": result.get("message"),
        "rate_limited": bool(result.get("rate_limited")),
    }


async def _record_synthesis(
    db, current_user: dict, query: str, category: str | None, body: dict, aliases: list[dict] | None, graph, engine
) -> dict:
    """The step every answer owes, however it was delivered: what is in doubt about its sources, and an audit row.

    Shared by `POST /synthesize` and its stream. The stream once had neither, so every Copilot
    answer, safety-critical ones included, went unaudited and carried no pending-MoC warning.
    Returns the two warnings of the response: values under dispute, and replaced values the sources still give.
    """
    sources = body.get("sources", []) or []
    shown = disclosed_sources(query, body, aliases)
    pending_moc, old_values = await asyncio.gather(
        pending_moc_warnings(db, shown), quoted_old_values(db, graph, engine, shown, user=current_user, pinned=site_scope(current_user, None))
    )
    try:
        await asyncio.to_thread(
            lambda: db.table("audit_log").insert({
                "action": "synthesis",
                "entity_type": "query",
                "performed_by": current_user.get("user_id", "unknown"),
                "details": {
                    "query": query,
                    "query_category": category,
                    "sources_used": body.get("sources_used", []),
                    "evidence_document_ids": [s.get("document_id") for s in sources],
                    "confidence": body.get("confidence"),
                    "refused": body.get("refused"),
                    "model": body.get("model"),
                },
            }).execute()
        )
    except Exception as exc:  # noqa: BLE001 (an audit failure is logged, never allowed to drop the answer)
        log.warning("synthesis.audit_log_failed", error=str(exc))
    return {"pending_moc": pending_moc, "old_values": old_values}


@router.post("/synthesize", dependencies=[Depends(demo_llm_budget)], response_model=SynthesizeResponse, summary="Synthesize an answer from retrieved knowledge")
async def synthesize(
    payload: SynthesizeRequest,
    current_user: CurrentUserDep,
    settings: SettingsDep,
    db: DbDep,
    driver: Neo4jDep,
    qdrant: QdrantDep,
    es: ElasticsearchDep,
) -> SynthesizeResponse:
    """Answers a question from the plant's own documents, with sources. A safety question without strong enough
    evidence is refused.

    With no model configured it returns only the sources. The evidence and the safety category are
    produced by the server (`_server_evidence`); the request's `context` and `query_category` are
    ignored, so the gate applies to every caller.

    Phase gate (Layer 12): in Phase 1 the deployment is retrieval-only by design, and the caller still
    gets its sources.
    """
    evidence, category, aliases = await _server_evidence(
        payload, settings, db, driver, qdrant, es, include_demo=tenant.sees_showcase(current_user), user=current_user
    )

    if settings.KAIROS_PHASE < 2:
        log.info("synthesis.phase_gated", phase=settings.KAIROS_PHASE, query_category=category)
        return SynthesizeResponse(answer=None, sources=evidence, refused=False, message=_PHASE_1_MESSAGE)

    result = await LLMService(settings).synthesize(payload.query, evidence, category, aliases=aliases)
    body = _synthesis_payload(result, category)
    body |= await _record_synthesis(
        db, current_user, payload.query, category, body, aliases,
        GraphService(driver, settings.NEO4J_DATABASE), SearchEngineService(es, settings),
    )
    return SynthesizeResponse(**body)


@router.post("/synthesize/stream", dependencies=[Depends(demo_llm_budget)], summary="Synthesize an answer, streamed as Server-Sent Events")
async def synthesize_stream(
    payload: SynthesizeRequest,
    current_user: CurrentUserDep,
    settings: SettingsDep,
    db: DbDep,
    driver: Neo4jDep,
    qdrant: QdrantDep,
    es: ElasticsearchDep,
) -> StreamingResponse:
    """The same answer as `POST /search/synthesize`, sent as it is written.

    Exists as a SEPARATE endpoint on purpose. `POST /synthesize` has two consumers of its parse
    contract (`workflows/elicitation_workflow.py` and this router) and a measured answer-quality
    figure attached to it; changing it to stream would put that number at risk for a purely
    presentational gain. This adds a surface, it does not alter one.

    Events (`event:` / `data:` JSON):
      * `status`  — pipeline stage. Carries `streaming_text: false` for safety-critical
                    categories, with a `reason` the UI can show.
      * `delta`   — a chunk of answer text. **Never emitted for a safety-critical category.**
      * `restart` — discard everything received so far; the answer was re-synthesized via the
                    fallback cascade and concatenating the two would fabricate a hybrid answer.
      * `done`    — terminal, always sent, carries the same shape `POST /synthesize` returns.
      * `error`   — terminal, only on an unexpected failure.

    A safety-critical answer is withheld until `result_gate` clears it, because `CONFIDENCE:`
    arrives after `ANSWER:` — see `LLMService.result_gate`. The client must therefore treat
    `done` as authoritative and never render `delta` text as final.
    """
    llm = LLMService(settings)

    def _sse(event: str, data: dict) -> str:
        return f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n"

    # Before the response starts: a 422 or 500 from retrieval must be a real HTTP status. Inside the
    # generator it arrived as HTTP 200 plus an `error` frame, after the headers were already sent.
    evidence, category, aliases = await _server_evidence(
        payload, settings, db, driver, qdrant, es, include_demo=tenant.sees_showcase(current_user), user=current_user
    )

    async def _events():
        try:
            # The phase gate is repeated rather than shared with `synthesize()` because that handler
            # returns a response model and this one returns a byte stream; the *condition* is one
            # line and the divergence risk is lower than the coupling would be.
            if settings.KAIROS_PHASE < 2:
                yield _sse("done", {"answer": None, "sources": evidence, "refused": False, "message": _PHASE_1_MESSAGE})
                return
            async for event, data in llm.synthesize_stream(payload.query, evidence, category, aliases=aliases):
                if event == "done":
                    data = _synthesis_payload(data, category)
                    data |= await _record_synthesis(
                        db, current_user, payload.query, category, data, aliases,
                        GraphService(driver, settings.NEO4J_DATABASE), SearchEngineService(es, settings),
                    )
                yield _sse(event, data)
        except Exception as exc:  # noqa: BLE001 — a dead stream must still terminate the client
            log.warning("synthesis.stream_error", error=str(exc), exc_type=type(exc).__name__)
            # The exception text is logged above, never streamed: sent to the browser it exposed
            # provider/internal details (code scanning py/stack-trace-exposure). This yield must
            # stay inside the except — outside it, every successful stream also ended in `error`.
            yield _sse("error", {"message": "Synthesis stream failed."})

    return StreamingResponse(
        _events(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            # Without this an nginx/ingress in front buffers the whole response and delivers it
            # in one write, which is precisely the blank-screen behaviour this endpoint exists
            # to remove — the stream would still "work" and still feel like 65 s.
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/feedback", summary="Rate a synthesized answer (Phase 2 trust loop)")
async def submit_answer_feedback(
    payload: AnswerFeedbackRequest,
    current_user: CurrentUserDep,
    db: DbDep,
) -> dict:
    """Stores a person's rating of an answer.

    Written to `audit_log`, like the answer's own `synthesis` row, so the pair can be matched by
    `performed_by` and query text.
    """
    user_id = current_user.get("user_id", "unknown")
    await asyncio.to_thread(
        lambda: db.table("audit_log").insert({
            "action": "synthesis_feedback",
            "entity_type": "query",
            "performed_by": user_id,
            "details": {
                "query": payload.query,
                "rating": payload.rating,
                "note": payload.note,
                "sources_used": payload.sources_used,
                "model": payload.model,
            },
        }).execute()
    )
    log.info("synthesis.feedback_recorded", rating=payload.rating, user_id=user_id)
    return {"status": "recorded", "rating": payload.rating}


@router.post("/rca-pack", dependencies=[Depends(demo_llm_budget)], response_model=RCAPackResponse, summary="Generate RCA pack for an asset incident")
async def generate_rca_pack(
    payload: RCAPackRequest,
    current_user: CurrentUserDep,
    driver: Neo4jDep,
    qdrant: QdrantDep,
    db: DbDep,
    settings: SettingsDep,
) -> RCAPackResponse:
    """Builds a failure analysis for one incident: a timeline of the 90 days before it, ranked causes with their
    evidence, and the documents used.

    It reads `Event` nodes (Neo4j), document chunks matching the failure (Qdrant) and the stored events
    (DSQL) in parallel, then asks the model. With no model it returns the timeline and documents.
    `operating_conditions` is what the asset's verified sensors read in the 7 days before the incident against
    an earlier normal period. Made-up readings come back as `simulated` and the model never sees them.
    A safety-critical failure code is refused unless confidence >= 0.7 AND a hypothesis cites a verified
    source of authority 3 or better (`llm.rca_refusal`). Every call is written to `audit_log`.
    """
    window_start = payload.incident_date - timedelta(days=90)
    window_start_iso = window_start.isoformat()
    incident_iso = payload.incident_date.isoformat()
    # The timeline ends with the incident day: the page sends midnight, and events after the
    # incident are not evidence for its cause. Unbounded, a later work order showed up in the pack.
    incident_end = rca_window_end(payload.incident_date)
    incident_end_iso = incident_end.isoformat()

    graph = GraphService(driver, settings.NEO4J_DATABASE)
    llm = LLMService(settings)
    vector_store = VectorStoreService(qdrant, settings, include_demo=tenant.sees_showcase(current_user))

    # -- Parallel retrieval --
    neo4j_future = graph.get_event_timeline(payload.asset_id, window_start_iso, incident_end_iso)
    # Newest 50 before the incident (descending, then re-sorted by `merge_timeline`): ascending with
    # a limit kept the oldest rows and cut the ones just before the failure.
    db_future = asyncio.to_thread(
        lambda: db.table("operational_events")
        .select("event_id, event_type, asset_id, occurred_at, payload")
        .eq("asset_id", payload.asset_id)
        .gte("occurred_at", window_start_iso)
        .lt("occurred_at", incident_end_iso)
        .in_("event_type", ["work_order_created", "alarm_acknowledged", "ptw_generated"])
        .order("occurred_at", desc=True)
        .limit(50)
        .execute()
    )
    asset_future = asyncio.to_thread(
        lambda: db.table("assets")
        .select("equipment_class, site_id")
        .eq("asset_id", payload.asset_id)
        .execute()
    )

    neo4j_events, db_result, asset_result = await asyncio.gather(
        neo4j_future, db_future, asset_future
    )

    # Site boundary. Everything above is keyed by asset id alone, so without
    # this check a caller at one site reads another site's timeline, events and documents by naming
    # the asset. An asset with no registry row has no site to compare, which fails closed for
    # non-admins; `site_scope` already 403s an account that has no site and lets admin through.
    # An asset with no registry row is a 404 for every role, admin included: it used to run a full
    # paid investigation on nothing.
    caller_site = site_scope(current_user, None)
    if not asset_result.data or (
        caller_site is not None
        and not tenant.on_visible_site(current_user, asset_result.data[0].get("site_id"), caller_site)
    ):
        raise HTTPException(status_code=404, detail="Asset not found")

    # Normalise DSQL operational events into timeline format
    db_events = [
        {
            "event_id": row.get("event_id"),
            "event_type": row.get("event_type", ""),
            "occurred_at": row.get("occurred_at", ""),
            "description": (row.get("payload") or {}).get("description", ""),
            "source": "operational_events",
            "document_id": None,
        }
        for row in (db_result.data or [])
    ]

    # One entry per event, ordered on a UTC clock. DSQL first: its copy carries the description.
    timeline = merge_timeline(db_events, neo4j_events)

    # Reads the sensors while the search and the lookups run, so a slow connector adds no wait of its own.
    conditions = asyncio.create_task(operating_conditions(db, payload.asset_id, as_utc(payload.incident_date)))

    # -- Qdrant semantic search --
    asset_class = (asset_result.data[0].get("equipment_class") or "") if asset_result.data else ""
    embed_query = f"{payload.failure_code} {asset_class}".strip()
    query_vector = await llm.embed(embed_query, task="retrieval.query")
    if not query_vector:  # the embedding service is down or limits us, and without it no evidence would be found
        conditions.cancel()
        raise HTTPException(status_code=503, detail="The document search is busy, so the evidence cannot be gathered. Try again in a minute.")

    evidence_hits = await vector_store.search(
        collection=settings.QDRANT_COLLECTION_DOCUMENTS,
        query_vector=query_vector,
        limit=10,
        asset_id=payload.asset_id,
        include_quarantine=payload.include_quarantine,
    )
    evidence_hits = await approved_hits(db, evidence_hits)

    evidence = [
        {
            "document_id": h["payload"].get("document_id", ""),
            "text": h["payload"].get("text") or h["payload"].get("content", ""),
            "authority_level": h["payload"].get("authority_level", 5),
            "confidence": h.get("score", 0.5),
            "is_quarantine": bool(h["payload"].get("is_quarantine")),
        }
        for h in evidence_hits
    ]

    # The vault file name is the title an engineer recognises; without it the pack listed bare
    # "DOC-9V7Z7YCEEXEC" ids under "Supporting documents". The same rows drop test artifacts
    # before synthesis, so a hypothesis can never rest on a test-suite file.
    doc_rows = await document_rows(db, [e["document_id"] for e in evidence if e.get("document_id")], "document_id, file_name, document_type, authority_level")
    doc_rows += await note_rows(db, [e["document_id"] for e in evidence])
    file_names = {r["document_id"]: r.get("file_name") for r in doc_rows}
    # The vault's level, not the Qdrant payload's copy: `rca_refusal` trusts it (`corpus.vault_authority`).
    levels = vault_authority(doc_rows)
    for e in evidence:
        e["authority_level"] = levels.get(e["document_id"], UNVERIFIED_AUTHORITY)
    # Fixture P&ID topology is sample data, never evidence (`topology.fixture_document_ids`).
    artifact_ids = partition_test_artifacts(doc_rows) | fixture_exclusions(await fixture_document_ids(db), doc_rows)
    if artifact_ids:
        evidence = [e for e in evidence if e.get("document_id") not in artifact_ids]
        log.info("rca_pack.test_artifacts_excluded", excluded=len(evidence_hits) - len(evidence), remaining=len(evidence))

    # -- Investigation: the agent plans further lookups, then synthesises from everything gathered --
    agent = RcaAgent(
        llm=llm, graph=graph, vector_store=vector_store, db=db, settings=settings,
        user=current_user, asset_id=payload.asset_id, asset_class=asset_class, site_pin=caller_site,
        include_quarantine=payload.include_quarantine,
    )
    run = await agent.run(payload.failure_code, payload.incident_date, timeline, evidence, conditions)
    timeline, evidence = run["investigation"].timeline, run["investigation"].evidence
    rca_result = run["synthesis"]
    sensors = await conditions

    hypotheses: list = []
    dropped: list = []
    confidence: float | None = None
    refused = False
    synthesis_available = bool(rca_result.get("answer"))

    if synthesis_available:
        # Hypotheses may only cite documents the model was shown.
        parsed = LLMService.parse_rca_response(
            rca_result["answer"], {e["document_id"] for e in evidence if e.get("document_id")}
        )
        # Each hypothesis is checked against the text it cites; unsupported ones are shown as dropped.
        hypotheses, dropped = await agent.check(parsed["hypotheses"], evidence, run["elapsed"])
        confidence = parsed["confidence"]

        # A missing CONFIDENCE counts as low (fail closed), as does a pack that cites no verified
        # authoritative source.
        if rca_refusal(payload.failure_code, confidence, hypotheses, evidence):
            refused = True
            hypotheses, dropped = [], []

    # Authority first (1 is regulatory), then retrieval match. `match` is the retrieval similarity;
    # graph-derived documents have none, so it is null rather than a made-up 0.5.
    supporting_documents = sorted(
        (
            {
                "document_id": e["document_id"],
                "title": e.get("title") or file_names.get(e["document_id"]) or e["document_id"],
                "authority_level": e["authority_level"],
                "match": e.get("confidence"),
                "is_quarantine": bool(e.get("is_quarantine")),
            }
            for e in evidence
            if e.get("document_id")
        ),
        key=lambda d: (d["authority_level"] or 5, -(d["match"] or 0.0)),
    )

    # -- Audit log --
    try:
        await asyncio.to_thread(
            lambda: db.table("audit_log").insert({
                "action": "rca_pack_generated",
                "entity_type": "asset",
                "entity_id": payload.asset_id,
                "performed_by": current_user.get("user_id", "unknown"),
                "details": {
                    "asset_id": payload.asset_id,
                    "incident_date": incident_iso,
                    "failure_code": payload.failure_code,
                    "timeline_events": len(timeline),
                    "evidence_docs": len(evidence),
                    "hypotheses_count": len(hypotheses),
                    "hypotheses_dropped": len(dropped),
                    "sensor_readings": sensors["status"],
                    "investigation_steps": [s["tool"] for s in run["investigation"].steps],
                    "refused": refused,
                    "synthesis_available": synthesis_available,
                },
            }).execute()
        )
    except Exception as exc:
        log.warning("rca_pack.audit_log_failed", error=str(exc))

    log.info(
        "rca_pack.generated",
        asset_id=payload.asset_id,
        failure_code=payload.failure_code,
        timeline_count=len(timeline),
        evidence_count=len(evidence),
        hypotheses_count=len(hypotheses),
        synthesis_available=synthesis_available,
    )

    return RCAPackResponse(
        asset_id=payload.asset_id,
        incident_date=incident_iso,
        failure_code=payload.failure_code,
        timeline=timeline,
        hypotheses=hypotheses,
        dropped_hypotheses=dropped,
        investigation=run["investigation"].steps,
        operating_conditions=sensors,
        supporting_documents=supporting_documents,
        confidence=confidence,
        refused=refused,
        synthesis_available=synthesis_available,
        pending_moc=await pending_moc_warnings(db, [{"asset_id": payload.asset_id}]),
    )
