"""Verified-token cache (auth hot path) — pure logic, no network."""

from api import dependencies as deps


def _clear():
    deps._auth_cache.clear()


def test_cache_put_and_get():
    _clear()
    user = {"user_id": "u1", "role": "engineer"}
    deps._auth_cache_put("tok-abc", user, ttl=60)
    assert deps._auth_cache_get("tok-abc") == user


def test_cache_disabled_when_ttl_zero():
    _clear()
    deps._auth_cache_put("tok-x", {"user_id": "u"}, ttl=0)
    assert deps._auth_cache_get("tok-x") is None  # ttl<=0 → not cached (strict mode)


def test_cache_miss_for_unknown_token():
    _clear()
    assert deps._auth_cache_get("never-seen") is None


def test_cache_expiry_bounds_revocation_staleness(monkeypatch):
    _clear()
    clock = [1000.0]
    monkeypatch.setattr(deps.time, "monotonic", lambda: clock[0])
    deps._auth_cache_put("tok-exp", {"user_id": "u"}, ttl=60)
    assert deps._auth_cache_get("tok-exp") is not None   # within TTL → served from cache
    clock[0] += 61                                        # past TTL
    assert deps._auth_cache_get("tok-exp") is None        # re-verify (revocation catches up)


def test_concurrent_checks_of_one_token_share_one_supabase_call(monkeypatch):
    # A page load sends ~20 requests with one token. On a cache miss each used to make its own
    # Supabase round-trip, which queued the overview's reads past the client's 4 s timeout.
    import asyncio
    import threading
    from types import SimpleNamespace

    from api.config import Settings

    _clear()
    deps._rejected_tokens.clear()
    calls = []

    def get_user(token):
        calls.append(token)
        threading.Event().wait(0.05)  # a real round-trip takes time, so the others arrive mid-flight
        user = SimpleNamespace(id="u-1", email="u@kairos.local", app_metadata={"role": "engineer"})
        return SimpleNamespace(user=user)

    monkeypatch.setattr(deps, "create_client", lambda *a, **k: SimpleNamespace(auth=SimpleNamespace(get_user=get_user)))
    settings = Settings(_env_file=None, AUTH_CACHE_TTL_SECONDS=0)  # no cache: only the sharing can dedupe

    async def burst():
        return await asyncio.gather(*[deps.resolve_token("tok-burst", settings) for _ in range(20)])

    users = asyncio.run(burst())
    assert calls == ["tok-burst"]
    assert all(u and u["role"] == "engineer" for u in users)
    assert deps._verifying == {}  # nothing left behind once the check is done


def test_a_supabase_outage_answers_503_for_the_whole_burst_not_401(monkeypatch):
    # A transport error used to read as "token rejected": every request of the page got a 401 and
    # the frontend signed the user out. Unavailable is not invalid, and nothing is cached as rejected.
    import asyncio
    from types import SimpleNamespace

    import pytest

    from api.config import Settings

    _clear()
    deps._rejected_tokens.clear()

    def get_user(_token):
        raise ConnectionError("supabase unreachable")

    monkeypatch.setattr(deps, "create_client", lambda *a, **k: SimpleNamespace(auth=SimpleNamespace(get_user=get_user)))
    settings = Settings(_env_file=None, AUTH_CACHE_TTL_SECONDS=0)

    async def burst():
        return await asyncio.gather(*[deps.resolve_token("tok-down", settings) for _ in range(5)], return_exceptions=True)

    results = asyncio.run(burst())
    assert all(isinstance(r, deps.AuthUnavailable) and r.status_code == 503 for r in results)
    assert not deps._rejected_recently("tok-down")
    assert deps._verifying == {}
    with pytest.raises(deps.AuthUnavailable):
        asyncio.run(deps.resolve_token("tok-down", settings))
