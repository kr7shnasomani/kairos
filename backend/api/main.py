"""
Kairos — FastAPI Application Entry Point
"""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

import structlog
from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from api.config import settings
from api.dependencies import demo_write_fence, get_es_client, get_qdrant_client, showcase_read_fence
from api.middleware.opa import OPAMiddleware
from api.middleware.ratelimit import RateLimitMiddleware
from api.middleware.telemetry import setup_telemetry
from api.routers import (
    annotations,
    assets,
    audit_log,
    auth,
    briefs,
    compliance,
    documents,
    elicitation,
    events,
    governance,
    health,
    search,
)
from api.services import tenant
from api.services.search_engine import SearchEngineService
from api.services.vector_store import VectorStoreService

log = structlog.get_logger(__name__)


async def _showcase_redate_loop() -> None:
    """Shift the showcase plant's dates forward about once a day (`SHOWCASE_AUTO_REDATE`).

    The same code as `scripts/redate_showcase.py`, so what runs here is what the dry run showed. A
    failure is logged and retried at the next tick; it never stops the API.
    """
    from scripts.redate_showcase import run

    await asyncio.sleep(120)
    while True:
        try:
            summary = await asyncio.to_thread(run, settings, apply=True)
            log.info("showcase.redate", **{k: v for k, v in summary.items() if k != "rows"}, rows=sum(summary["rows"].values()))
        except Exception as exc:  # noqa: BLE001 — a failed tick must not take the API down
            log.warning("showcase.redate_failed", error=repr(exc))
        await asyncio.sleep(6 * 3600)


_NEO4J_KEEP_WARM_SECONDS = 20


