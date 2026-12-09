"""Security review, group AUTH/ROLES/SECRETS — pure logic, no stack, secrets or network.

Covers H1 (role from app_metadata), H7 boot guard, L1 logout, L4 constant-time key compare,
L5 APP_ENV fails closed, L6 generic auth errors, L7 /health/detailed gated, and the seeded-password
move into the environment.
"""

import asyncio
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from fastapi.security import HTTPAuthorizationCredentials

from api import dependencies as deps
from api.config import Settings, get_settings
from api.dependencies import resolve_token
from api.routers import auth as auth_router
from api.routers import health as health_router
from scripts import migrate_roles_to_app_metadata as migrate
from scripts import seed_users

PROD_SAFE = dict(
    _env_file=None,
    APP_DEBUG=False,
    APP_SECRET_KEY="prod-secret",
    INTERNAL_API_KEY="prod-internal-key",
    NEO4J_PASSWORD="prod-neo4j-pw",
    SUPABASE_SERVICE_ROLE_KEY="svc",
    SUPABASE_JWT_SECRET="jwt",
    MOC_WEBHOOK_SECRET="hook",
)


def _settings(**over) -> Settings:
    return Settings(_env_file=None, INTERNAL_API_KEY="internal-test-key", AUTH_CACHE_TTL_SECONDS=0, **over)


# =============================================================================
# H1: authorization data comes from app_metadata, never user_metadata
# =============================================================================


def _fake_supabase(user):
    auth = SimpleNamespace(get_user=lambda token: SimpleNamespace(user=user))
    return lambda *a, **k: SimpleNamespace(auth=auth)


def _user(app=None, meta=None):
    return SimpleNamespace(id="u-1", email="u@kairos.local", app_metadata=app, user_metadata=meta)


def test_role_and_site_come_from_app_metadata(monkeypatch):
    monkeypatch.setattr(deps, "create_client", _fake_supabase(_user({"role": "engineer", "site_id": "SITE_9"})))
    out = asyncio.run(resolve_token("tok", _settings()))
    assert (out["role"], out["site_id"]) == ("engineer", "SITE_9")


def test_self_edited_user_metadata_cannot_grant_a_role(monkeypatch):
    # The exploit: PUT /auth/v1/user {"data": {"role": "admin", "site_id": "X"}} as yourself.
    monkeypatch.setattr(
        deps, "create_client", _fake_supabase(_user(app={}, meta={"role": "admin", "site_id": "SITE_X"}))
    )
    # No app_metadata role means no access at all (it used to fall back to field_worker).
    assert asyncio.run(resolve_token("tok", _settings())) is None


def test_a_token_supabase_calls_invalid_is_not_reverified_for_a_while(monkeypatch):
    from gotrue.errors import AuthInvalidJwtError

    deps._auth_cache.clear()
    deps._rejected_tokens.clear()
    calls = []

    def _invalid(*a, **k):
        def get_user(token):
            calls.append(token)
            raise AuthInvalidJwtError("invalid JWT")
        return SimpleNamespace(auth=SimpleNamespace(get_user=get_user))

    monkeypatch.setattr(deps, "create_client", _invalid)
    assert asyncio.run(resolve_token("bad-tok", _settings())) is None
    assert asyncio.run(resolve_token("bad-tok", _settings())) is None
    assert calls == ["bad-tok"]
    deps._rejected_tokens.clear()


def test_a_network_failure_is_not_cached_as_a_rejection(monkeypatch):
    deps._auth_cache.clear()
    deps._rejected_tokens.clear()

    def _down(*a, **k):
        raise ConnectionError("supabase unreachable")

    monkeypatch.setattr(deps, "create_client", _down)
    # Unavailable, not invalid: a 503 the client retries, never a 401 that signs the user out.
    with pytest.raises(deps.AuthUnavailable):
        asyncio.run(resolve_token("good-tok", _settings()))
    assert not deps._rejected_recently("good-tok")


