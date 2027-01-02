"""
Kairos — FastAPI Dependency Injection
Provides shared clients as FastAPI dependencies (injected per-request or application-wide).
"""

import asyncio
import hashlib
import hmac
import math
import os
import time
import uuid
from base64 import b64decode
from ssl import DER_cert_to_PEM_cert
from typing import Annotated

import redis.asyncio as aioredis
import structlog
from elasticsearch import AsyncElasticsearch
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.security.utils import get_authorization_scheme_param
from neo4j import AsyncDriver, AsyncGraphDatabase
from qdrant_client import AsyncQdrantClient
from temporalio.client import Client as TemporalClient
from temporalio.service import TLSConfig

from api.cloud import Cloud, connect
from api.cognito import AuthApiError, AuthInvalidJwtError
from api.config import Settings, get_settings
from api.services import tenant
from api.services.http import forget_shared_client

log = structlog.get_logger(__name__)

SettingsDep = Annotated[Settings, Depends(get_settings)]

# =============================================================================
# Neo4j — Temporal Reality Graph
# =============================================================================

_neo4j_driver: AsyncDriver | None = None


async def get_neo4j_driver(settings: SettingsDep) -> AsyncDriver:
    global _neo4j_driver
    if _neo4j_driver is None:
        _neo4j_driver = AsyncGraphDatabase.driver(
            settings.NEO4J_URI,
            auth=(settings.NEO4J_USERNAME, settings.NEO4J_PASSWORD),
            # Aura Free closes idle connections; without pool hygiene the next query on a
            # stale pooled connection throws SessionExpired ("defunct connection") → the
            # intermittent 500s seen on Neo4j-backed endpoints (compliance/dashboard,
            # /assets/{id}/knowledge, graph, blast-radius). Liveness-check a connection
            # that's been idle before handing it out, and recycle connections well before
            # Aura's idle timeout so they never go stale.
            liveness_check_timeout=30,          # ping (RESET) a connection idle >30s; replace if dead
            max_connection_lifetime=300,        # recycle after 5 min, below Aura's idle window
            connection_acquisition_timeout=60,
        )
    return _neo4j_driver


Neo4jDep = Annotated[AsyncDriver, Depends(get_neo4j_driver)]


# =============================================================================
# Qdrant — Vector Store
# =============================================================================

_qdrant_client: AsyncQdrantClient | None = None


async def get_qdrant_client(settings: SettingsDep) -> AsyncQdrantClient:
    global _qdrant_client
    if _qdrant_client is None:
        _qdrant_client = AsyncQdrantClient(
            url=settings.QDRANT_URL,
            api_key=settings.QDRANT_API_KEY or None,
        )
    return _qdrant_client


QdrantDep = Annotated[AsyncQdrantClient, Depends(get_qdrant_client)]


# =============================================================================
# Elasticsearch — Exact Search
# =============================================================================

_es_client: AsyncElasticsearch | None = None


async def get_es_client(settings: SettingsDep) -> AsyncElasticsearch:
    global _es_client
    if _es_client is None:
        kwargs: dict = {"hosts": [settings.ELASTICSEARCH_URL]}
        if settings.ELASTICSEARCH_USERNAME:
            kwargs["basic_auth"] = (
                settings.ELASTICSEARCH_USERNAME,
                settings.ELASTICSEARCH_PASSWORD,
            )
        _es_client = AsyncElasticsearch(**kwargs)
    return _es_client


ElasticsearchDep = Annotated[AsyncElasticsearch, Depends(get_es_client)]


# =============================================================================
# Redis — Cache + Streams
# =============================================================================

_redis_client: aioredis.Redis | None = None


class _ReleasingPool(aioredis.BlockingConnectionPool):
    """Closes a connection after each use. A sleeping Lambda copy would keep it open, and some 13 copies
    then used up what Redis Cloud's 30 leave beside the server; opening one takes about 5 ms."""

    async def release(self, connection) -> None:
        # Not waiting for the close: a close that timed out or was cancelled never gave the slot back, and after
        # five of those every Redis call in this copy failed.
        await connection.disconnect(nowait=True)
        await super().release(connection)


