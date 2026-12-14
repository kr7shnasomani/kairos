"""
Health router — liveness and readiness probes.
"""

import asyncio
import time

import httpx
import structlog
from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel

from api.dependencies import (
    CurrentUserDep,
    DbDep,
    ElasticsearchDep,
    Neo4jDep,
    QdrantDep,
    RedisDep,
    SettingsDep,
    get_temporal_client,
    require_role,
)
from api.services.http import shared_client
from api.services.model_providers import all_tiers
from api.services.supply_chain import verify_served_model

log = structlog.get_logger(__name__)

router = APIRouter()


class HealthResponse(BaseModel):
    status: str
    version: str
    service: str


@router.get("/", response_model=HealthResponse, summary="Liveness probe")
async def health_check() -> HealthResponse:
    """Returns 200 if the API process is alive."""
    from api.config import settings
    return HealthResponse(status="ok", version=settings.APP_VERSION, service="kairos-api")


@router.post("/warm", summary="Scheduled wake-up call", include_in_schema=False)
async def warm(neo4j: Neo4jDep, settings: SettingsDep) -> dict[str, str]:
    """Keeps a Lambda copy, its Neo4j and DSQL connections and Cognito's keys ready (docs/DEPLOY.md § AWS Lambda).

    The answer waits for all of them, because Lambda freezes the copy as soon as it has replied. Public like
    `/health/`, and one `RETURN 1`, one `SELECT 1` and a read of Cognito's public keys are all it does. Replies
    `ok` or `error` for each: a failure is logged, not raised, because the next call comes in a few minutes.
    """
    calls = {"neo4j": neo4j.verify_connectivity()}
    if settings.DSQL_ENDPOINT:
        from api.dsql import warm as warm_dsql

        calls["dsql"] = asyncio.to_thread(warm_dsql)
    if settings.COGNITO_USER_POOL_ID:
        from api.cognito import warm as warm_cognito

        calls["cognito"] = asyncio.to_thread(warm_cognito, settings.COGNITO_USER_POOL_ID)
    done = await asyncio.gather(*(asyncio.wait_for(call, timeout=20) for call in calls.values()), return_exceptions=True)
    for name, result in zip(calls, done, strict=True):
        if isinstance(result, Exception):
            log.warning("health.warm_failed", component=name, error=repr(result))
    return {name: "error" if isinstance(result, Exception) else "ok" for name, result in zip(calls, done, strict=True)}


@router.get("/detailed", summary="Detailed readiness probe")
async def detailed_health_check(
    response: Response,
    neo4j: Neo4jDep,
    qdrant: QdrantDep,
    es: ElasticsearchDep,
    redis: RedisDep,
    settings: SettingsDep,
    db: DbDep,
    _user: CurrentUserDep,
) -> dict:
    """
    Checks Neo4j, Qdrant, Elasticsearch, Redis, Temporal, the database and OPA. Answers 503 with the same
    body when one of them fails.

    Any signed-in user: it makes five store round-trips per call, so it is not a public endpoint
    (`/health/` stays open as the cheap liveness probe). `/health` is outside the OPA map, so the
    dependency is the gate.
    """
    checks = {
        "neo4j": "pending",
        "qdrant": "pending",
        "elasticsearch": "pending",
        "redis": "pending",
        "temporal": "pending",
        "database": "pending",
        "opa": "pending",
    }

    async def check_neo4j():
        try:
            await neo4j.verify_connectivity()
            checks["neo4j"] = "ok"
        except Exception as e:
            log.warning("health.check_failed", component="neo4j", error=str(e))
            checks["neo4j"] = "error"

    async def check_qdrant():
        try:
            await qdrant.get_collections()
            checks["qdrant"] = "ok"
        except Exception as e:
            log.warning("health.check_failed", component="qdrant", error=str(e))
            checks["qdrant"] = "error"

    async def check_es():
        try:
            await es.info()
            checks["elasticsearch"] = "ok"
        except Exception as e:
            log.warning("health.check_failed", component="elasticsearch", error=str(e))
            checks["elasticsearch"] = "error"

    async def check_redis():
        try:
            await redis.ping()
            checks["redis"] = "ok"
        except Exception as e:
            log.warning("health.check_failed", component="redis", error=str(e))
            checks["redis"] = "error"

    async def check_temporal():
        # Connected here, not as a dependency: a dependency that cannot connect fails the whole
        # request with a 500 before any check runs, so a Temporal outage hid every other status.
        try:
            temporal = await asyncio.wait_for(get_temporal_client(settings), timeout=5)
            await asyncio.wait_for(temporal.service_client.check_health(), timeout=5)
            checks["temporal"] = "ok"
        except Exception as e:
            log.warning("health.check_failed", component="temporal", error=str(e))
            checks["temporal"] = "error"

    async def check_db():
        try:
            await asyncio.wait_for(
                asyncio.to_thread(lambda: db.table("documents").select("document_id").limit(1).execute()),
                timeout=5,
            )
            checks["database"] = "ok"
        except Exception as e:
            log.warning("health.check_failed", component="database", error=str(e))
            checks["database"] = "error"

    async def check_opa():
        try:
            r = await shared_client().get(f"{settings.OPA_URL}/health", timeout=5)
            checks["opa"] = "ok" if r.status_code == 200 else "error"
        except Exception as e:
            log.warning("health.check_failed", component="opa", error=str(e))
            checks["opa"] = "error"

    await asyncio.gather(
        check_neo4j(),
        check_qdrant(),
        check_es(),
        check_redis(),
        check_temporal(),
        check_db(),
        check_opa(),
    )

    overall_status = "ready"
    if any(status != "ok" for status in checks.values()):
        overall_status = "degraded"
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    # Phase is served from live backend config, not a frontend build-time env var, so the badge
    # reports what is actually being enforced rather than what the image was built with.
    return {
        "status": overall_status,
        "checks": checks,
        "phase": settings.KAIROS_PHASE,
        "phase_enforced": {
            "synthesis": settings.KAIROS_PHASE >= 2,
            "proactive_delivery": settings.KAIROS_PHASE >= 3,
        },
    }


