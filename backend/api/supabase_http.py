"""
Every Supabase REST session in this process speaks HTTP/1.1, or is answered by DSQL (`DSQL_ENDPOINT`, api/dsql.py).

postgrest-py builds its own `httpx.Client(http2=True)` when it is given none. The Supabase client is
shared by the whole process and every read runs in a worker thread (`asyncio.to_thread`); on one
HTTP/2 connection those threads share h2's stream table, which is not thread-safe, and a race
surfaced as `KeyError: <stream id>` and a 500 (seen on GET /events/). An HTTP/1.1 pool gives each
in-flight request its own connection. `install` swaps the library's session for one with the same
settings over HTTP/1.1, so the ~30 `create_client` call sites (API, workers, scripts) need no change.

A dropped pooled connection (Supabase closes idle ones; the next request failed with
`RemoteProtocolError` and the endpoint returned 500) is retried by postgrest-py itself since 2.x:
GET and HEAD only, on a network error or a 503/520, up to three times. Writes are never replayed,
since one that died mid-flight may already have been applied. `tests/test_supabase_http.py` pins
that behaviour, so an upgrade that drops it fails there rather than in production.
"""

import httpx
from postgrest._sync.client import SyncPostgrestClient


def install() -> None:
    """Make every SyncPostgrestClient built without an explicit client use HTTP/1.1, or DSQL. Idempotent."""
    original = SyncPostgrestClient.__init__
    if getattr(original, "_http1", False):
        return

    def __init__(self, *args, http_client: httpx.Client | None = None, **kwargs) -> None:
        original(self, *args, http_client=http_client, **kwargs)
        if http_client is None:
            # The library's own HTTP/2 session, rebuilt with the same settings over HTTP/1.1. It has
            # opened no connection yet, so closing it costs nothing.
            own = self.session
            transport = None
            from api.config import get_settings

            if get_settings().DSQL_ENDPOINT:
                from api.dsql import DsqlTransport

                transport = DsqlTransport()
            self.session = httpx.Client(
                base_url=own.base_url,
                headers=own.headers,
                timeout=own.timeout,
                verify=self.verify,
                follow_redirects=True,
                http2=False,
                transport=transport,
            )
            own.close()

    __init__._http1 = True
    SyncPostgrestClient.__init__ = __init__


def is_range_past_end(exc: Exception) -> bool:
    """PostgREST's PGRST103 (HTTP 416): a page range past the last row. Paged lists answer it with an
    empty page and the real total; every other error must still raise (a broken read once showed as
    an empty page with a total, and nothing was logged)."""
    return getattr(exc, "code", None) == "PGRST103" or "PGRST103" in str(exc)
