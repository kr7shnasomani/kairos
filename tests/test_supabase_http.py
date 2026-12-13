"""Service-free: Supabase REST sessions use HTTP/1.1, reads survive a dropped pooled connection and
writes are never replayed.

Cloud Supabase closes idle connections, and the next request on one failed with
`RemoteProtocolError: Server disconnected`, a 500 on /briefs, /governance/conflicts and others.
postgrest-py 2.x retries such a read itself; these tests pin that, so an upgrade that drops it fails
here.
"""

import httpx
import pytest
from postgrest._sync import request_builder
from postgrest._sync.client import SyncPostgrestClient

import api  # noqa: F401  importing the package installs the HTTP/1.1 session

BASE = "https://example.supabase.co/rest/v1"


class _Flaky(httpx.BaseTransport):
    """Fails the first `failures` requests the way a dead pooled connection does, then succeeds."""

    def __init__(self, failures: int) -> None:
        self.failures = failures
        self.calls = 0

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        self.calls += 1
        if self.calls <= self.failures:
            raise httpx.RemoteProtocolError("Server disconnected", request=request)
        return httpx.Response(200, json=[{"ok": True}], request=request)


@pytest.fixture
def flaky(monkeypatch):
    monkeypatch.setattr(request_builder.time, "sleep", lambda _s: None)  # no back-off in tests

    def make(failures: int) -> tuple[SyncPostgrestClient, _Flaky]:
        inner = _Flaky(failures)
        client = httpx.Client(base_url=BASE, transport=inner)
        return SyncPostgrestClient(BASE, headers={"apikey": "k"}, http_client=client), inner

    return make


def test_a_read_on_a_dead_connection_is_retried(flaky):
    pg, inner = flaky(1)
    assert pg.from_("briefs").select("*").execute().data == [{"ok": True}]
    assert inner.calls == 2


def test_a_write_is_never_replayed(flaky):
    pg, inner = flaky(1)
    with pytest.raises(httpx.RemoteProtocolError):
        pg.from_("audit_log").insert({"action": "x"}).execute()
    assert inner.calls == 1


def test_sessions_use_http1_so_worker_threads_never_share_an_h2_stream_table():
    """Every read runs in `asyncio.to_thread` on one shared client. Over HTTP/2 those threads share
    h2's stream table, which is not thread-safe: a race raised `KeyError: <stream id>` as a 500."""
    pg = SyncPostgrestClient(BASE, headers={"apikey": "k"})
    pool = pg.session._transport._pool
    assert pool._http2 is False and pool._http1 is True
    # The library's own settings survive the swap.
    assert str(pg.session.base_url).startswith(BASE)
    assert pg.session.headers["apikey"] == "k"
    assert pg.session.follow_redirects is True
    assert pg.session.timeout.read == 120


def test_a_client_the_caller_supplies_is_left_alone():
    own = httpx.Client(base_url=BASE, http2=True)
    assert SyncPostgrestClient(BASE, http_client=own).session is own


def test_the_supabase_client_reads_over_http1():
    from supabase import create_client

    sb = create_client("https://example.supabase.co", "k")
    assert sb.postgrest.session._transport._pool._http2 is False