async def get_redis(settings: SettingsDep) -> aioredis.Redis:
    global _redis_client
    if _redis_client is None:
        # Redis Cloud's free plan refuses the 31st connection, and Celery holds about 11 of them. Five
        # shared ones are plenty for calls of a few ms: a caller waits for a free one, it does not open
        # another. The timeouts keep a stalled connection from hanging the rate limiter, so every request.
        pool = _ReleasingPool if "AWS_LAMBDA_FUNCTION_NAME" in os.environ else aioredis.BlockingConnectionPool
        _redis_client = aioredis.Redis.from_pool(pool.from_url(
            settings.REDIS_URL,
            max_connections=5,
            timeout=2,
            socket_connect_timeout=2,
            socket_timeout=2,
            password=settings.REDIS_PASSWORD or None,
            db=settings.REDIS_DB_CACHE,
            decode_responses=True,
        ))
    return _redis_client


RedisDep = Annotated[aioredis.Redis, Depends(get_redis)]


# =============================================================================
# Temporal — Workflow Orchestration
# =============================================================================

_temporal_client: TemporalClient | None = None


def _temporal_tls(settings: Settings) -> TLSConfig | None:
    """The certificate that lets a caller outside the server in, or None for a plain connection.

    One half without the other is refused, not ignored: it would quietly connect without the lock.
    """
    if not settings.TEMPORAL_TLS_CERT and not settings.TEMPORAL_TLS_KEY:
        return None
    if not settings.TEMPORAL_TLS_CERT or not settings.TEMPORAL_TLS_KEY:
        raise ValueError("TEMPORAL_TLS_CERT and TEMPORAL_TLS_KEY must be set together")
    # Without PEM's header lines, because Lambda allows 4 KB of settings in all.
    return TLSConfig(
        client_cert=DER_cert_to_PEM_cert(b64decode(settings.TEMPORAL_TLS_CERT)).encode(),
        client_private_key=f"-----BEGIN PRIVATE KEY-----\n{settings.TEMPORAL_TLS_KEY}\n-----END PRIVATE KEY-----\n".encode(),
    )


async def get_temporal_client(settings: SettingsDep) -> TemporalClient:
    global _temporal_client
    if _temporal_client is None:
        _temporal_client = await TemporalClient.connect(
            settings.TEMPORAL_ADDRESS,
            namespace=settings.TEMPORAL_NAMESPACE,
            tls=_temporal_tls(settings),
        )
    return _temporal_client


TemporalDep = Annotated[TemporalClient, Depends(get_temporal_client)]


# =============================================================================
# The tables, the vault's files and sign-in, all on AWS (api/cloud.py)
# =============================================================================

_db_client: Cloud | None = None


def get_db() -> Cloud:
    global _db_client
    if _db_client is None:
        _db_client = connect()
    return _db_client


DbDep = Annotated[Cloud, Depends(get_db)]


# =============================================================================
# Auth — JWT Bearer token verification
# =============================================================================

bearer_scheme = HTTPBearer(auto_error=False)


def bearer_token(request: Request) -> str | None:
    """The bearer token exactly as `bearer_scheme` reads it (scheme case-insensitive). The fences and
    the OPA middleware each compared a case-sensitive "Bearer " prefix, so `bearer <token>` reached the route
    as the real user while every fence saw nobody."""
    scheme, token = get_authorization_scheme_param(request.headers.get("Authorization"))
    return token if scheme.lower() == "bearer" and token else None

# --- Verified-token cache -----------------------------------------------------
# ponytail: tiny in-process TTL cache so a valid token skips the Cognito
# round-trip on every request. Revocation is still enforced — just up to
# AUTH_CACHE_TTL_SECONDS stale. Per-worker; entries keyed by token hash.
_AUTH_CACHE_MAX = 2048
_auth_cache: dict[str, tuple[float, dict]] = {}


def _auth_cache_get(token: str) -> dict | None:
    entry = _auth_cache.get(hashlib.sha256(token.encode()).hexdigest())
    if entry is None:
        return None
    expires_at, user = entry
    if time.monotonic() >= expires_at:
        _auth_cache.pop(hashlib.sha256(token.encode()).hexdigest(), None)
        return None
    return user


# Rejected tokens, briefly. Only successes were cached, so a garbage bearer cost a fresh
# round-trip on every check of every request. Only a definite "invalid" is kept, never
# a network failure, so an outage cannot lock valid users out.
_REJECTED_TTL_SECONDS = 30
_rejected_tokens: dict[str, float] = {}


def _rejected_recently(token: str) -> bool:
    key = hashlib.sha256(token.encode()).hexdigest()
    expires_at = _rejected_tokens.get(key)
    if expires_at is None:
        return False
    if time.monotonic() >= expires_at:
        _rejected_tokens.pop(key, None)
        return False
    return True


def _remember_rejection(token: str) -> None:
    if len(_rejected_tokens) >= _AUTH_CACHE_MAX:
        _rejected_tokens.clear()  # bounded worst case
    _rejected_tokens[hashlib.sha256(token.encode()).hexdigest()] = time.monotonic() + _REJECTED_TTL_SECONDS


