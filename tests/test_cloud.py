"""Service-free: the one client for the tables, the files and sign-in. A read survives a dropped connection and a
write is never replayed.

The query builder repeats such a read itself; these tests pin that, so an upgrade that drops it fails here.
"""

from types import SimpleNamespace

import httpx
import pytest
from postgrest._sync import request_builder

from api import cloud, cognito, dsql, s3_storage


class _Flaky(httpx.BaseTransport):
    """Fails the first `failures` requests the way a dead connection does, then succeeds."""

    def __init__(self, failures: int) -> None:
        self.failures, self.calls = failures, 0

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        self.calls += 1
        if self.calls <= self.failures:
            raise httpx.RemoteProtocolError("connection lost", request=request)
        return httpx.Response(200, json=[{"ok": True}], request=request)


@pytest.fixture
def flaky(monkeypatch):
    monkeypatch.setattr(request_builder.time, "sleep", lambda _s: None)  # no back-off in tests
    line = _Flaky(1)
    monkeypatch.setattr(cloud, "DsqlTransport", lambda: line)
    return line


def test_a_read_on_a_dead_connection_is_retried(flaky):
    assert cloud.connect().table("briefs").select("*").execute().data == [{"ok": True}]
    assert flaky.calls == 2


def test_a_write_is_never_replayed(flaky):
    with pytest.raises(httpx.RemoteProtocolError):
        cloud.connect().table("audit_log").insert({"action": "x"}).execute()
    assert flaky.calls == 1


def test_each_store_is_the_one_on_aws(monkeypatch):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test")  # else botocore asks the machine for its AWS role
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test")
    monkeypatch.setattr(cloud, "get_settings", lambda: SimpleNamespace(
        S3_VAULT_HOST="b.s3.ap-south-1.amazonaws.com", COGNITO_USER_POOL_ID="ap-south-1_Test", COGNITO_CLIENT_ID="c"))
    db = cloud.connect()
    assert isinstance(db._tables.session._transport, dsql.DsqlTransport)
    assert isinstance(db.vault, s3_storage.Bucket) and isinstance(db.auth, cognito.CognitoAuth)