def test_user_metadata_cannot_override_app_metadata(monkeypatch):
    monkeypatch.setattr(
        deps,
        "create_client",
        _fake_supabase(_user(app={"role": "compliance", "site_id": "S1"}, meta={"role": "admin"})),
    )
    assert asyncio.run(resolve_token("tok", _settings()))["role"] == "compliance"


def test_missing_app_metadata_is_no_access(monkeypatch):
    """Least privilege is none: a token with no role (a re-enabled signup, an anonymous sign-in, an
    OAuth identity) used to become field_worker and could search, read briefs and synthesize."""
    monkeypatch.setattr(deps, "create_client", _fake_supabase(_user(app=None, meta=None)))
    assert asyncio.run(resolve_token("tok", _settings())) is None


# =============================================================================
# H1: migration script is additive and dry-run by default
# =============================================================================


def test_plan_copies_missing_keys_without_overwriting():
    u = _user(app={"provider": "email", "role": "engineer"}, meta={"role": "admin", "site_id": "SITE_001"})
    assert migrate.plan_for(u) == {"provider": "email", "role": "engineer", "site_id": "SITE_001"}


def test_plan_skips_unknown_roles_and_noops():
    assert migrate.plan_for(_user(app={}, meta={"role": "superuser"})) is None
    assert migrate.plan_for(_user(app={"role": "admin", "site_id": "S"}, meta={"role": "admin"})) is None
    assert migrate.plan_for(_user(app=None, meta=None)) is None


class _FakeAdmin:
    def __init__(self, users):
        self.users, self.updates = users, []

    def list_users(self, page=None, per_page=None):
        return self.users if page == 1 else []

    def update_user_by_id(self, uid, attrs):
        self.updates.append((uid, attrs))


def _run_migration(monkeypatch, argv):
    admin = _FakeAdmin([_user(app={}, meta={"role": "reliability", "site_id": "SITE_001", "name": "R"})])
    monkeypatch.setattr(migrate, "create_client", lambda *a, **k: SimpleNamespace(auth=SimpleNamespace(admin=admin)))
    assert migrate.main(argv) == 0
    return admin


def test_migration_dry_run_writes_nothing(monkeypatch):
    assert _run_migration(monkeypatch, []).updates == []


def test_migration_apply_writes_app_metadata_only(monkeypatch):
    updates = _run_migration(monkeypatch, ["--apply"]).updates
    assert updates == [("u-1", {"app_metadata": {"role": "reliability", "site_id": "SITE_001", "name": "R"}})]


# =============================================================================
# L4: constant-time internal key compare
# =============================================================================


def test_internal_key_uses_compare_digest(monkeypatch):
    calls = []
    real = deps.hmac.compare_digest
    monkeypatch.setattr(deps.hmac, "compare_digest", lambda a, b: calls.append(1) or real(a, b))
    assert asyncio.run(resolve_token("internal-test-key", _settings()))["role"] == "admin"
    assert calls


def test_internal_key_mismatch_and_non_ascii_do_not_authenticate(monkeypatch):
    def _no_supabase(*a, **k):
        from gotrue.errors import AuthInvalidJwtError
        raise AuthInvalidJwtError("rejected")

    monkeypatch.setattr(deps, "create_client", _no_supabase)
    deps._auth_cache.clear()
    for token in ("internal-test-kex", "internal-test-ke", "ключ-ключ", ""):
        assert asyncio.run(resolve_token(token, _settings())) is None


# =============================================================================
# L5: only an exact (normalised) "development" enables dev conveniences
# =============================================================================


@pytest.mark.parametrize("raw", ["Production", " PRODUCTION ", "production"])
def test_app_env_is_normalised(raw):
    assert Settings(APP_ENV=raw, **PROD_SAFE).APP_ENV == "production"


@pytest.mark.parametrize("raw", ["Development", " development "])
def test_development_spelling_is_normalised(raw):
    s = Settings(_env_file=None, APP_ENV=raw, APP_DEBUG=True)
    assert s.is_development and s.dev_bypass_allowed