@router.get("/model", summary="Probe an external model provider (admin, opt-in)")
async def model_health_check(
    provider: str,
    settings: SettingsDep,
    _user: dict = Depends(require_role("admin")),
) -> dict:
    """Checks one AI provider with the smallest possible request. Each call spends that provider's quota, so
    nothing calls this on a timer.

    The System Health page fires it at most once a minute per provider, and only when that provider's
    toggle is on.
    """
    provider = provider.lower()
    t0 = time.perf_counter()

    async def _post(url: str, key: str, body: dict) -> httpx.Response:
        async with httpx.AsyncClient(timeout=20) as c:
            return await c.post(url, headers={"Authorization": f"Bearer {key}"}, json=body)

    try:
        # Synthesis tiers come from the one registry the cascade uses, so a tier added there is
        # probeable here with no edit. Jina and Groq are not chat endpoints and stay special cases.
        synthesis = next((p for p in all_tiers(settings) if p.name == provider), None)
        served: str | None = None
        mismatch: dict | None = None
        if synthesis is not None:
            if not synthesis.api_key:
                return {"provider": provider, "ok": False, "detail": "not configured"}
            # Sends the tier's own extra_body, so a provider that rejects the thinking flag fails
            # here, visibly, instead of 400ing every real answer and silently falling through.
            r = await _post(synthesis.chat_url, synthesis.api_key,
                            {"model": synthesis.model, "messages": [{"role": "user", "content": "ping"}],
                             "max_tokens": 1, **synthesis.extra_body})
            model = synthesis.model
            if r.status_code < 300:
                body = r.json()
                served = body.get("model")
                mismatch = verify_served_model(synthesis.model, body)
        elif provider == "jina":
            if not settings.JINA_API_KEY:
                return {"provider": provider, "ok": False, "detail": "not configured"}
            r = await _post(settings.JINA_EMBED_URL, settings.JINA_API_KEY,
                            {"model": settings.JINA_EMBED_MODEL, "input": ["ping"]})
            model = settings.JINA_EMBED_MODEL
        elif provider == "groq":
            if not settings.GROQ_API_KEY:
                return {"provider": provider, "ok": False, "detail": "not configured"}
            async with httpx.AsyncClient(timeout=20) as c:
                r = await c.get("https://api.groq.com/openai/v1/models",
                                headers={"Authorization": f"Bearer {settings.GROQ_API_KEY}"})
            model = settings.GROQ_WHISPER_MODEL
        else:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=f"Unknown provider '{provider}'.")

        latency_ms = (time.perf_counter() - t0) * 1000
        return {"provider": provider, "ok": r.status_code < 300, "status": r.status_code,
                "model": model, "served_model": served, "model_mismatch": mismatch,
                "latency_ms": round(latency_ms), "detail": None if r.status_code < 300 else r.text[:120]}
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 — a probe failure is a status, not a 500
        log.warning("health.model_probe_failed", provider=provider, error=str(exc))
        return {"provider": provider, "ok": False,
                "latency_ms": round((time.perf_counter() - t0) * 1000), "detail": "probe failed"}


@router.get("/connectors", summary="OT historian connector registry (Layer 5)")
async def ot_connector_registry(
    current_user: CurrentUserDep,
    settings: SettingsDep,
) -> dict:
    """Which plant data systems Kairos can read here, and which are set up. One that is not set up says so; it
    never makes up a reading.
    """
    import os

    go_url = os.getenv("GO_CONNECTOR_URL", f"http://kairos-backend-go:{settings.GO_CONNECTOR_PORT}")
    try:
        client = shared_client(5.0)
        resp = await client.get(
            f"{go_url}/ot/connectors",
            headers={"X-Connector-Secret": os.getenv("CONNECTOR_SHARED_SECRET", "")},
            timeout=5.0,
        )
        resp.raise_for_status()
        return resp.json()
    except Exception as exc:
        # The connector service being down is itself the honest answer — not an empty registry
        # that would read as "no connectors supported".
        log.warning("health.connector_registry_unreachable", error=str(exc))
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="OT connector service is unreachable — connector registry unavailable.",
        ) from exc