# Cognito checks in flight, by token hash, so concurrent requests with one token share a check.
_verifying: dict[str, asyncio.Future] = {}


class AuthUnavailable(HTTPException):
    """Cognito could not answer whether a token is valid (network error, timeout, 5xx). A 503,
    never a 401: a 401 makes the frontend refresh and then sign the user out, and with the shared
    check one blip would do that to every request of a page load."""

    def __init__(self) -> None:
        super().__init__(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Sign-in check unavailable, try again")


def _auth_cache_drop(token: str) -> None:
    _auth_cache.pop(hashlib.sha256(token.encode()).hexdigest(), None)


def _auth_cache_put(token: str, user: dict, ttl: int) -> None:
    if ttl <= 0:
        return
    if len(_auth_cache) >= _AUTH_CACHE_MAX:
        now = time.monotonic()
        for k in [k for k, (exp, _) in _auth_cache.items() if now >= exp]:
            _auth_cache.pop(k, None)
        if len(_auth_cache) >= _AUTH_CACHE_MAX:
            _auth_cache.clear()  # bounded worst case; rare
    _auth_cache[hashlib.sha256(token.encode()).hexdigest()] = (time.monotonic() + ttl, user)


def auth_metadata(user) -> dict:
    """The metadata that carries `role`, `site_id` and `name`: `app_metadata` ONLY, which only an administrator
    can write. A role read from a field users can change lets any account make itself admin."""
    return dict(user.app_metadata or {})


def _ended_key(session_id: str) -> str:
    return f"kairos:signed_out:{session_id}"


async def _session_ended(client, token: str, settings: Settings) -> bool:
    """Whether this sign-in was signed out: a Cognito token stays good on paper until it expires.
    Fails open, like the login throttle: a cache outage must not sign everyone out."""
    try:
        session_id = await asyncio.to_thread(client.auth.session_id, token)
        return bool(await (await get_redis(settings)).exists(_ended_key(session_id)))
    except Exception as exc:  # noqa: BLE001
        log.warning("auth.signed_out_check_failed", error=str(exc))
        return False


async def _remember_ended(session_id: str, settings: Settings) -> None:
    """Tried three times here, because the browser has left the page by the time an error could reach it."""
    from api.cognito import TOKEN_S

    for pause in (0.5, 1, None):
        try:
            await (await get_redis(settings)).set(_ended_key(session_id), 1, ex=TOKEN_S)
            return
        except aioredis.RedisError:
            if pause is None:
                raise
            await asyncio.sleep(pause)


async def end_session(client, token: str, refresh_token: str | None, settings: Settings) -> None:
    """Sign one Cognito session out: its refresh token is revoked, and its ID tokens are refused until they expire."""
    try:
        if refresh_token:
            await asyncio.to_thread(client.auth.revoke, refresh_token)
    finally:
        await _remember_ended(await asyncio.to_thread(client.auth.session_id, token), settings)


_MAX_TOKEN_CHARS = 8192


async def resolve_token(token: str, settings: Settings) -> dict | None:
    """Verify a bearer token and return the Kairos user dict, or None if it is not valid.

    **The single token-verification path.** The OPA middleware used to carry its own copy —
    `jose.jwt.decode(..., algorithms=["HS256"])` against a shared secret — which could never
    succeed: the tokens are signed with an asymmetric key, so every real token failed to
    decode, the middleware saw an anonymous caller, and authorization silently did nothing.
    Two copies meant one could be (and was) wrong without anything failing loudly.

    Returns None rather than raising, so the two callers can choose their own failure: the
    dependency raises 401, the middleware denies or falls through in dev.
    """
    # Internal service bypass — Go connector and Celery workers call with INTERNAL_API_KEY
    # compare_digest: a `==` on a never-expiring admin key leaks its prefix through timing.
    if settings.INTERNAL_API_KEY and hmac.compare_digest(token.encode(), settings.INTERNAL_API_KEY.encode()):
        return {"user_id": "service-kairos-connector", "email": "connector@internal", "role": "admin", "site_id": "SITE_001", "sub": "service-connector"}

    # A real token is about 1 KB. A huge one can come back as an outage (503), which is never remembered,
    # so each such request would cost a round-trip.
    if len(token) > _MAX_TOKEN_CHARS:
        return None

    # Fast path: recently-verified token — skips the Cognito round-trip. The middleware
    # runs before the dependency, so it populates this and the dependency reads it back: one
    # round-trip per token per TTL, not two.
    cached = _auth_cache_get(token)
    if cached is not None:
        return cached
    if _rejected_recently(token):
        return None

    # One Cognito check per token at a time. A page load sends ~20 requests with one token, and on a
    # cache miss (any reload more than AUTH_CACHE_TTL_SECONDS after the last) each ran its own check:
    # ~20 round trips queued on the thread pool ahead of the handlers' own reads, which pushed the
    # overview past the client's 4 s timeout.
    key = hashlib.sha256(token.encode()).hexdigest()
    task = _verifying.get(key)
    if task is None:
        task = asyncio.ensure_future(_verify_token(token, settings))
        _verifying[key] = task
        # Retrieving the exception keeps a failed check whose callers all left from logging as unretrieved.
        task.add_done_callback(lambda t: (_verifying.pop(key, None), t.cancelled() or t.exception()))
    # Shielded: one caller disconnecting must not cancel the check the others are waiting on.
    return await asyncio.shield(task)


async def _verify_token(token: str, settings: Settings) -> dict | None:
    """The Cognito round-trip behind `resolve_token`; fills the cache on success."""
    try:
        verify_client = connect()
        result = await asyncio.to_thread(lambda: verify_client.auth.get_user(token))
        user = result.user
        if not user:
            _remember_rejection(token)
            return None
    except (AuthInvalidJwtError, AuthApiError) as exc:
        code = getattr(exc, "status", None)
        if isinstance(exc, AuthInvalidJwtError) or code in (401, 403):
            _remember_rejection(token)
        # 429 is Cognito rate-limiting us, not a verdict on the token: answering 401 signed users out.
        elif not code or code >= 500 or code == 429:
            log.warning("auth.check_unavailable", error=str(exc), status=code)
            raise AuthUnavailable() from exc
        log.info("auth.token_rejected", error=str(exc))
        return None
    except Exception as exc:
        # Transport error or timeout: Cognito did not say the token is bad, so do not answer 401.
        log.warning("auth.check_unavailable", error=str(exc))
        raise AuthUnavailable() from exc

    if await _session_ended(verify_client, token, settings):
        _remember_rejection(token)
        return None

    meta = auth_metadata(user)
    # No role, no access. A missing role used to default to field_worker, safe only while signup
    # stays off: re-enabling it would have handed every new identity search, briefs and synthesis.
    if not meta.get("role"):
        log.warning("auth.token_without_role", user_id=str(user.id))
        return None
    user_dict = {
        "user_id": str(user.id),
        "email": user.email,
        "role": meta["role"],
        "site_id": meta.get("site_id", ""),
        "name": meta.get("name"),
        "sub": str(user.id),
    }
    _auth_cache_put(token, user_dict, settings.AUTH_CACHE_TTL_SECONDS)
    return user_dict


def take_store_clients() -> list[tuple[str, object, str]]:
    """Forget the pooled clients, so the next use of each opens a new one, and return those to close."""
    global _neo4j_driver, _qdrant_client, _es_client, _redis_client, _temporal_client, _db_client
    taken = [
        ("neo4j", _neo4j_driver, "close"),
        ("qdrant", _qdrant_client, "close"),
        ("elasticsearch", _es_client, "close"),
        ("redis", _redis_client, "aclose"),
        ("http", forget_shared_client(), "aclose"),
    ]
    _neo4j_driver = _qdrant_client = _es_client = _redis_client = _temporal_client = _db_client = None
    return [entry for entry in taken if entry[1] is not None]


async def close_clients(clients: list[tuple[str, object, str]]) -> None:
    """Each close is best effort: one failing must not leave the others open. They used to be dropped
    with the loop, cutting live connections."""
    for name, client, close in clients:
        try:
            await asyncio.wait_for(getattr(client, close)(), timeout=5)
        except Exception as exc:  # noqa: BLE001 — shutdown must finish
            log.warning("shutdown.client_close_failed", client=name, error=repr(exc))


async def get_current_user(
    settings: SettingsDep,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)] = None,
) -> dict:
    """
    Decode and validate the JWT bearer token.
    In development, if no token is provided and `dev_bypass_allowed`, returns a mock user.
    In production, raises 401 for missing/invalid tokens.
    """
    if not credentials:
        if settings.dev_bypass_allowed:
            # Allow unauthenticated access in dev for rapid iteration
            log.warning("auth.bypass", reason="dev_bypass_allowed, no token provided")
            return {"user_id": "dev-user", "role": "engineer", "site_id": "SITE_001"}
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Bearer token required",
            headers={"WWW-Authenticate": "Bearer"},
        )

    user = await resolve_token(credentials.credentials, settings)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