async def _neo4j_keep_warm_loop() -> None:
    """Read `RETURN 1` every 20 s so the Neo4j pool never goes cold between page loads.

    Aura gives the routing table a 10 s TTL and the pool liveness-checks a connection idle past 30 s
    (`liveness_check_timeout`, load-bearing). A request after a quiet minute paid both in series: DNS
    and a new routing table, then a RESET per connection, 0.7 to 6 s measured before the query ran,
    which put `/compliance/dashboard` past the client's 4 s budget. Kept warm, the same burst took
    0.3 to 0.7 s. Read-only; a failed tick is retried at the next one.
    """
    from api.dependencies import get_neo4j_driver

    while True:
        await asyncio.sleep(_NEO4J_KEEP_WARM_SECONDS)
        try:
            driver = await get_neo4j_driver(settings)
            async with driver.session(database=settings.NEO4J_DATABASE) as session:
                await (await session.run("RETURN 1")).consume()
        except Exception as exc:  # noqa: BLE001 - a failed tick must not take the API down
            log.debug("neo4j.keep_warm_failed", error=repr(exc))


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Application lifecycle: startup and shutdown."""
    log.info("kairos.startup", env=settings.APP_ENV, version=settings.APP_VERSION)
    tenant.VISIBLE_TO_ALL = settings.SHOWCASE_VISIBLE_TO_ALL

    # Ensure collections/indices exist. A cloud store blip must not stop the API from booting: they
    # already exist after `make init-all`, a failure here used to exit the process on every hot reload,
    # and /health/detailed reports a store that is actually down.
    try:
        qdrant_client = await get_qdrant_client(settings)
        await VectorStoreService(qdrant_client, settings).ensure_collections()
    except Exception as exc:  # noqa: BLE001 — startup must survive a transient store outage
        log.error("startup.qdrant_ensure_failed", error=repr(exc))

    try:
        es_client = await get_es_client(settings)
        await SearchEngineService(es_client, settings).ensure_indices()
    except Exception as exc:  # noqa: BLE001 — startup must survive a transient store outage
        log.error("startup.elasticsearch_ensure_failed", error=repr(exc))

    redate_task = asyncio.create_task(_showcase_redate_loop()) if settings.SHOWCASE_AUTO_REDATE else None
    keep_warm_task = asyncio.create_task(_neo4j_keep_warm_loop())

    yield

    keep_warm_task.cancel()
    if redate_task is not None:
        redate_task.cancel()

    # Drain the pooled outbound HTTP client so in-flight provider connections close
    # cleanly instead of being dropped when the loop stops.
    from api.services.http import close_shared_client

    await close_shared_client()
    from api.dependencies import close_store_clients

    await close_store_clients()
    log.info("kairos.shutdown")


def create_app() -> FastAPI:
    app = FastAPI(
        title="Kairos API",
        description=(
            "Industrial Operational Intelligence Platform — "
            "proactive, event-driven knowledge delivery for asset-intensive industries."
        ),
        version=settings.APP_VERSION,
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
        lifespan=lifespan,
        # The demo role may write only through routes whose handler guards the target.
        dependencies=[Depends(demo_write_fence), Depends(showcase_read_fence)],
    )

    # -------------------------------------------------------------------------
    # OPA policy enforcement (write routes + sensitive reads)
    # -------------------------------------------------------------------------
    app.add_middleware(
        OPAMiddleware,
        opa_url=settings.OPA_URL,
        settings=settings,
        debug=settings.dev_bypass_allowed,
    )

    # -------------------------------------------------------------------------
    # Per-IP rate limit
    # -------------------------------------------------------------------------
    app.add_middleware(
        RateLimitMiddleware,
        redis_url=settings.REDIS_URL,
        # Off only in development (0 = pass-through) so dev + the test suite, which burst many
        # requests from one IP, never trip it. Any other APP_ENV is treated as public-facing.
        limit_per_minute=0 if settings.is_development else settings.RATE_LIMIT_PER_MINUTE,
    )

    # -------------------------------------------------------------------------
    # CORS (added last = outermost → ensures 429/403/401 have CORS headers)
    # -------------------------------------------------------------------------
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.CORS_ORIGINS,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # -------------------------------------------------------------------------
    # OpenTelemetry (no-op when OTEL endpoint is not configured)
    # -------------------------------------------------------------------------
    if settings.APP_ENV != "test":
        setup_telemetry(app)

    # -------------------------------------------------------------------------
    # Routers — one per domain layer
    # -------------------------------------------------------------------------
    app.include_router(health.router, prefix="/health", tags=["Health"])
    app.include_router(auth.router, prefix="/auth", tags=["Auth"])
    app.include_router(assets.router, prefix="/assets", tags=["Assets (Layer 1)"])
    app.include_router(documents.router, prefix="/documents", tags=["Documents (Layer 2-3)"])
    app.include_router(search.router, prefix="/search", tags=["Search (Layer 11)"])
    app.include_router(events.router, prefix="/events", tags=["Events (Layer 8)"])
    app.include_router(briefs.router, prefix="/briefs", tags=["Briefs (Layer 8)"])
    app.include_router(governance.router, prefix="/governance", tags=["Governance (Layer 7)"])
    app.include_router(compliance.router, prefix="/compliance", tags=["Compliance"])
    app.include_router(elicitation.router, prefix="/elicitation", tags=["Elicitation (Layer 6)"])
    app.include_router(annotations.router, prefix="/annotations", tags=["Annotations (Layer 3)"])
    app.include_router(audit_log.router, prefix="/audit-log", tags=["Audit Log"])

    # -------------------------------------------------------------------------
    # Global exception handler
    # -------------------------------------------------------------------------
    # A specific handler runs inside CORS; the catch-all `Exception` handler below runs outside it, so
    # a Supabase constraint error reached the browser as an opaque "Failed to fetch" with no status.
    from postgrest.exceptions import APIError

    @app.exception_handler(APIError)
    async def supabase_api_error_handler(request, exc: APIError) -> JSONResponse:
        code = getattr(exc, "code", None)
        log.warning("supabase_api_error", code=code, detail=getattr(exc, "details", None), path=str(request.url))
        if code == "23503":  # foreign-key violation — the request referenced a record that does not exist
            return JSONResponse(status_code=422, content={"detail": "A referenced record does not exist."})
        if code == "23505":  # unique violation
            return JSONResponse(status_code=409, content={"detail": "A record with these identifiers already exists."})
        if code == "22P02":  # invalid input syntax, e.g. a malformed uuid in a by-id path: no such record
            return JSONResponse(status_code=404, content={"detail": "Not found."})
        return JSONResponse(status_code=500, content={"detail": "Database request failed. Check logs for details."})

    @app.exception_handler(Exception)
    async def global_exception_handler(request, exc: Exception) -> JSONResponse:
        log.error("unhandled_exception", exc=str(exc), path=str(request.url))
        return JSONResponse(
            status_code=500,
            content={"detail": "Internal server error. Check logs for details."},
        )

    return app


app = create_app()
