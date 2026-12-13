"""Per-client-IP rate limit for the public API.

Protects the open endpoints — especially /search/synthesize, which spends paid LLM quota — from a
single client exhausting them for everyone. Fixed-window counter in Redis (the broker/cache we
already run). ponytail: fixed-window is fine here; switch to sliding-window only if burst-at-the-
minute-boundary abuse ever shows up. Fails OPEN if Redis is unreachable — a cache hiccup must not
take the whole API down.
"""

import ipaddress
import json
import os
import time

import structlog
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

from api.config import Settings
from api.dependencies import get_redis

log = structlog.get_logger(__name__)

# Liveness only: uptime probes must never be throttled. `/health` redirects to `/health/`, so both.
# `/health/detailed` is NOT exempt: each call makes five store round-trips, so an unthrottled loop
# drained the free cloud quotas and turned readiness to 503.
_EXEMPT = {"/health", "/health/"}


def _lambda_ip(context: str) -> str:
    """The address Lambda recorded for the call, or "unknown" (one shared bucket, never unlimited).

    An IPv6 caller counts by its /64: one visitor holds that whole block, so a limit per address is
    no limit.
    """
    try:
        ip = ipaddress.ip_address(json.loads(context)["http"]["sourceIp"])
    except (ValueError, KeyError, TypeError):
        return "unknown"
    return str(ip) if ip.version == 4 else str(ipaddress.ip_network((ip, 64), strict=False))


def client_ip(request: Request) -> str:
    """The caller's IP. Behind Caddy, request.client is the proxy, so trust the first X-Forwarded-For
    hop (the API is bound to loopback, so only Caddy can set it).

    A Lambda function URL passes a caller's own X-Forwarded-For through untouched, so there only the
    request context counts: the web adapter overwrites that header. Behind Caddy it is the caller's to
    set, so it is read on Lambda alone (the runtime sets AWS_LAMBDA_FUNCTION_NAME)."""
    if "AWS_LAMBDA_FUNCTION_NAME" in os.environ:
        return _lambda_ip(request.headers.get("x-amzn-request-context", ""))
    fwd = request.headers.get("x-forwarded-for", "")
    return fwd.split(",")[0].strip() or (request.client.host if request.client else "unknown")


class RateLimitMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, settings: Settings, limit_per_minute: int):
        super().__init__(app)
        self._settings = settings
        self._limit = limit_per_minute

    async def dispatch(self, request: Request, call_next):
        if self._limit <= 0 or request.scope["path"] in _EXEMPT:
            return await call_next(request)

        key = f"ratelimit:{client_ip(request)}:{int(time.time()) // 60}"

        try:
            redis = await get_redis(self._settings)
            count = await redis.incr(key)
            if count == 1:
                await redis.expire(key, 60)
        except Exception as exc:  # noqa: BLE001 — fail open, availability over strict limiting
            log.warning("ratelimit.redis_unavailable", error=str(exc))
            return await call_next(request)

        if count > self._limit:
            return JSONResponse(
                status_code=429,
                content={"detail": "Rate limit exceeded. Please slow down and retry shortly."},
                headers={"Retry-After": "60"},
            )
        return await call_next(request)