CurrentUserDep = Annotated[dict, Depends(get_current_user)]


# =============================================================================
# Role-Based Access Control helpers
# =============================================================================

async def demo_write_fence(request: Request, settings: SettingsDep) -> None:
    """Refuse a write from the demo role unless the route is one whose handler guards its target.

    Runs for every route (an app-level dependency), before the handler. A request without a token
    is left to the route's own authentication; a token that is not the demo role is untouched. The
    allowed list is `tenant.DEMO_WRITE_ALLOWED`, and a test keeps it in step with the real routes.
    """
    if request.method not in ("POST", "PUT", "PATCH", "DELETE"):
        return
    token = bearer_token(request)
    if not token:
        return
    user = await resolve_token(token, settings)
    if not tenant.is_demo_user(user):
        return
    route = request.scope.get("route")
    template = getattr(route, "path", request.url.path)
    if (request.method, template) not in tenant.DEMO_WRITE_ALLOWED:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=tenant.DEMO_DENIED)


async def showcase_read_fence(request: Request, settings: SettingsDep, db: DbDep) -> None:
    """Answer 404 when a real account reads a showcase record by its id.

    The lists, counts and searches are scoped in their queries; this closes the same door for a request
    that already knows an id (`/assets/DEMO-P-1101A`, a showcase document id). The demo role is untouched,
    and so is a request with no path parameter (nothing to look up).
    """
    # A redacted export is a read sent as POST (it carries options), so it is fenced like one.
    # The routed path: `request.url.path` is rebuilt from the Host header, so a crafted Host skipped the fence.
    reads = request.method in ("GET", "HEAD") or (request.method == "POST" and request.scope["path"].endswith("/redacted"))
    if not reads or not request.path_params:
        return
    token = bearer_token(request)
    if not token:
        return
    user = await resolve_token(token, settings)
    # No user: the route answers 401. Looking the id up first told an anonymous caller which ids are
    # showcase records (404 here, 401 otherwise) and spent a store read per request.
    if user is None or tenant.sees_showcase(user):
        return
    if await tenant.names_showcase_record(db, request.path_params):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found")


