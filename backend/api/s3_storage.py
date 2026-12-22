"""
The vault's files on Amazon S3: `connect().vault` (api/cloud.py) is a `Bucket`. tools/vault_bucket.sh makes the bucket.
"""

import os
from functools import lru_cache

import botocore.session
from botocore.config import Config
from botocore.exceptions import ClientError

UPLOAD_LINK_S = 2 * 60 * 60  # services/uploads.py counts on it



class StorageApiError(Exception):
    """The two answers callers tell apart: no such file, and a file is already there."""


@lru_cache(maxsize=1)
def _client(region: str):
    """Signed in with this machine's AWS identity; no key is stored."""
    return botocore.session.get_session().create_client(
        "s3", region_name=region,
        # The bucket's own regional address: the global one answers a browser with a redirect, which CORS refuses.
        config=Config(
            signature_version="s3v4", s3={"addressing_style": "virtual", "us_east_1_regional_endpoint": "regional"},
            connect_timeout=5, read_timeout=30, retries={"mode": "standard", "total_max_attempts": 3},
        ),
    )


# A forked Celery child must not share its parent's sockets.
os.register_at_fork(after_in_child=_client.cache_clear)


class Bucket:
    def __init__(self, host: str) -> None:
        self._name, _, region = host.split(".")[:3]  # <bucket>.s3.<region>.amazonaws.com
        self._s3 = _client(region)

    def _call(self, operation: str, **params):
        try:
            return getattr(self._s3, operation)(Bucket=self._name, **params)
        except ClientError as exc:
            # Anything else is a fault and keeps its own error.
            status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            if status == 404:
                raise StorageApiError("Object not found") from exc
            if status == 412:
                raise StorageApiError("The resource already exists") from exc
            raise

    def upload(self, path: str, file: bytes, file_options: dict | None = None) -> None:
        content_type = (file_options or {}).get("content-type", "application/octet-stream")
        # `IfNoneMatch`: a vault file is written once and never replaced.
        self._call("put_object", Key=path, Body=file, ContentType=content_type, IfNoneMatch="*")

    def download(self, path: str) -> bytes:
        return self._call("get_object", Key=path)["Body"].read()

    def info(self, path: str) -> dict:
        return {"size": self._call("head_object", Key=path)["ContentLength"]}

    def list(self, path: str) -> list[dict]:
        found = self._call("list_objects_v2", Prefix=f"{path}/").get("Contents", [])
        return [{"name": f["Key"].rsplit("/", 1)[-1], "created_at": f["LastModified"].isoformat()} for f in found]

    def remove(self, paths: "list[str]") -> None:
        """The bucket keeps the old version, so a removed file can be brought back."""
        for path in paths:
            self._call("delete_object", Key=path)

    def create_signed_url(self, path: str, expires_in: int, options: dict | None = None) -> str:
        params = {"Bucket": self._name, "Key": path}
        if name := (options or {}).get("download"):
            params["ResponseContentDisposition"] = f'attachment; filename="{name}"'
        if shown_as := (options or {}).get("content_type"):
            params["ResponseContentType"] = shown_as
        return self._s3.generate_presigned_url("get_object", Params=params, ExpiresIn=expires_in)

    def create_signed_upload_url(self, path: str, size: int) -> dict:
        """A link for one file of exactly `size` bytes. S3 would otherwise take any size, again and again. The browser
        has to send `headers` as they are; it sends the length by itself."""
        params = {"Bucket": self._name, "Key": path, "ContentType": "application/octet-stream", "ContentLength": size, "IfNoneMatch": "*"}
        return {
            "signed_url": self._s3.generate_presigned_url("put_object", Params=params, ExpiresIn=UPLOAD_LINK_S),
            "headers": {"Content-Type": "application/octet-stream", "If-None-Match": "*"},
        }
