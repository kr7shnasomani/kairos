"""
Direct uploads: the browser sends a big file straight to Amazon S3, then names it to the API.

An AWS Lambda request stops at 6 MB (about 4.5 MB of file), so a 25 MB document cannot pass through
the API there. The browser asks for a one-time signed link, puts the bytes in a holding folder, and
calls the normal upload route with `upload_id` in place of the file. `received_file` turns either form
into the same `UploadFile`, so every check, the fingerprint and the final write stay in one place.

Nothing in the holding folder is a vault record: the vault file is written by the API from the bytes it
read, with the content type it vetted.
"""

import asyncio
import io
from datetime import UTC, datetime, timedelta
from typing import Annotated

import shortuuid
import structlog
from fastapi import Depends, File, Form, HTTPException, UploadFile, status
from pydantic import BaseModel, Field
from starlette.datastructures import Headers

from api.dependencies import CurrentUserDep, DbDep, SettingsDep
from api.s3_storage import StorageApiError

log = structlog.get_logger(__name__)

# A signed link lasts two hours, so nothing older can still be waiting for its upload call.
_ABANDONED_AFTER = timedelta(hours=3)


class UploadLinkRequest(BaseModel):
    size: int = Field(gt=0, description="The file's size in bytes. The link takes a file of this size and no other")


def _too_big(settings) -> HTTPException:
    return HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail=f"File exceeds the {settings.MAX_UPLOAD_MB} MB limit.")


def _folder(user: dict) -> str:
    """The caller's own holding folder. The id in it comes from the token, never from the request, so
    a caller can name neither another user's file nor one already in the vault."""
    return f"uploads/{user['user_id']}"


async def upload_link(user: dict, db, settings, size: int) -> dict:
    """A one-time link the browser can PUT one file of `size` bytes to, with the headers to send."""
    if size > settings.MAX_UPLOAD_MB * 1024 * 1024:
        raise _too_big(settings)
    bucket = db.vault
    folder, upload_id = _folder(user), shortuuid.uuid()
    await _drop_abandoned(bucket, folder)
    try:
        link = await asyncio.to_thread(bucket.create_signed_upload_url, f"{folder}/{upload_id}", size)
    except Exception as exc:
        log.error("upload.link_failed", error=str(exc))
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail="File storage did not answer. Try again.") from exc
    return {"upload_id": upload_id, "url": link["signed_url"], "headers": link["headers"]}


async def _drop_abandoned(bucket, folder: str) -> None:
    """Remove this caller's files whose upload call never came (a closed tab). Best effort."""
    cutoff = datetime.now(UTC) - _ABANDONED_AFTER
    try:
        files = await asyncio.to_thread(bucket.list, folder)
        old = [f"{folder}/{f['name']}" for f in files
               if f.get("created_at") and datetime.fromisoformat(f["created_at"].replace("Z", "+00:00")) < cutoff]
        if old:
            await asyncio.to_thread(bucket.remove, old)
            log.info("upload.abandoned_removed", count=len(old))
    except Exception as exc:  # noqa: BLE001 - housekeeping must not block an upload
        log.warning("upload.cleanup_failed", error=str(exc))


async def received_file(
    current_user: CurrentUserDep,
    db: DbDep,
    settings: SettingsDep,
    file: Annotated[UploadFile | None, File()] = None,
    upload_id: Annotated[str | None, Form(pattern=r"^[A-Za-z0-9]{22}$", description="From the upload-link route, in place of `file`")] = None,
    file_name: Annotated[str | None, Form(max_length=255, description="With `upload_id`: the file's name")] = None,
    content_type: Annotated[str | None, Form(max_length=255, description="With `upload_id`: the file's type")] = None,
) -> UploadFile:
    """The uploaded file, sent in this request or put in the holding folder first."""
    if file is not None:
        return file
    if upload_id is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Choose a file to upload.")

    bucket = db.vault
    path = f"{_folder(current_user)}/{upload_id}"
    try:
        size = (await asyncio.to_thread(bucket.info, path)).get("size") or 0
        too_big = size > settings.MAX_UPLOAD_MB * 1024 * 1024
        data = b"" if too_big else await asyncio.to_thread(bucket.download, path)
    except StorageApiError as exc:
        log.warning("upload.held_file_unreadable", error=str(exc))
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, detail="The uploaded file was not found. Upload it again."
        ) from exc
    except Exception as exc:
        log.error("upload.held_file_failed", error=str(exc))
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail="File storage did not answer. Try again.") from exc
    # Before the handler runs: work after the reply is lost on a host that freezes between requests.
    try:
        await asyncio.to_thread(bucket.remove, [path])
    except Exception as exc:  # noqa: BLE001 - left behind, it goes with the next abandoned sweep
        log.warning("upload.held_file_not_removed", error=str(exc))
    if too_big:
        raise _too_big(settings)
    return UploadFile(
        io.BytesIO(data), size=len(data), filename=file_name, headers=Headers({"content-type": content_type or ""})
    )


ReceivedFileDep = Annotated[UploadFile, Depends(received_file)]
