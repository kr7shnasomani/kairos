"""Service-free: the vault's files on Amazon S3.

botocore's Stubber checks each request and answers it, and link signing needs no network, so nothing leaves
the test.
"""

import io
from datetime import UTC, datetime
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
from botocore.response import StreamingBody
from botocore.stub import Stubber
from api.s3_storage import StorageApiError

from api import s3_storage
from api.routers.documents import vault_storage_path

NAME = "kairos-vault-test"
HOST = f"{NAME}.s3.ap-south-1.amazonaws.com"


@pytest.fixture
def s3(monkeypatch):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test")
    s3_storage._client.cache_clear()
    bucket = s3_storage.Bucket(HOST)
    with Stubber(bucket._s3) as stub:
        yield bucket, stub
        stub.assert_no_pending_responses()
    s3_storage._client.cache_clear()


def test_a_vault_file_is_written_once_and_never_replaced(s3):
    bucket, stub = s3
    sent = {"Bucket": NAME, "Key": "procedure/DOC-1/a.pdf", "Body": b"x", "ContentType": "application/pdf", "IfNoneMatch": "*"}
    stub.add_response("put_object", {}, sent)
    bucket.upload("procedure/DOC-1/a.pdf", b"x", {"content-type": "application/pdf"})
    stub.add_client_error("put_object", "PreconditionFailed", http_status_code=412)
    with pytest.raises(StorageApiError, match="already exists"):  # what the voice-note route looks for
        bucket.upload("procedure/DOC-1/a.pdf", b"y", {"content-type": "application/pdf"})


def test_reading_listing_and_removing(s3):
    bucket, stub = s3
    stub.add_response("get_object", {"Body": StreamingBody(io.BytesIO(b"abc"), 3)}, {"Bucket": NAME, "Key": "a"})
    assert bucket.download("a") == b"abc"
    stub.add_response("head_object", {"ContentLength": 3}, {"Bucket": NAME, "Key": "a"})
    assert bucket.info("a") == {"size": 3}
    when = datetime(2026, 12, 13, tzinfo=UTC)
    stub.add_response("list_objects_v2", {"Contents": [{"Key": "uploads/u-1/F", "LastModified": when}]}, {"Bucket": NAME, "Prefix": "uploads/u-1/"})
    assert bucket.list("uploads/u-1") == [{"name": "F", "created_at": when.isoformat()}]
    stub.add_response("list_objects_v2", {}, {"Bucket": NAME, "Prefix": "uploads/u-2/"})
    assert bucket.list("uploads/u-2") == []
    for path in ("a", "b"):
        stub.add_response("delete_object", {}, {"Bucket": NAME, "Key": path})
    bucket.remove(["a", "b"])


def test_only_a_missing_file_reads_as_missing(s3):
    bucket, stub = s3
    stub.add_client_error("head_object", "404", http_status_code=404)
    with pytest.raises(StorageApiError):
        bucket.info("gone")
    stub.add_client_error("get_object", "AccessDenied", http_status_code=403)
    with pytest.raises(Exception, match="AccessDenied") as exc:
        bucket.download("a")
    assert not isinstance(exc.value, StorageApiError)


def test_links_go_to_the_buckets_own_regional_address_and_carry_the_download_name(s3):
    bucket, _ = s3
    opened = urlsplit(bucket.create_signed_url("a.pdf", 3600, {}))
    saved = parse_qs(urlsplit(bucket.create_signed_url("a.pdf", 3600, {"download": "a_b.pdf"})).query)
    link = bucket.create_signed_upload_url("uploads/u-1/F", 5)
    put = urlsplit(link["signed_url"])
    assert opened.hostname == put.hostname == HOST
    assert "response-content-disposition" not in parse_qs(opened.query)
    assert saved["response-content-disposition"] == ['attachment; filename="a_b.pdf"']
    # One file of the size it was asked for: without these two a link took anything, as often as you liked.
    assert parse_qs(put.query)["X-Amz-SignedHeaders"] == ["content-length;content-type;host;if-none-match"]
    assert link["headers"] == {"Content-Type": "application/octet-stream", "If-None-Match": "*"}
    assert parse_qs(put.query)["X-Amz-Expires"] == ["7200"]


def test_the_path_is_read_from_either_form_of_address():
    path = "procedure/DOC-1/a.pdf"
    assert vault_storage_path(f"s3://{NAME}/{path}") == path
    assert vault_storage_path(f"https://files.example/object/authenticated/kairos-vault/{path}") == path
    assert vault_storage_path(f"s3://{NAME}") is None and vault_storage_path(None) is None
