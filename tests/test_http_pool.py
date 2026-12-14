"""Pooled outbound HTTP client + embedding cache (services/http.py, services/llm.py).

Pure logic — no network, no services. These guard two things that fail silently:
a client reused across a dead event loop, and a cache that serves a stale vector.
"""

import asyncio

import pytest

from api.services.http import close_shared_client, shared_client
from api.services.llm import _LRU


async def test_same_loop_reuses_one_client():
    a = shared_client(30.0)
    b = shared_client(30.0)
    assert a is b, "a second call in the same loop must reuse the pooled client"
    await close_shared_client()


def test_new_event_loop_gets_a_fresh_client():
    """
    An AsyncClient binds to the loop that created it. Celery runs each task under a fresh
    asyncio.run() loop, so a globally cached client would be handed to a dead loop.
    """
    ids = []

    async def grab():
        client = shared_client(30.0)
        ids.append(id(client))
        # Deliberately do NOT close: this simulates a worker loop exiting mid-flight.

    asyncio.run(grab())
    asyncio.run(grab())
    assert len(ids) == 2
    assert ids[0] != ids[1], "each event loop must get its own client"


async def test_closed_client_is_replaced():
    first = shared_client(30.0)
    await first.aclose()
    second = shared_client(30.0)
    assert second is not first, "a closed client must not be handed out again"
    assert not second.is_closed
    await close_shared_client()


async def test_close_is_idempotent():
    shared_client(30.0)
    await close_shared_client()
    await close_shared_client()  # must not raise on an already-drained pool


# --- embedding cache ---------------------------------------------------------------

def test_cache_returns_stored_vector_and_counts_hits():
    cache = _LRU(maxsize=4)
    key = ("retrieval.query", "max allowable pressure")
    assert cache.get(key) is None
    assert cache.misses == 1

    cache.put(key, [0.1, 0.2, 0.3])
    assert cache.get(key) == [0.1, 0.2, 0.3]
    assert cache.hits == 1


def test_cache_never_stores_a_failed_embedding():
    """A failed Jina call returns []. Caching that would poison every later search."""
    cache = _LRU()
    cache.put(("retrieval.query", "q"), [])
    assert len(cache) == 0
    assert cache.get(("retrieval.query", "q")) is None


def test_cache_evicts_least_recently_used():
    cache = _LRU(maxsize=2)
    cache.put(("t", "a"), [1.0])
    cache.put(("t", "b"), [2.0])
    cache.get(("t", "a"))            # 'a' becomes most recent
    cache.put(("t", "c"), [3.0])     # evicts 'b'
    assert cache.get(("t", "a")) == [1.0]
    assert cache.get(("t", "b")) is None
    assert cache.get(("t", "c")) == [3.0]


def test_task_is_part_of_the_cache_key():
    """jina-embeddings-v3 returns different vectors per task — keys must not collide."""
    cache = _LRU()
    cache.put(("retrieval.query", "seal failure"), [1.0])
    cache.put(("retrieval.passage", "seal failure"), [2.0])
    assert cache.get(("retrieval.query", "seal failure")) == [1.0]
    assert cache.get(("retrieval.passage", "seal failure")) == [2.0]


def test_neo4j_keep_warm_reads_every_tick_and_survives_a_failed_one(monkeypatch):
    # A page load after a quiet minute waited 0.7 to 6 s for a new routing table and a liveness RESET
    # per pooled connection before its first Neo4j query; the loop keeps the pool from going cold.
    from api import dependencies, main

    queries, ticks = [], []

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def run(self, cypher):
            queries.append(cypher)
            if len(queries) == 1:
                raise RuntimeError("Aura blip")  # the next tick must still run
            return self

        async def consume(self):
            return None

    class Driver:
        def session(self, database=None):
            return Session()

    async def fake_driver(settings):
        return Driver()

    async def fake_sleep(seconds):
        ticks.append(seconds)
        if len(ticks) > 3:
            raise asyncio.CancelledError

    monkeypatch.setattr(dependencies, "get_neo4j_driver", fake_driver)
    monkeypatch.setattr(main.asyncio, "sleep", fake_sleep)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(main._neo4j_keep_warm_loop())
    assert queries == ["RETURN 1"] * 4  # the first before any wait: a new process starts with a cold pool
    assert ticks[0] < 30  # under the pool's 30 s liveness window


@pytest.mark.parametrize(("on_lambda", "expected"), [(True, ["opa"]), (False, ["stores"])])
def test_a_lambda_copy_waits_for_opa_and_skips_the_store_checks(monkeypatch, on_lambda, expected):
    from api import main

    calls = []

    def record(name):
        async def step():
            calls.append(name)

        return step

    monkeypatch.setattr(main, "_wait_for_opa", record("opa"))
    monkeypatch.setattr(main, "_ensure_stores", record("stores"))
    monkeypatch.setattr(main, "_neo4j_keep_warm_loop", record("warm"))
    if on_lambda:
        monkeypatch.setenv("AWS_LAMBDA_FUNCTION_NAME", "kairos-api")
    else:
        monkeypatch.delenv("AWS_LAMBDA_FUNCTION_NAME", raising=False)

    async def start():
        async with main.lifespan(main.app):
            return list(calls)

    assert asyncio.run(start()) == expected