async def site_fence(request: Request, settings: SettingsDep, db: DbDep) -> None:
    """Answer 404, for a read or a write, when the record named in the path belongs to another plant.

    Conflicts, changes, review items and documents carry no site column, and none of their routes looked: an engineer of
    one plant could read and decide another's. One check for all of them, so a new route is covered too.
    """
    named = [(table, request.path_params[p]) for p, table in tenant.SITED_BY_LINK.items() if p in request.path_params]
    token = bearer_token(request) if named else None
    user = await resolve_token(token, settings) if token else None
    for table, key in named if user else []:
        await same_plant(db, user, table, key)


async def same_plant(db, user: dict, table: str, key: str) -> None:
    """404 when this record belongs to another plant than the caller's. For a record that the body or the query names;
    `site_fence` does it for every one in the path."""
    if (pinned := site_scope(user, None)) is None:
        return
    site = await tenant.record_site(db, table, key)
    if site and not tenant.on_visible_site(user, site, pinned):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found")


async def same_site_recipient(db, user: dict, recipient_id: str | None, site_id: str) -> None:
    """Refuses an event that sends its brief to someone at another plant: it landed in their inbox, took one of their
    six an hour, and a permit could be signed there. The connector and administrators may address anyone."""
    tenant.guard_recipient(user, recipient_id)
    if not recipient_id or recipient_id == user.get("user_id") or site_scope(user, None) is None:
        return
    elsewhere = HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="The person this is for works at another site.")
    # The event's own site, and no showcase site either: every plant reads what is sent there.
    if recipient_id.startswith("site-"):  # the address everyone of a site reads
        if recipient_id != f"site-{site_id}":
            raise elsewhere
        return
    try:
        uuid.UUID(recipient_id)
        person = await asyncio.to_thread(lambda: db.auth.get_user_by_id(recipient_id).user)
    except (ValueError, AuthApiError):  # a name from the source system, or an account that is gone: nobody to disturb
        return
    works_at = auth_metadata(person).get("site_id")
    if works_at and works_at != site_id:
        raise elsewhere


