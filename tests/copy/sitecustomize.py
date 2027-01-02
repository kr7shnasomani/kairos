"""Python loads this first in every process of the throwaway copy (tests/copy/compose.yml), never anywhere else.

It does two things. It refuses every internet address but the two free AI services, so the copy cannot reach a live
store even with a wrong setting. And it answers for the three AWS services the laptop does not have: Postgres for
Aurora DSQL, a folder for S3, and made-up people for Cognito. The product code runs unchanged up to the AWS client.
"""

import fcntl
import json
import os
import sys
import time
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime
from io import BytesIO
from ipaddress import ip_address
from pathlib import Path
from types import SimpleNamespace

ALLOWED = {"integrate.api.nvidia.com", "ai.api.nvidia.com", "api.jina.ai"}
SHARED = Path("/copy")  # a volume every container of the copy has
REGION, POOL, CLIENT, ISSUER = "copy", "copy_pool", "copy-client", "https://cognito-idp.copy.amazonaws.com/copy_pool"


def _guard(event, args):
    if event != "socket.getaddrinfo" or not args[0]:
        return
    host = args[0].decode() if isinstance(args[0], bytes) else str(args[0])
    try:
        inside = ip_address(host.split("%")[0]).is_private or host == "0.0.0.0"
    except ValueError:  # a name: another container of the copy, or one of the AI services
        inside = "." not in host or host in ALLOWED and not (SHARED / "ai-is-down").exists()  # a test makes that file
    if not inside:
        raise OSError(f"the throwaway copy may not reach {host}")


sys.addaudithook(_guard)


def _refuse(code, message, status=400):
    from botocore.exceptions import ClientError
    raise ClientError({"Error": {"Code": code, "Message": message}, "ResponseMetadata": {"HTTPStatusCode": status}}, "copy")


class Files:
    """The part of boto's S3 client that api/s3_storage.py uses, on a folder."""

    def _path(self, key):
        path = (SHARED / "files" / key).resolve()
        if not path.is_relative_to(SHARED / "files"):
            _refuse("InvalidKey", key)
        return path

    def put_object(self, *, Key, Body, **_):
        path = self._path(Key)
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with path.open("xb") as f:  # written once, like the vault
                f.write(Body)
        except FileExistsError:
            _refuse("PreconditionFailed", Key, 412)

    def _found(self, key):
        path = self._path(key)
        return path if path.is_file() else _refuse("NoSuchKey", key, 404)

    def get_object(self, *, Key, **_):
        return {"Body": BytesIO(self._found(Key).read_bytes())}

    def head_object(self, *, Key, **_):
        return {"ContentLength": self._found(Key).stat().st_size}

    def list_objects_v2(self, *, Prefix, **_):
        folder = self._path(Prefix)
        found = sorted(p for p in folder.rglob("*") if p.is_file()) if folder.is_dir() else []
        return {"Contents": [{"Key": str(p.relative_to(SHARED / "files")), "LastModified": datetime.fromtimestamp(p.stat().st_mtime, UTC)} for p in found]}

    def delete_object(self, *, Key, **_):
        self._path(Key).unlink(missing_ok=True)

    def generate_presigned_url(self, _operation, *, Params, **_):
        return f"http://localhost:3190/{Params['Key']}"


class People:
    """The part of boto's Cognito client that api/cognito.py uses. The people are in one file."""

    @contextmanager
    def _pool(self):
        with (SHARED / "people.json").open("a+") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            f.seek(0)
            pool = json.loads(f.read() or '{"users": {}, "refresh": {}}')
            yield pool
            f.seek(0)
            f.truncate()
            f.write(json.dumps(pool))

    def describe_user_pool_client(self, **_):
        return {"UserPoolClient": {"ClientSecret": "copy-secret"}}

    def admin_create_user(self, *, Username, UserAttributes, **_):
        with self._pool() as pool:
            pool["users"][Username] = {a["Name"]: a["Value"] for a in UserAttributes}

    def admin_set_user_password(self, *, Username, Password, **_):
        with self._pool() as pool:
            pool["users"][Username]["password"] = Password

    def admin_update_user_attributes(self, *, Username, UserAttributes, **_):
        with self._pool() as pool:
            pool["users"][Username] |= {a["Name"]: a["Value"] for a in UserAttributes}

    def _shown(self, name, user):
        return [{"Name": k, "Value": v} for k, v in user.items() if k != "password"]

    def admin_get_user(self, *, Username, **_):
        with self._pool() as pool:
            user = pool["users"].get(Username) or _refuse("UserNotFoundException", "User does not exist.")
        return {"Username": Username, "Enabled": True, "UserAttributes": self._shown(Username, user)}

    def get_paginator(self, _name):
        with self._pool() as pool:
            users = [{"Username": n, "Attributes": self._shown(n, u)} for n, u in pool["users"].items()]
        return SimpleNamespace(paginate=lambda **_: [{"Users": users}])

    def _tokens(self, name, session):
        import jwt
        now = int(time.time())
        claims = {"iss": ISSUER, "aud": CLIENT, "token_use": "id", "cognito:username": name, "origin_jti": session, "iat": now, "exp": now + 3600, "jti": str(uuid.uuid4())}
        return jwt.encode(claims, (SHARED / "key.pem").read_bytes(), algorithm="RS256", headers={"kid": "copy"})

    def admin_initiate_auth(self, *, AuthParameters, **_):
        with self._pool() as pool:
            name = next((n for n, u in pool["users"].items() if (u["email"], u.get("password")) == (AuthParameters["USERNAME"], AuthParameters["PASSWORD"])), None)
            if not name:
                _refuse("NotAuthorizedException", "Incorrect username or password.")
            refresh = str(uuid.uuid4())
            pool["refresh"][refresh] = [name, str(uuid.uuid4())]
            return {"AuthenticationResult": {"IdToken": self._tokens(*pool["refresh"][refresh]), "RefreshToken": refresh}}

    def get_tokens_from_refresh_token(self, *, RefreshToken, **_):
        with self._pool() as pool:
            kept = pool["refresh"].get(RefreshToken) or _refuse("NotAuthorizedException", "Refresh Token has been revoked")
        return {"AuthenticationResult": {"IdToken": self._tokens(*kept)}}

    def revoke_token(self, *, Token, **_):
        with self._pool() as pool:
            pool["refresh"].pop(Token, None)


def _signing_keys(_issuer):
    from cryptography.hazmat.primitives.serialization import load_pem_private_key
    public = load_pem_private_key((SHARED / "key.pem").read_bytes(), None).public_key()
    return SimpleNamespace(get_signing_key_from_jwt=lambda _token: public, get_jwk_set=lambda: None)


async def _connect(self):
    """The product's own connection, on Postgres. "Repeatable read" rolls back one of two people who write the same
    row at once (40001), as DSQL does."""
    import asyncpg
    import httpx
    user = self._user or "kairos"
    try:
        return await asyncpg.connect(
            host="tables", user="postgres" if user == "admin" else user, password="copy", database="postgres", timeout=10,
            server_settings={"application_name": "kairos", "default_transaction_isolation": "repeatable read"},
        )
    except (OSError, asyncpg.PostgresError, asyncpg.InterfaceError) as exc:
        raise httpx.ConnectError(f"Cannot connect to the tables: {exc}") from exc


if (SHARED / "is-the-copy").exists():
    from api import cognito, dsql, s3_storage

    dsql.Database._connect = _connect
    s3_storage._client = lambda _region: Files()
    cognito._client = lambda _region: People()
    cognito._keys = _signing_keys
