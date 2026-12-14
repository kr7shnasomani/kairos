"""
One client for the three AWS stores: tables on Aurora DSQL (api/dsql.py), the vault's files on Amazon S3
(api/s3_storage.py) and sign-in on Amazon Cognito (api/cognito.py). Every one is reached with this machine's AWS
identity; no key is stored.

`connect()` opens nothing by itself, so it is cheap to call and safe to share between threads.

Tables are asked for with postgrest-py's query builder (`db.table("briefs").select("*").eq(...)`). DsqlTransport
answers each request inside this process. The builder repeats a read that failed on a dropped connection, up to
three times, and never a write, which may already have been saved. tests/test_cloud.py pins that.
"""

from functools import cached_property

import httpx
from postgrest import SyncPostgrestClient

from api.cognito import CognitoAuth
from api.config import get_settings
from api.dsql import DsqlTransport
from api.s3_storage import Bucket

_BASE = "http://dsql"  # never looked up: DsqlTransport reads only the table's name and the query


class Cloud:
    @cached_property
    def _tables(self) -> SyncPostgrestClient:
        return SyncPostgrestClient(_BASE, http_client=httpx.Client(base_url=_BASE, transport=DsqlTransport()))

    def table(self, name: str):
        return self._tables.from_(name)

    @property
    def vault(self) -> Bucket:
        return Bucket(get_settings().S3_VAULT_HOST)

    @cached_property
    def auth(self) -> CognitoAuth:
        settings = get_settings()
        return CognitoAuth(settings.COGNITO_USER_POOL_ID, settings.COGNITO_CLIENT_ID)


def connect() -> Cloud:
    return Cloud()


def is_range_past_end(exc: Exception) -> bool:
    """PGRST103 (HTTP 416): a page range past the last row. Paged lists answer it with an empty page and the real
    total; every other error must still raise (a broken read once showed as an empty page with a total, and
    nothing was logged)."""
    return getattr(exc, "code", None) == "PGRST103" or "PGRST103" in str(exc)