@pytest.mark.parametrize("env", ["prod", "staging", "dev", "test", "devel", ""])
def test_unrecognised_env_is_not_development(env):
    s = Settings(APP_ENV=env, **PROD_SAFE)
    assert not s.is_development and not s.dev_bypass_allowed


@pytest.mark.parametrize("env", ["prod", "staging", "Prod", "test"])
def test_unrecognised_env_still_refuses_default_admin_key(env):
    with pytest.raises(ValueError, match="INTERNAL_API_KEY"):
        Settings(_env_file=None, APP_ENV=env, APP_DEBUG=False)


def test_rate_limit_is_off_only_in_development():
    import api.main as main

    src = Path(main.__file__).read_text()
    assert "0 if settings.is_development else settings.RATE_LIMIT_PER_MINUTE" in src


# =============================================================================
# H7 (config part): MoC webhook secret is part of the production boot guard
# =============================================================================


def test_production_refuses_without_moc_webhook_secret():
    bad = {**PROD_SAFE, "MOC_WEBHOOK_SECRET": None}
    with pytest.raises(ValueError, match="MOC_WEBHOOK_SECRET"):
        Settings(APP_ENV="production", **bad)
    with pytest.raises(ValueError, match="MOC_WEBHOOK_SECRET"):
        Settings(APP_ENV="production", **{**PROD_SAFE, "MOC_WEBHOOK_SECRET": ""})


def test_development_does_not_need_moc_webhook_secret():
    Settings(_env_file=None, APP_ENV="development", MOC_WEBHOOK_SECRET=None)


# =============================================================================
# L6: generic login/refresh errors; the upstream detail is logged, not returned
# =============================================================================


def _raising_client(message):
    def _boom(*a, **k):
        raise RuntimeError(message)

    auth = SimpleNamespace(sign_in_with_password=_boom, refresh_session=_boom)
    return lambda *a, **k: SimpleNamespace(auth=auth)


def _rejecting_client():
    """Supabase's answer to a wrong password: AuthApiError, status 400."""
    from gotrue.errors import AuthApiError

    def _reject(*a, **k):
        raise AuthApiError("Invalid login credentials", 400, "invalid_credentials")

    auth = SimpleNamespace(sign_in_with_password=_reject)
    return lambda *a, **k: SimpleNamespace(auth=auth)


class _MemRedis:
    """Enough of redis.asyncio for the login throttle."""

    def __init__(self):
        self.store: dict[str, int] = {}
        self.ttl: dict[str, int] = {}

    async def mget(self, *keys):
        return [self.store.get(k) for k in keys]

    async def incr(self, key):
        self.store[key] = self.store.get(key, 0) + 1
        return self.store[key]

    async def expire(self, key, seconds, nx=False):
        if not (nx and key in self.ttl):
            self.ttl[key] = seconds
        return True

    async def delete(self, key):
        self.store.pop(key, None)
        self.ttl.pop(key, None)

    def lapse(self):
        """The window ends: every counter expires."""
        self.store.clear()
        self.ttl.clear()

    async def decr(self, key):
        self.store[key] = self.store.get(key, 0) - 1
        return self.store[key]


def _login_request(ip="203.0.113.9"):
    return SimpleNamespace(headers={"x-forwarded-for": ip}, client=None)


def test_login_does_not_echo_upstream_error(monkeypatch):
    monkeypatch.setattr(auth_router, "create_client", _rejecting_client())
    with pytest.raises(HTTPException) as exc:
        asyncio.run(auth_router.login(auth_router.LoginRequest(email="a@b.c", password="x"), _login_request(), _settings(), _MemRedis()))
    assert exc.value.status_code == 401
    assert exc.value.detail == "Invalid credentials"


def test_an_outage_says_sign_in_is_unavailable_without_echoing_upstream(monkeypatch):
    monkeypatch.setattr(auth_router, "create_client", _raising_client("Invalid login credentials: no such user"))
    with pytest.raises(HTTPException) as exc:
        asyncio.run(auth_router.login(auth_router.LoginRequest(email="a@b.c", password="x"), _login_request(), _settings(), _MemRedis()))
    assert exc.value.status_code == 503
    assert "no such user" not in exc.value.detail