def refuse_unstorable(value) -> None:
    """422 for text no table can hold: a NUL, half a surrogate pair, or a number that is not one. Stored last, in the
    audit row, it failed after the decision had taken effect. So for lists in lists in lists: stored, they could not be
    read again, and the audit log answered with an error from then on."""
    waiting = [(value, 0)]
    while waiting:
        item, depth = waiting.pop()
        if depth > 20:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="The request is nested too deep.")
        if isinstance(item, dict):
            waiting += [(v, depth + 1) for pair in item.items() for v in pair]
        elif isinstance(item, list):
            waiting += [(v, depth + 1) for v in item]
        elif (isinstance(item, str) and ("\x00" in item or any("\ud800" <= c <= "\udfff" for c in item))) or (
            isinstance(item, float) and not math.isfinite(item)
        ):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="The request holds a character or a number that cannot be stored.",
            )


async def storable_text(request: Request) -> None:
    """`refuse_unstorable` for the address and the body of every request, before the handler writes anything."""
    refuse_unstorable([*request.path_params.values(), *(v for pair in request.query_params.multi_items() for v in pair)])
    kind = request.headers.get("content-type", "").lower()
    if "json" in kind and await request.body():
        try:
            body = await request.json()
        except (ValueError, RecursionError):
            return  # not JSON, or nested too deep to read: the handler says so
        refuse_unstorable(body)
    elif kind.startswith(("multipart/form-data", "application/x-www-form-urlencoded")):
        # A file's name is stored too.
        refuse_unstorable([v if isinstance(v, str) else v.filename for v in (await request.form()).values()])


# Actions a route spends from the demo budget, where one request makes several model calls. An RCA
# investigation plans up to four lookups, then synthesises and checks (`services/rca_agent.py`).
_DEMO_LLM_COST = {"/search/rca-pack": 6}


# One visitor's part of the hourly budget, so a long visit does not use up everybody's. Counted per sign-in and
# never per address: a panel of judges on one network would share an address. A script that signs in again starts
# a new count, and only the shared limit stops it, at DEMO_LLM_ACTIONS_PER_HOUR.
DEMO_LLM_ACTIONS_PER_SIGN_IN = 40


async def _sign_in(request: Request) -> str | None:
    """The sign-in behind the request (a refreshed token keeps it), None when it cannot be read."""
    token = bearer_token(request)
    if not token:
        return None
    try:
        return await asyncio.to_thread(connect().auth.session_id, token)
    except Exception as exc:  # noqa: BLE001 - the shared and per-address counts still apply
        log.warning("demo_cap.sign_in_unread", error=str(exc))
        return None


async def _spend(redis, windows: list[tuple[str, int, int]], cost: int = 1) -> bool:
    """Count one demo action in each (key, seconds, limit) window; False at the first one that is full."""
    for key, ttl, limit in windows:
        used = await (redis.incrby(key, cost) if cost > 1 else redis.incr(key))
        if used == cost:
            await redis.expire(key, ttl)
        if used > limit:
            return False
    return True


async def demo_llm_budget(
    current_user: CurrentUserDep, redis: RedisDep, settings: SettingsDep, request: Request,
) -> None:
    """Cap the demo role's model-backed actions per hour: per sign-in, then for every demo login together.

    The demo account is public, so a visitor could otherwise spend the provider quota. Only the
    demo role is counted; a real account is never limited here. Redis failing must not take the
    action down, so it fails open (the per-IP rate limiter in front still applies).
    """
    if not tenant.is_demo_user(current_user):
        return
    key = f"kairos:demo_budget:{int(time.time() // 3600)}"
    # The routed path: `request.url.path` is rebuilt from the Host header, so a crafted Host paid 1, not 6.
    cost = _DEMO_LLM_COST.get(request.scope["path"], 1)
    windows = [(key, 3600, settings.DEMO_LLM_ACTIONS_PER_HOUR)]
    if sign_in := await _sign_in(request):
        windows.insert(0, (f"{key}:{sign_in}", 3600, DEMO_LLM_ACTIONS_PER_SIGN_IN))
    try:
        allowed = await _spend(redis, windows, cost)
    except Exception as exc:  # noqa: BLE001
        log.warning("demo_budget.redis_unavailable", error=str(exc))
        return
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="The demo has reached its hourly limit for AI-backed actions. Try again later.",
        )


async def demo_visitor(current_user: CurrentUserDep, request: Request) -> str | None:
    """Which demo sign-in this is, None for a real account. All demo logins share one hour of alerts, so each has a
    share of it (`push._demo_has_room`): one visitor used it all, and the others' devices stayed silent."""
    if not tenant.is_demo_user(current_user):
        return None
    from api.middleware.ratelimit import client_ip

    return await _sign_in(request) or client_ip(request)


DemoVisitorDep = Annotated[str | None, Depends(demo_visitor)]