def test_the_port_stays_closed_until_opa_answers(monkeypatch):
    from types import SimpleNamespace

    import httpx

    from api import main
    from api.services import http

    replies = [httpx.ConnectError("not up"), SimpleNamespace(status_code=500), SimpleNamespace(status_code=200)]

    async def get(url, timeout):
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(http, "shared_client", lambda: SimpleNamespace(get=get))
    asyncio.run(main._wait_for_opa())
    assert replies == []


@pytest.mark.parametrize(("failure", "answer"), [(None, "ok"), (RuntimeError("asleep"), "error")])
def test_the_wake_up_call_waits_for_every_store_and_never_raises(monkeypatch, failure, answer):
    from types import SimpleNamespace

    from api.routers import health

    asked = []

    async def verify_connectivity():
        asked.append(1)
        if failure:
            raise failure

    driver = SimpleNamespace(verify_connectivity=verify_connectivity)
    assert asyncio.run(health.warm(driver, SimpleNamespace(DSQL_ENDPOINT="", COGNITO_USER_POOL_ID=""))) == {"neo4j": answer}
    assert asked == [1]

    from api import cognito, dsql

    monkeypatch.setattr(dsql, "warm", lambda: asked.append("dsql"))
    monkeypatch.setattr(cognito, "warm", asked.append)
    assert asyncio.run(health.warm(driver, SimpleNamespace(DSQL_ENDPOINT="x", COGNITO_USER_POOL_ID="p"))) == {
        "neo4j": answer, "dsql": "ok", "cognito": "ok"}
    assert sorted(asked, key=str) == [1, 1, "dsql", "p"]


def test_the_api_never_opens_more_than_five_redis_connections(monkeypatch):
    """Redis Cloud's free plan refuses the 31st connection, and the API used to open one per call in flight."""
    from types import SimpleNamespace

    from api import dependencies as deps

    async def run():
        open_now, most = 0, 0

        async def answer(reader, writer):
            nonlocal open_now, most
            open_now += 1
            most = max(most, open_now)
            while line := await reader.readline():
                if line.strip().upper() == b"PING":
                    await asyncio.sleep(0.01)
                    writer.write(b"+PONG\r\n")
                elif line.startswith(b"*") and line.strip() != b"*1":
                    writer.write(b"+OK\r\n")  # the client's hello: CLIENT SETINFO
            open_now -= 1
            writer.close()

        server = await asyncio.start_server(answer, "127.0.0.1", 0)
        url = f"redis://127.0.0.1:{server.sockets[0].getsockname()[1]}"
        monkeypatch.setattr(deps, "_redis_client", None)
        client = await deps.get_redis(SimpleNamespace(REDIS_URL=url, REDIS_PASSWORD="", REDIS_DB_CACHE=0))
        assert all(await asyncio.gather(*(client.ping() for _ in range(40))))
        await asyncio.sleep(0.05)
        left = open_now
        await client.aclose()
        server.close()
        return most, left

    assert asyncio.run(run()) == (5, 5)
    # A sleeping Lambda copy keeps what it left open, so there each use closes its own.
    monkeypatch.setenv("AWS_LAMBDA_FUNCTION_NAME", "kairos-api")
    assert asyncio.run(run()) == (5, 0)


def test_a_redis_connection_that_will_not_close_still_gives_its_slot_back():
    from redis.asyncio.connection import Connection

    from api.dependencies import _ReleasingPool

    class Writer:
        def close(self):
            pass

        async def wait_closed(self):
            await asyncio.sleep(60)

    async def run():
        pool = _ReleasingPool(connection_class=Connection, max_connections=1, timeout=0.05, socket_connect_timeout=0.05)
        connection = pool.get_available_connection()
        connection._reader, connection._writer = object(), Writer()
        await pool.release(connection)
        return bool(pool.can_get_connection()), connection.is_connected

    assert asyncio.run(run()) == (True, False)


def test_a_lambda_copy_replaces_its_store_clients_after_a_sleep_and_only_then(monkeypatch):
    from api import dependencies as deps
    from api.middleware import wake

    now, closed, seen = [1000.0], [], []

    class Driver:
        async def close(self):
            closed.append(self)

    async def app(_scope, _receive, _send):
        if deps._neo4j_driver is None:
            deps._neo4j_driver = Driver()
        seen.append(deps._neo4j_driver)
        await asyncio.sleep(0)

    async def run():
        copy = wake.WakeMiddleware(app)
        for gap in (0, 20, 300):
            now[0] += gap
            await copy({}, None, None)
        await copy._closing

    monkeypatch.setattr(deps, "_neo4j_driver", None)
    monkeypatch.setattr(wake.time, "time", lambda: now[0])
    asyncio.run(run())
    assert seen[0] is seen[1] is not seen[2]
    assert closed == [seen[0]]


def test_an_unhandled_error_is_a_500_the_browser_can_read_and_goes_no_further():
    from fastapi.testclient import TestClient

    from api.main import create_app

    app = create_app()

    @app.get("/health/boom")
    async def boom():
        raise RuntimeError("store gone")

    # raise_server_exceptions: an error that got past the middleware would fail this call.
    reply = TestClient(app, raise_server_exceptions=True).get("/health/boom", headers={"Origin": "http://localhost:3000"})
    assert reply.status_code == 500 and "store gone" not in reply.text
    assert reply.headers["access-control-allow-origin"] == "http://localhost:3000"