def _login_codes(redis, attempts, ip="203.0.113.9"):
    codes = []
    for _ in range(attempts):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(auth_router.login(auth_router.LoginRequest(email="a@b.c", password="x"), _login_request(ip), _settings(), redis))
        codes.append(exc.value.status_code)
    return codes


def test_login_is_throttled_after_repeated_failures_for_one_account(monkeypatch):
    from api.services import login_throttle

    monkeypatch.setattr(auth_router, "create_client", _rejecting_client())
    # Five wrong passwords answer 401; the sixth is refused before Supabase is asked.
    assert _login_codes(_MemRedis(), login_throttle.MAX_FAILURES_PER_ACCOUNT + 1) == (
        [401] * login_throttle.MAX_FAILURES_PER_ACCOUNT + [429]
    )


def test_one_ip_failing_cannot_lock_the_account_for_everyone(monkeypatch):
    """The demo account's email ships in the public bundle: a per-email lock let anyone shut the
    one-click demo for every visitor with five wrong passwords."""
    from api.services import login_throttle

    monkeypatch.setattr(auth_router, "create_client", _rejecting_client())
    redis = _MemRedis()
    _login_codes(redis, login_throttle.MAX_FAILURES_PER_ACCOUNT + 1, ip="198.51.100.66")
    assert _login_codes(redis, 1, ip="203.0.113.9") == [401]  # asked Supabase, not refused


def test_an_upstream_failure_is_not_counted_as_a_wrong_password(monkeypatch):
    from api.services import login_throttle

    monkeypatch.setattr(auth_router, "create_client", _raising_client("connection reset by peer"))
    assert _login_codes(_MemRedis(), login_throttle.MAX_FAILURES_PER_ACCOUNT + 2) == (
        [503] * (login_throttle.MAX_FAILURES_PER_ACCOUNT + 2)
    )


def test_login_throttle_fails_open_when_redis_is_down():
    from api.services import login_throttle

    class _Down:
        async def incr(self, *_a):
            raise ConnectionError("redis down")

    assert asyncio.run(login_throttle.reserve(_Down(), "203.0.113.9", "a@b.c")) is False


def test_a_parallel_burst_cannot_pass_the_check_together():
    """The check used to read the counters before Supabase answered, so N concurrent attempts all
    saw zero failures. Reserving first means the sixth concurrent attempt is already over."""
    from api.services import login_throttle

    redis = _MemRedis()

    async def burst():
        return await asyncio.gather(*(login_throttle.reserve(redis, "203.0.113.9", "a@b.c") for _ in range(8)))

    over = asyncio.run(burst())
    assert over.count(False) == login_throttle.MAX_FAILURES_PER_ACCOUNT
    assert over.count(True) == 8 - login_throttle.MAX_FAILURES_PER_ACCOUNT


def test_a_lost_expiry_heals_on_the_next_attempt():
    """The expiry was set only on the first count, so a failed EXPIRE left a counter that never reset."""
    from api.services import login_throttle

    redis = _MemRedis()
    asyncio.run(login_throttle.reserve(redis, "203.0.113.9", "a@b.c"))
    redis.ttl.clear()  # the first EXPIRE was lost
    asyncio.run(login_throttle.reserve(redis, "203.0.113.9", "a@b.c"))
    assert set(redis.ttl) == set(redis.store)
    assert set(redis.ttl.values()) == {login_throttle.WINDOW_SECONDS}


def test_a_give_back_after_the_window_ended_never_goes_negative():
    """DECR on an expired counter recreated it at -1 with no expiry: an extra guess for good."""
    from api.services import login_throttle

    redis = _MemRedis()
    asyncio.run(login_throttle.reserve(redis, "203.0.113.9", "a@b.c"))
    redis.lapse()
    asyncio.run(login_throttle.release(redis, "203.0.113.9", "a@b.c"))
    asyncio.run(login_throttle.clear_account(redis, "203.0.113.9", "a@b.c"))
    assert all(v == 0 for v in redis.store.values())
    assert set(redis.ttl) == set(redis.store)