# Caps on what the demo role stores or spends outside the model budget. The demo password
# ships in the public bundle, so a script could fill the showcase vault or promote every showcase item.
# The sign-in cap is what one visitor meets; the address cap leaves room for a room of judges on one
# network, and stops a script that signs in again for each batch. Uploads fail closed when Redis is
# down, because storage is what is at stake; the others fail open, like the model budget.
_DEMO_CAPS = {
    "upload": {"sign_in": 20, "address": 50, "day": 100, "fail_closed": True},
    "promote": {"sign_in": 60, "address": 300},
    "answer": {"sign_in": 60, "address": 300},  # each off-boarding answer adds a review-queue row
    "new record": {"sign_in": 60, "address": 300},  # assets and deviation flags, counted together
    "bulk import": {"sign_in": 10, "address": 50},
    "search": {"sign_in": 300, "address": 1500},  # every search embeds the question with a paid model
    "alerts": {"sign_in": 120, "address": 1500},  # asked for on every visit, and a new browser is sent one alert
    "export": {"sign_in": 60, "address": 300},  # a masked export can call the name-finding model
}


def _demo_cap(kind: str):
    cap = _DEMO_CAPS[kind]

    async def _check(current_user: CurrentUserDep, redis: RedisDep, request: Request) -> None:
        if not tenant.is_demo_user(current_user):
            return
        from api.middleware.ratelimit import client_ip

        now = time.time()
        prefix, hour = f"kairos:demo_cap:{kind.replace(' ', '_')}", int(now // 3600)
        windows = [(f"{prefix}:ip:{client_ip(request)}:{hour}", 3600, cap["address"])]
        if sign_in := await _sign_in(request):
            windows.insert(0, (f"{prefix}:sign_in:{sign_in}:{hour}", 3600, cap["sign_in"]))
        if "day" in cap:
            windows.append((f"{prefix}:day:{int(now // 86400)}", 86400, cap["day"]))
        try:
            allowed = await _spend(redis, windows)
        except Exception as exc:  # noqa: BLE001
            log.warning("demo_cap.redis_unavailable", kind=kind, error=str(exc))
            if cap.get("fail_closed"):
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Demo uploads are paused for a moment. Try again shortly.",
                ) from None
            return
        if not allowed:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"The demo has reached its limit for this action ({kind}). Try again later.",
            )

    return _check


demo_upload_cap = _demo_cap("upload")
demo_promote_cap = _demo_cap("promote")
demo_answer_cap = _demo_cap("answer")
demo_record_cap = _demo_cap("new record")
demo_bulk_cap = _demo_cap("bulk import")
demo_search_cap = _demo_cap("search")
demo_export_cap = _demo_cap("export")
demo_alerts_cap = _demo_cap("alerts")


# Authority 1-3 (regulatory, engineering, OEM) outranks everything in retrieval and clears the safety
# gate, so only these roles may assert it. Others are capped, never rejected, and the response says so.
AUTHORITY_ASSERT_ROLES = frozenset({"admin", "reliability"})
CAPPED_AUTHORITY_LEVEL = 4


def allowed_authority(current_user: dict, requested: int) -> int:
    """The authority level this caller may put on a document or a promoted fact.

    The role itself, not `tenant.has_role`: the public demo account passes as reliability there, and what
    it filed at level 1 cleared the safety gate for every account reading the showcase."""
    return requested if current_user.get("role") in AUTHORITY_ASSERT_ROLES else max(requested, CAPPED_AUTHORITY_LEVEL)


def require_role(*roles: str):
    """
    Dependency factory: raises 403 if the current user's role is not in `roles`.
    Usage: Depends(require_role("engineer", "admin"))

    The demo role passes a gate that names `engineer` or `reliability` (`tenant.has_role`) but never
    one that names only `admin`.
    """
    async def _check(current_user: CurrentUserDep) -> dict:
        user_role = current_user.get("role", "")
        if not tenant.has_role(current_user, *roles):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Role '{user_role}' does not have access. Required: {list(roles)}",
            )
        return current_user
    return _check


