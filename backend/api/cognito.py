"""
Sign-in on Amazon Cognito: `connect().auth` (api/cloud.py) is a `CognitoAuth`.

A user's name in the pool is their Kairos id, the one briefs and the audit log store. tools/user_pool.sh makes
the pool.

The website gets Cognito's *ID* token, never its access token: with an access token a user can call Cognito
directly and change their own password or delete their own account, and the demo account is everybody's. The refresh
token is no use without the client secret, which only the API can read.
"""

import base64
import hashlib
import hmac
import os
import uuid
from functools import lru_cache
from types import SimpleNamespace

import botocore.session
import jwt
from botocore.config import Config
from botocore.exceptions import ClientError


class AuthApiError(Exception):
    """Cognito said no. `status` is the HTTP status that says why: 401 refused, 429 asked too often."""

    def __init__(self, message: str, status: int) -> None:
        super().__init__(message)
        self.status = status


class AuthInvalidJwtError(Exception):
    """The token is not one of ours, or has expired."""


TOKEN_S = 60 * 60  # how long a token lasts (tools/user_pool.sh), so how long a signed-out session is remembered

# Cognito's ways of saying no to the person. Anything else is a fault and keeps its own error, so it answers 503.
_REFUSED = {
    "NotAuthorizedException", "UserNotFoundException", "UserNotConfirmedException", "PasswordResetRequiredException",
    "RefreshTokenReuseException", "InvalidParameterException",
}


@lru_cache(maxsize=1)
def _client(region: str):
    """Signed in with this machine's AWS identity; no key is stored."""
    return botocore.session.get_session().create_client("cognito-idp", region_name=region, config=Config(
        connect_timeout=3, read_timeout=5, retries={"mode": "standard", "total_max_attempts": 2}))


# A forked Celery child must not share its parent's sockets.
os.register_at_fork(after_in_child=_client.cache_clear)


@lru_cache(maxsize=1)
def _keys(issuer: str) -> jwt.PyJWKClient:
    return jwt.PyJWKClient(f"{issuer}/.well-known/jwks.json", lifespan=24 * 60 * 60, timeout=5)


@lru_cache(maxsize=1)
def _secret(pool: str, client_id: str) -> str:
    found = _client(pool.split("_")[0]).describe_user_pool_client(UserPoolId=pool, ClientId=client_id)
    return found["UserPoolClient"]["ClientSecret"]


def _attributes(values: dict) -> list[dict]:
    return [{"Name": f"custom:{k}" if k in ("role", "site_id") else k, "Value": v} for k, v in values.items()]


def _user(name: str, attributes: list[dict]) -> SimpleNamespace:
    """A pool user. No user can change any of these fields."""
    found = {a["Name"]: a["Value"] for a in attributes}
    meta = {"role": found.get("custom:role"), "site_id": found.get("custom:site_id", ""), "name": found.get("name")}
    return SimpleNamespace(id=name, email=found.get("email"), app_metadata=meta)


