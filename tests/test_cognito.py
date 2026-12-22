"""Service-free: sign-in on Amazon Cognito.

botocore's Stubber checks each request and answers it, and the tokens are signed with a key made here, so nothing
leaves the test.
"""

import asyncio
import time
from types import SimpleNamespace

import jwt
import pytest
import redis.asyncio as aioredis
from botocore.stub import ANY, Stubber
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from api.cognito import AuthApiError, AuthInvalidJwtError

from api import cognito
from api import dependencies as deps
from api.config import Settings
from api.routers import auth as auth_router

POOL, CLIENT = "ap-south-1_Test", "client-1"
ISSUER = f"https://cognito-idp.ap-south-1.amazonaws.com/{POOL}"
SECRET = "s" * 24  # the shortest Cognito accepts
USER = "80491482-64b6-42fb-8875-4171425acf6d"
KEY, OTHER_KEY = (rsa.generate_private_key(public_exponent=65537, key_size=2048) for _ in range(2))
ATTRIBUTES = [
    {"Name": "email", "Value": "r@kairos.local"}, {"Name": "name", "Value": "R"},
    {"Name": "custom:role", "Value": "reliability"}, {"Name": "custom:site_id", "Value": "SITE_001"},
]


def _token(key=KEY, **over) -> str:
    now = int(time.time())
    claims = {"iss": ISSUER, "aud": CLIENT, "token_use": "id", "exp": now + 600, "iat": now, "cognito:username": USER,
              "origin_jti": "sign-in-1", "custom:role": "admin"} | over
    return jwt.encode(claims, key, algorithm="RS256")


def _settings(**over) -> Settings:
    return Settings(_env_file=None, AUTH_CACHE_TTL_SECONDS=0, **{"COGNITO_USER_POOL_ID": POOL, "COGNITO_CLIENT_ID": CLIENT} | over)


class _Redis:
    def __init__(self):
        self.kept = {}

    async def exists(self, key):
        return int(key in self.kept)

    async def set(self, key, value, ex=None):
        self.kept[key] = ex


@pytest.fixture
def pool(monkeypatch):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test")
    monkeypatch.setattr("api.cloud.get_settings", _settings)
    keys = SimpleNamespace(get_signing_key_from_jwt=lambda _t: KEY.public_key())
    monkeypatch.setattr(cognito, "_keys", lambda _issuer: keys)
    monkeypatch.setattr(cognito, "_secret", lambda *_: SECRET)
    redis = _Redis()

    async def get_redis(_settings):
        return redis

    monkeypatch.setattr(deps, "get_redis", get_redis)
    deps._rejected_tokens.clear()
    cognito._client.cache_clear()
    auth = cognito.CognitoAuth(POOL, CLIENT)
    with Stubber(auth._idp) as stub:
        yield SimpleNamespace(auth=auth, stub=stub, redis=redis)
        stub.assert_no_pending_responses()
    cognito._client.cache_clear()


def _found(stub, enabled=True):
    stub.add_response("admin_get_user", {"Username": USER, "UserAttributes": ATTRIBUTES, "Enabled": enabled},
                      {"UserPoolId": POOL, "Username": USER})


def test_sign_in_gives_the_website_the_id_token_and_keeps_the_access_token(pool):
    token = _token()
    pool.stub.add_response(
        "admin_initiate_auth",
        {"AuthenticationResult": {"IdToken": token, "AccessToken": "can-delete-the-account", "RefreshToken": "ref"}},
        {"UserPoolId": POOL, "ClientId": CLIENT, "AuthFlow": "ADMIN_USER_PASSWORD_AUTH",
         "AuthParameters": {"USERNAME": "r@kairos.local", "PASSWORD": "pw", "SECRET_HASH": ANY}},
    )
    found = pool.auth.sign_in_with_password({"email": "r@kairos.local", "password": "pw"})
    assert vars(found.session) == {"access_token": token, "refresh_token": "ref"}
    assert found.user.id == USER


def test_a_sign_in_that_needs_a_further_step_is_not_a_session(pool):
    pool.stub.add_response("admin_initiate_auth", {"ChallengeName": "NEW_PASSWORD_REQUIRED", "Session": "s" * 20})
    assert pool.auth.sign_in_with_password({"email": "e", "password": "p"}).session is None