def site_scope(current_user: dict, requested: str | None, *, write: bool = False) -> str | None:
    """Resolve the `site_id` a site-filtered read may actually see.

    Tenancy was previously a **client-supplied query parameter**: `GET /assets?site_id=X`
    and the two `/compliance` reads passed whatever the caller typed straight into Cypher, so
    any authenticated user could read any site by editing the URL. The site now comes from the
    verified token, not the request.

    - `admin` and `demo` keep the cross-site view (`requested`, or `None` for all sites).
    - Everyone else is pinned to their own `site_id`; asking for someone else's is a 403 rather
      than a silent re-scope, so a caller is never told it read one site while reading another.
    - With `SHOWCASE_VISIBLE_TO_ALL` a READ may also name a showcase site (the plant sits on its own
      sites), and the callers' filters let showcase rows through (`tenant.on_visible_site`,
      `tenant.pin_site`, `tenant.SITE_PIN_CYPHER`). Another real site stays a 403, whatever the flag
      says. A WRITE (`write=True`) never widens: only the caller's own site.
    - An account with no `site_id` gets nothing. Fail closed: a blank site used to mean
      "no filter" — i.e. every site — which is exactly backwards.

    ponytail: single-site MVP, so this is the whole tenancy boundary for reads that carry a site
    axis. Search filters documents on `access_tags.site_id` (`routers/search._site_visible`); the audit
    log has no site column (accepted).
    """
    # The demo role reads every site, real and showcase, exactly as admin does. What it may WRITE is
    # restricted separately, to showcase rows (`services/tenant.py`).
    if current_user.get("role") in ("admin", "demo"):
        return requested
    own = current_user.get("site_id") or ""
    if not own:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This account has no site assigned; ask an administrator to set one.",
        )
    if requested and requested != own:
        if not write and tenant.sees_showcase(current_user) and tenant.site_group(requested):
            return requested
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Not permitted to read site '{requested}'.",
        )
    return own


# =============================================================================
# Path-parameter validation
# =============================================================================

def valid_quarantine_item_id(item_id: str) -> str:
    """Reject a malformed `quarantine_items.item_id` before it reaches PostgREST.

    `item_id` is a UUID column (`db/schema.sql`), so a non-UUID path segment makes
    PostgREST raise `22P02 invalid input syntax for type uuid`; the client turns that
    into an exception and `main.py`'s global handler turns *that* into a **500**. The
    caller gets a server error for what is only an id that does not exist, and the
    handler's own 404 branch is never reached because the query raises first.

    404 rather than 422: all four routes already answer 404 for a well-formed-but-absent
    id, and to a reviewer both are the same situation - "that item is not there".
    Splitting one user-visible outcome across two status codes on id *shape* would leak
    the column type into the API contract.

    ponytail: guards the id, not the lookup. The four handlers keep their own `select`
    (different columns, different 409 wording); consolidating those is a refactor, not
    this bug. `/events/deviation-flag/{item_id}/resolve` reads the same table, so it
    shares the guard and its slightly more general "quarantine item" wording.
    """
    try:
        uuid.UUID(item_id)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Quarantine item '{item_id}' not found",
        ) from None
    return item_id


QuarantineItemIdDep = Annotated[str, Depends(valid_quarantine_item_id)]


def _uuid_or_404(value: str, label: str) -> str:
    """The same guard for the other UUID-keyed records: a malformed id is a missing one, not a 500."""
    try:
        uuid.UUID(value)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"{label} '{value}' not found") from None
    return value


def valid_brief_id(brief_id: str) -> str:
    return _uuid_or_404(brief_id, "Brief")


def valid_conflict_id(conflict_id: str) -> str:
    return _uuid_or_404(conflict_id, "Conflict")


BriefIdDep = Annotated[str, Depends(valid_brief_id)]
ConflictIdDep = Annotated[str, Depends(valid_conflict_id)]


def valid_offboarding_session_id(session_id: str) -> str:
    """Reject a malformed `offboarding_sessions.id` before it reaches PostgREST.

    Same failure as `valid_quarantine_item_id` above, on a different table: the column is
    UUID, so a non-UUID path segment raised `22P02` and surfaced as a **500** on a public
    route. `GET /elicitation/offboarding/sessions` is the case that exposed it — there is
    no `/sessions` route, so the literal was matched by `/offboarding/{session_id}` and
    looked up as an id. A route that does not exist must answer 404, not 500.

    Fixing the shape is only half of it: the handlers also called `.single()`, which raises
    `PGRST116` on zero rows, so a *well-formed* id for an absent programme 500'd too and
    each handler's own 404 branch was unreachable. Those now use `.maybe_single()`.

    404 rather than 422, for the reason given above — one user-visible outcome ("that
    programme is not there") should not split across two status codes on id shape.

    ponytail: a sibling of the quarantine guard rather than a generalisation of it. Merging
    the two into one factory is a refactor of working code, not this bug.
    """
    try:
        uuid.UUID(session_id)
    except (ValueError, AttributeError, TypeError):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Session '{session_id}' not found",
        ) from None
    return session_id


OffboardingSessionIdDep = Annotated[str, Depends(valid_offboarding_session_id)]