def test_refresh_does_not_echo_upstream_error(monkeypatch):
    monkeypatch.setattr(auth_router, "create_client", _raising_client("refresh_token_not_found"))
    with pytest.raises(HTTPException) as exc:
        asyncio.run(auth_router.refresh(auth_router.RefreshRequest(refresh_token="r"), _settings()))
    assert exc.value.status_code == 401
    assert exc.value.detail == "Invalid refresh token"


def test_supabase_fk_violation_does_not_echo_row_details():
    from postgrest.exceptions import APIError

    import api.main as main

    app = main.create_app()
    handler = app.exception_handlers[APIError]
    exc = APIError({"code": "23503", "details": 'Key (secret_col)=(secret) is not present in table "t"', "message": "m"})
    resp = asyncio.run(handler(SimpleNamespace(url="http://x/y"), exc))
    assert resp.status_code == 422
    assert b"secret" not in resp.body


# =============================================================================
# L1: POST /auth/logout revokes the session server-side, best effort
# =============================================================================


class _Sb:
    def __init__(self, fail=False):
        self.calls, self.fail = [], fail
        self.auth = SimpleNamespace(admin=SimpleNamespace(sign_out=self._sign_out))

    def _sign_out(self, token, scope):
        self.calls.append((token, scope))
        if self.fail:
            raise RuntimeError("session already gone")


def _creds(token="tok-1"):
    return HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)


def test_logout_revokes_session_and_drops_cache():
    sb = _Sb()
    deps._auth_cache_put("tok-1", {"user_id": "u"}, ttl=60)
    out = asyncio.run(auth_router.logout(sb, _creds()))
    assert out == {"status": "ok"}
    assert sb.calls == [("tok-1", "local")]
    assert deps._auth_cache_get("tok-1") is None


def test_logout_is_ok_even_when_revoke_fails():
    assert asyncio.run(auth_router.logout(_Sb(fail=True), _creds())) == {"status": "ok"}


def test_logout_requires_a_token():
    with pytest.raises(HTTPException) as exc:
        asyncio.run(auth_router.logout(_Sb(), None))
    assert exc.value.status_code == 401


# =============================================================================
# L7: /health/detailed needs a signed-in user; /health/ and the API docs stay public
# =============================================================================


def _health_client(debug_bypass: bool) -> TestClient:
    app = FastAPI()
    app.include_router(health_router.router, prefix="/health")
    for dep in (
        deps.get_neo4j_driver,
        deps.get_qdrant_client,
        deps.get_es_client,
        deps.get_redis,
        deps.get_temporal_client,
        deps.get_supabase,
    ):
        app.dependency_overrides[dep] = lambda: None  # checks then fail per-store, still a JSON body
    settings = _settings(APP_DEBUG=debug_bypass)
    app.dependency_overrides[get_settings] = lambda: settings
    return TestClient(app)


def test_health_detailed_rejects_anonymous_callers():
    assert _health_client(debug_bypass=False).get("/health/detailed").status_code == 401


def test_health_detailed_accepts_a_signed_in_caller():
    r = _health_client(debug_bypass=False).get(
        "/health/detailed", headers={"Authorization": "Bearer internal-test-key"}
    )
    assert r.status_code in (200, 503) and "checks" in r.json()


def test_health_liveness_stays_public():
    assert _health_client(debug_bypass=False).get("/health/").status_code == 200


def test_docs_and_openapi_stay_reachable_without_a_token():
    import api.main as main
    from api.middleware.opa import action_for

    app = main.create_app()
    assert (app.docs_url, app.openapi_url) == ("/docs", "/openapi.json")
    for path in ("/docs", "/openapi.json", "/redoc", "/auth/logout"):
        assert action_for("GET" if "logout" not in path else "POST", path) is None