@pytest.mark.parametrize(("code", "message", "status"), [
    ("NotAuthorizedException", "Incorrect username or password.", 401),
    ("UserNotFoundException", "User does not exist.", 401),
    ("NotAuthorizedException", "Password attempts exceeded", 429),
])
def test_a_refusal_is_told_from_a_lock(pool, code, message, status):
    pool.stub.add_client_error("admin_initiate_auth", code, message, 400)
    with pytest.raises(AuthApiError) as exc:
        pool.auth.sign_in_with_password({"email": "e", "password": "p"})
    assert exc.value.status == status
    assert auth_router._wrong_credentials(exc.value) is (status == 401)


def test_our_own_fault_is_not_a_wrong_password(pool):
    pool.stub.add_client_error("admin_initiate_auth", "AccessDeniedException", "no", 400)
    with pytest.raises(Exception) as exc:
        pool.auth.sign_in_with_password({"email": "e", "password": "p"})
    assert not auth_router._wrong_credentials(exc.value)


def test_role_and_site_come_from_the_pool_not_the_token(pool):
    _found(pool.stub)
    user = asyncio.run(deps.resolve_token(_token(), _settings()))
    assert user == {"user_id": USER, "sub": USER, "email": "r@kairos.local", "role": "reliability", "site_id": "SITE_001", "name": "R"}


@pytest.mark.parametrize("token", [
    pytest.param(lambda: _token(OTHER_KEY), id="signed by someone else"),
    pytest.param(lambda: _token(iss="https://cognito-idp.ap-south-1.amazonaws.com/ap-south-1_Evil"), id="another pool"),
    pytest.param(lambda: _token(aud="another-client"), id="another client"),
    pytest.param(lambda: _token(token_use="access"), id="access token"),
    pytest.param(lambda: _token(exp=int(time.time()) - 60), id="expired"),
    pytest.param(lambda: jwt.encode({"cognito:username": USER, "token_use": "id"}, "x" * 32, algorithm="HS256"), id="another algorithm"),
])
def test_a_token_that_is_not_ours_is_refused(pool, token):
    with pytest.raises(AuthInvalidJwtError):
        pool.auth.get_user(token())
    assert asyncio.run(deps.resolve_token(token(), _settings())) is None


def test_a_disabled_user_is_refused_at_once(pool):
    _found(pool.stub, enabled=False)
    assert asyncio.run(deps.resolve_token(_token(), _settings())) is None


def test_no_verdict_is_unavailable_not_signed_out(pool, monkeypatch):
    def unreachable(_token):
        raise jwt.PyJWKClientConnectionError("no network")

    pool.stub.add_client_error("admin_get_user", "InternalErrorException", "oops", 500)
    for _ in range(2):
        with pytest.raises(deps.AuthUnavailable):
            asyncio.run(deps.resolve_token(_token(), _settings()))
        monkeypatch.setattr(cognito, "_keys", lambda _i: SimpleNamespace(get_signing_key_from_jwt=unreachable))


def test_signing_out_ends_this_sign_in_and_no_other(pool):
    """A Cognito token stays good on paper for an hour, so the API has to remember that it was signed out."""
    pool.stub.add_response("revoke_token", {}, {"Token": "ref", "ClientId": CLIENT, "ClientSecret": SECRET})
    sb = SimpleNamespace(auth=pool.auth)
    creds = HTTPAuthorizationCredentials(scheme="Bearer", credentials=_token())
    body = auth_router.LogoutRequest(refresh_token="ref")
    assert asyncio.run(auth_router.logout(sb, _settings(), body, creds)) == {"status": "ok"}
    assert pool.redis.kept == {"kairos:signed_out:sign-in-1": cognito.TOKEN_S}

    refreshed, other = _token(jti="2"), _token(origin_jti="sign-in-2")
    _found(pool.stub)
    assert asyncio.run(deps.resolve_token(refreshed, _settings())) is None
    _found(pool.stub)
    assert asyncio.run(deps.resolve_token(other, _settings()))["user_id"] == USER