class CognitoAuth:
    def __init__(self, pool: str, client_id: str) -> None:
        self._pool, self._client_id = pool, client_id
        region = pool.split("_")[0]
        self._idp = _client(region)
        self._issuer = f"https://cognito-idp.{region}.amazonaws.com/{pool}"

    def _call(self, operation: str, **params) -> dict:
        try:
            return getattr(self._idp, operation)(**params)
        except ClientError as exc:
            error = exc.response["Error"]
            # Cognito's own lock after repeated wrong passwords: try later, not "wrong password".
            if error["Message"].startswith("Password attempts exceeded"):
                raise AuthApiError(error["Message"], 429) from exc
            if error["Code"] in _REFUSED:
                raise AuthApiError(error["Message"], 401) from exc
            raise

    def _claims(self, token: str, *, expired_ok: bool = False) -> dict:
        try:
            claims = jwt.decode(
                token, _keys(self._issuer).get_signing_key_from_jwt(token), algorithms=["RS256"],
                audience=self._client_id, issuer=self._issuer, leeway=10,
                options={"require": ["exp", "aud", "iss"], "verify_exp": not expired_ok},
            )
        except jwt.PyJWKClientConnectionError:
            raise  # the keys could not be read: no verdict on the token
        except jwt.PyJWTError as exc:
            raise AuthInvalidJwtError(str(exc)) from exc
        if claims.get("token_use") != "id":
            raise AuthInvalidJwtError("not an ID token")
        return claims

    def _session(self, answer: dict, refresh_token: str | None = None) -> SimpleNamespace:
        tokens = answer.get("AuthenticationResult")
        if not tokens:  # a further step is asked for, such as a new password: not signed in
            return SimpleNamespace(session=None, user=None)
        session = SimpleNamespace(access_token=tokens["IdToken"], refresh_token=tokens.get("RefreshToken") or refresh_token)
        return SimpleNamespace(session=session, user=SimpleNamespace(id=self._claims(tokens["IdToken"])["cognito:username"]))

    def sign_in_with_password(self, credentials: dict) -> SimpleNamespace:
        email = credentials["email"]
        key = _secret(self._pool, self._client_id).encode()
        proof = base64.b64encode(hmac.digest(key, (email + self._client_id).encode(), hashlib.sha256)).decode()
        return self._session(self._call(
            "admin_initiate_auth", UserPoolId=self._pool, ClientId=self._client_id, AuthFlow="ADMIN_USER_PASSWORD_AUTH",
            AuthParameters={"USERNAME": email, "PASSWORD": credentials["password"], "SECRET_HASH": proof},
        ))

    def refresh_session(self, refresh_token: str) -> SimpleNamespace:
        return self._session(self._call(
            "get_tokens_from_refresh_token", RefreshToken=refresh_token, ClientId=self._client_id,
            ClientSecret=_secret(self._pool, self._client_id),
        ), refresh_token)

    def revoke(self, refresh_token: str) -> None:
        self._call("revoke_token", Token=refresh_token, ClientId=self._client_id,
                   ClientSecret=_secret(self._pool, self._client_id))

    def session_id(self, token: str) -> str | None:
        """The sign-in this token came from; a refreshed token keeps it."""
        return self._claims(token, expired_ok=True).get("origin_jti")

    def get_user(self, token: str) -> SimpleNamespace:
        """Who a token belongs to, with the role and site the pool holds now, not the ones at sign-in."""
        return self.get_user_by_id(self._claims(token)["cognito:username"])

    def get_user_by_id(self, user_id: str) -> SimpleNamespace:
        found = self._call("admin_get_user", UserPoolId=self._pool, Username=user_id)
        if not found["Enabled"]:
            raise AuthApiError("User is disabled", 401)
        return SimpleNamespace(user=_user(found["Username"], found["UserAttributes"]))

    def create_user(self, email: str, password: str, metadata: dict) -> str:
        """Adds a person who can sign in straight away, and returns their new id."""
        user_id = str(uuid.uuid4())
        self._call("admin_create_user", UserPoolId=self._pool, Username=user_id, MessageAction="SUPPRESS",
                   UserAttributes=_attributes({"email": email, "email_verified": "true"} | metadata))
        self._call("admin_set_user_password", UserPoolId=self._pool, Username=user_id, Password=password, Permanent=True)
        return user_id

    def update_user(self, user_id: str, metadata: dict) -> None:
        self._call("admin_update_user_attributes", UserPoolId=self._pool, Username=user_id, UserAttributes=_attributes(metadata))

    def list_users(self) -> list[SimpleNamespace]:
        pages = self._idp.get_paginator("list_users").paginate(UserPoolId=self._pool)
        return [_user(u["Username"], u["Attributes"]) for page in pages for u in page["Users"]]


def warm(pool: str) -> None:
    """Build the client and fetch the pool's keys, so a page load does not wait for either."""
    region = pool.split("_")[0]
    _client(region)
    _keys(f"https://cognito-idp.{region}.amazonaws.com/{pool}").get_jwk_set()