# =============================================================================
# Seeded passwords live in the environment, not the codebase
# =============================================================================


def test_seed_refuses_to_run_without_passwords(monkeypatch):
    for u in seed_users.TEST_USERS:
        monkeypatch.delenv(u["password_env"], raising=False)
    monkeypatch.setattr(seed_users, "create_client", lambda *a, **k: pytest.fail("must refuse before connecting"))
    with pytest.raises(SystemExit, match="KAIROS_SEED_PASSWORD_ADMIN"):
        asyncio.run(seed_users.seed())


def test_seed_names_every_missing_variable(monkeypatch):
    for u in seed_users.TEST_USERS:
        monkeypatch.delenv(u["password_env"], raising=False)
    monkeypatch.setenv("KAIROS_SEED_PASSWORD_ADMIN", "x")
    with pytest.raises(SystemExit) as exc:
        asyncio.run(seed_users.seed())
    assert "KAIROS_SEED_PASSWORD_ADMIN" not in str(exc.value)
    assert "KAIROS_SEED_PASSWORD_COMPLIANCE" in str(exc.value)


def test_seed_creates_users_with_app_metadata_and_env_passwords(monkeypatch):
    created = []
    admin = SimpleNamespace(
        list_users=lambda: [],
        create_user=lambda payload: created.append(payload)
        or SimpleNamespace(user=SimpleNamespace(email=payload["email"], id="i")),
    )
    monkeypatch.setattr(seed_users, "create_client", lambda *a, **k: SimpleNamespace(auth=SimpleNamespace(admin=admin)))
    for u in seed_users.TEST_USERS:
        monkeypatch.setenv(u["password_env"], f"pw-for-{u['email']}")
    asyncio.run(seed_users.seed())
    assert len(created) == len(seed_users.TEST_USERS)
    for p in created:
        assert p["password"] == f"pw-for-{p['email']}"
        assert p["app_metadata"]["role"] == p["email"].split("@")[0]
        assert "role" not in p["user_metadata"] and "site_id" not in p["user_metadata"]


_OLD_PASSWORD = re.compile(r"Kairos(Admin|Engineer|Field|Reliability|Compliance)123")


def test_no_seeded_password_is_committed_in_owned_files():
    # Resolves from the repo root on the host and from /app in the container (where only
    # backend/ and tests/ are mounted); a file that is not mounted is simply not checked.
    here = Path(__file__).resolve()
    roots = {here.parent.parent, here.parent.parent.parent}
    names = [
        "backend/scripts/seed_users.py",
        "scripts/seed_users.py",
        "tests/conftest.py",
        "conftest.py",
        "README.md",
        "tools/e2e_flows.sh",
        "tools/capture_landing_shots.sh",
        "benchmark/verify_layers.py",
        "benchmark/run_benchmark.py",
    ]
    seen = 0
    for root in roots:
        for name in names:
            f = root / name
            if f.is_file():
                seen += 1
                assert not _OLD_PASSWORD.search(f.read_text()), f"seeded password found in {f}"
    assert seen >= 1


# =============================================================================
# Display names come from app_metadata, never the user-editable user_metadata
# =============================================================================


def _identity_supabase(user):
    admin = SimpleNamespace(get_user_by_id=lambda uid: SimpleNamespace(user=user))
    return SimpleNamespace(auth=SimpleNamespace(admin=admin))


def test_display_name_ignores_a_self_edited_user_metadata_name():
    from api.services.identity import display_name

    user = _user(app={"name": "Real Name"}, meta={"name": "Someone Else"})
    assert asyncio.run(display_name(_identity_supabase(user), "u-1")) == "Real Name"


def test_display_name_falls_back_to_the_email_local_part_not_user_metadata():
    from api.services.identity import display_name

    user = _user(app={}, meta={"name": "Someone Else"})
    assert asyncio.run(display_name(_identity_supabase(user), "u-1")) == "u"