def test_signing_out_without_the_refresh_token_still_ends_an_expired_session(pool):
    creds = HTTPAuthorizationCredentials(scheme="Bearer", credentials=_token(exp=int(time.time()) - 60))
    asyncio.run(auth_router.logout(SimpleNamespace(auth=pool.auth), _settings(), None, creds))
    assert pool.redis.kept


@pytest.mark.parametrize(("failures", "saved"), [(2, True), (3, False)])
def test_a_sign_out_is_tried_again_and_never_reported_as_done_when_it_was_not_saved(pool, monkeypatch, failures, saved):
    """A lost marker leaves the token working for up to an hour, and the API used to answer `ok`."""
    answers = [aioredis.ConnectionError("down")] * failures
    keep = pool.redis.set

    async def flaky(*args, **kwargs):
        if answers:
            raise answers.pop()
        await keep(*args, **kwargs)

    async def no_wait(_seconds):
        pass

    monkeypatch.setattr(pool.redis, "set", flaky)
    monkeypatch.setattr(deps.asyncio, "sleep", no_wait)
    creds = HTTPAuthorizationCredentials(scheme="Bearer", credentials=_token())
    sign_out = auth_router.logout(SimpleNamespace(auth=pool.auth), _settings(), None, creds)
    if saved:
        assert asyncio.run(sign_out) == {"status": "ok"}
    else:
        with pytest.raises(HTTPException) as exc:
            asyncio.run(sign_out)
        assert exc.value.status_code == 503
    assert bool(pool.redis.kept) is saved


def test_a_spent_refresh_token_signs_out_and_a_fresh_one_replaces_it(pool):
    pool.stub.add_response("get_tokens_from_refresh_token", {"AuthenticationResult": {"IdToken": _token(), "RefreshToken": "new"}},
                           {"RefreshToken": "old", "ClientId": CLIENT, "ClientSecret": SECRET})
    pool.stub.add_client_error("get_tokens_from_refresh_token", "RefreshTokenReuseException", "Refresh token reuse detected", 400)
    ask = auth_router.RefreshRequest(refresh_token="old")
    got = asyncio.run(auth_router.refresh(ask, _settings()))
    assert (got.refresh_token, got.user_id) == ("new", USER)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(auth_router.refresh(ask, _settings()))
    assert exc.value.status_code == 401


def test_names_and_the_demo_list_read_the_pool(pool):
    _found(pool.stub)
    assert pool.auth.get_user_by_id(USER).user.app_metadata == {"role": "reliability", "site_id": "SITE_001", "name": "R"}
    pool.stub.add_response("list_users", {"Users": [{"Username": USER, "Attributes": ATTRIBUTES}]}, {"UserPoolId": POOL})
    assert [(u.id, u.email) for u in pool.auth.list_users()] == [(USER, "r@kairos.local")]


def test_a_new_person_gets_a_fixed_password_and_fields_only_an_administrator_writes(pool):
    def added(request):
        assert request["MessageAction"] == "SUPPRESS"  # no email goes out
        return {a["Name"]: a["Value"] for a in request["UserAttributes"]}

    seen = []
    pool.auth._idp.meta.events.register("provide-client-params.cognito-idp.AdminCreateUser", lambda params, **_: seen.append(params))
    pool.stub.add_response("admin_create_user", {"User": {}})
    pool.stub.add_response("admin_set_user_password", {}, {"UserPoolId": POOL, "Username": ANY, "Password": "pw-123456", "Permanent": True})
    user_id = pool.auth.create_user("a@kairos.local", "pw-123456", {"role": "admin", "site_id": "SITE_001", "name": "A"})
    assert seen[0]["Username"] == user_id == user_id.lower()
    assert added(seen[0]) == {"email": "a@kairos.local", "email_verified": "true", "custom:role": "admin", "custom:site_id": "SITE_001", "name": "A"}

    pool.stub.add_response("admin_update_user_attributes", {}, {
        "UserPoolId": POOL, "Username": USER, "UserAttributes": [{"Name": "custom:site_id", "Value": "SITE_DEMO"}]})
    pool.auth.update_user(USER, {"site_id": "SITE_DEMO"})
