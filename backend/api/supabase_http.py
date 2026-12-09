"""
Retry a Supabase REST read once when its pooled connection turns out to be dead, on HTTP/1.1.

postgrest-py 0.16 builds its own `httpx.Client(http2=True)` and exposes no way to configure it, so
`_create_session` below replaces it (HTTP/1.1, see there). Supabase closes idle connections; the next request that reuses one fails with
`RemoteProtocolError` ("Server disconnected" / `ConnectionTerminated`) and the endpoint returns 500.
This was recorded in `status.md` as intermittent and cloud-side, and it surfaced as a crash screen
in QA. httpx drops the dead connection from the pool when it fails, so one immediate retry lands
on a fresh connection.

Only GET and HEAD are retried. A write that died mid-flight may already have been applied, and
replaying it could insert a duplicate row, so writes still raise.

ponytail: this replaces the library's session factory. Swap it for a custom `httpx_client` in
`ClientOptions` once supabase-py is upgraded to a version that accepts one.
"""

import httpx
import structlog
from postgrest._sync.client import SyncPostgrestClient
from postgrest.utils import SyncClient

log = structlog.get_logger(__name__)

_IDEMPOTENT = frozenset({"GET", "HEAD"})
_STALE_CONNECTION = (httpx.RemoteProtocolError, httpx.ReadError)


class RetryStaleConnection(httpx.BaseTransport):
    """Transport wrapper: retry an idempotent request once after a dropped connection."""

    def __init__(self, inner: httpx.BaseTransport) -> None:
        self._inner = inner

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        try:
            return self._inner.handle_request(request)
        except _STALE_CONNECTION as exc:
            if request.method not in _IDEMPOTENT:
                raise
            log.warning("supabase.stale_connection_retry", method=request.method, path=request.url.path,
                        error=type(exc).__name__)
            return self._inner.handle_request(request)

    def close(self) -> None:
        self._inner.close()


def _create_session(self, base_url, headers, timeout, verify=True) -> SyncClient:
    # postgrest-py's settings (redirects, timeout, headers) plus the retry wrapper, but HTTP/1.1, not its
    # HTTP/2. The Supabase client is shared by the whole process and every read runs in a worker thread
    # (`asyncio.to_thread`); on one HTTP/2 connection those threads share h2's stream table, which is not
    # thread-safe, and a race surfaced as `KeyError: <stream id>` and a 500 (seen on GET /events/). An
    # HTTP/1.1 pool gives each in-flight request its own connection. With an explicit transport httpx
    # ignores the client-level http2/verify, so they go on the transport.
    return SyncClient(
        base_url=base_url,
        headers=headers,
        timeout=timeout,
        follow_redirects=True,
        transport=RetryStaleConnection(httpx.HTTPTransport(http2=False, verify=verify)),
    )


def install() -> None:
    """Route every PostgREST session in this process through `RetryStaleConnection`. Idempotent."""
    if getattr(SyncPostgrestClient.create_session, "_retry_stale_connection", False):
        return
    _create_session._retry_stale_connection = True
    SyncPostgrestClient.create_session = _create_session


def is_range_past_end(exc: Exception) -> bool:
    """PostgREST's PGRST103 (HTTP 416): a page range past the last row. Paged lists answer it with an
    empty page and the real total; every other error must still raise (a broken read once showed as
    an empty page with a total, and nothing was logged)."""
    return getattr(exc, "code", None) == "PGRST103" or "PGRST103" in str(exc)
