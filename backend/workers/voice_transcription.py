"""
Voice transcription worker — Layer 3 / Layer 6.
Celery task: download audio from vault, transcribe via Groq Whisper API,
run NER on transcript, route result to quarantine_items.
"""

import hashlib
import sys
import time
import uuid
from datetime import UTC, datetime
from typing import Any

import structlog
from celery.exceptions import Reject

from api.cloud import connect
from workers.celery_app import celery_app

# Workers run outside the FastAPI process — add /app to path for service imports
sys.path.insert(0, "/app")

log = structlog.get_logger(__name__)


def _db():
    return connect()


def _run_ner(text: str) -> list:
    try:
        from api.services.http import run_with_client
        from api.services.ner import NERService
        return run_with_client(NERService().extract_entities(text)).get("entities", [])
    except Exception as exc:
        log.warning("voice_transcription.ner_failed", error=str(exc))
        return []


# Waits between attempts: about an hour in all, so a provider outage does not cost the recording.
_RETRY_WAITS_S = (30, 120, 600, 2700)
# Filing alone goes on for three more days, 96 tries at the longest wait, so a row that can never go in still ends.
_FILING_MAX_RETRIES = len(_RETRY_WAITS_S) + 96
_REFUSED_WAIT_S = 60


class _NotTranscribed(Exception):
    """The recording could not be turned into text. Retried, then filed for a person to listen to."""


def _retry(task, exc: Exception, **options) -> None:
    """`task.retry`, which drops the note when the queue refuses the new message. This keeps the one it has."""
    try:
        raise task.retry(exc=exc, **options)
    except Reject as refused:
        log.error("voice_transcription.retry_refused", error=str(refused.reason))
        time.sleep(_REFUSED_WAIT_S)  # it goes to the front of the queue, so this is the only wait before it runs again
        raise Reject(str(refused.reason), requeue=True) from exc


@celery_app.task(bind=True, queue="transcription", name="workers.voice_transcription.transcribe_voice_note",
                 max_retries=len(_RETRY_WAITS_S), reject_on_worker_lost=True)
def transcribe_voice_note(
    self,
    work_order_id: str,
    storage_path: str,
    sha256: str,
    submitted_by: str,
    filename: str,
    # What the API resolved and checked. Looking it up again here could pick another asset.
    asset_id: str | None = None,
    # When the phone recorded it, which can be hours before it was sent.
    recorded_at: str | None = None,
    # What the phone's own speech recognition made of it: a draft nobody checked.
    device_transcript: str | None = None,
) -> dict[str, Any]:
    log.info("voice_transcription.started",
             work_order_id=work_order_id, storage_path=storage_path)

    sb = _db()

    # Download audio bytes from immutable vault
    try:
        audio_bytes = sb.vault.download(storage_path)
    except Exception as exc:
        log.error("voice_transcription.download_failed", error=str(exc))
        if self.request.retries < self.max_retries:
            _retry(self, exc, countdown=_RETRY_WAITS_S[self.request.retries])
        audio_bytes = None

    # Integrity check
    failure = "the stored recording could not be read" if audio_bytes is None else None
    if audio_bytes is not None and (actual_hash := hashlib.sha256(audio_bytes).hexdigest()) != sha256:
        log.error("voice_transcription.hash_mismatch", expected=sha256, actual=actual_hash)
        failure = "the stored recording does not match its recorded fingerprint"

    # Transcribe via Groq Whisper API
    transcript: dict[str, Any] = {"text": "", "language": "unknown", "confidence": 0.0}
    if failure is None:
        from api.services.whisper import WhisperService
        try:
            transcript = WhisperService().transcribe(audio_bytes, filename)
        except Exception as exc:  # a reply it cannot parse raises, and would end the task with nothing filed
            transcript["error"] = repr(exc)
        if not transcript.get("text"):
            reason = transcript.get("error")
            log.warning("voice_transcription.empty_transcript", work_order_id=work_order_id, error=reason)
            if reason and self.request.retries < self.max_retries:
                _retry(self, _NotTranscribed(reason), countdown=_RETRY_WAITS_S[self.request.retries])
            failure = "the transcription service failed" if reason else "no speech was recognised"

    # A note that cannot be transcribed still reaches the review queue: the technician was told it was
    # accepted, and a task that just ended here lost it.
    content = transcript["text"] or (
        f"Voice note not transcribed, {failure}. The recording is kept: listen to it and write down what was said."
    ) + (f"\n\nDraft written on the device, not checked:\n{device_transcript}" if device_transcript else "")
    entities = _run_ner(transcript["text"]) if transcript["text"] else []

    # The same id for the same recording: two sends running at once cannot both be stored.
    item_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"voice_note:{work_order_id}:{asset_id}:{sha256}"))
    try:
        # Sent again while this task was waiting to retry: one recording is one review item.
        filed = sb.table("quarantine_items").select("item_id").eq("input_type", "voice_note") \
            .eq("session_context->>sha256", sha256).eq("work_order_id", work_order_id)
        filed = (filed.eq("asset_id", asset_id) if asset_id else filed).limit(1).execute()
        if filed.data:
            return {"status": "duplicate", "item_id": filed.data[0]["item_id"], "work_order_id": work_order_id}

        sb.table("quarantine_items").insert({
            "item_id": item_id,
            "asset_id": asset_id,
            "work_order_id": work_order_id,
            "input_type": "voice_note",
            "content": content,
            "submitted_by": submitted_by,
            "submitted_at": datetime.now(UTC).isoformat(),
            "review_status": "pending",
            "session_context": {
                "language": transcript["language"],
                "confidence": transcript["confidence"],
                "storage_path": storage_path,
                "sha256": sha256,
                "filename": filename,
                "recorded_at": recorded_at,
                "device_transcript": device_transcript,
                "transcribed": bool(transcript["text"]),  # a flag: the words themselves are the sender's to choose
                "entities": entities,
                "segments": transcript.get("segments", []),
            },
        }).execute()
    except Exception as exc:
        # The phone deleted its copy when the API said "accepted", so a database that was away for a moment must
        # not cost the note. Safe to repeat: the check above finds a row that did go in.
        log.error("voice_transcription.filing_failed", work_order_id=work_order_id, error=str(exc))
        if self.request.retries < _FILING_MAX_RETRIES:
            wait = _RETRY_WAITS_S[min(self.request.retries, len(_RETRY_WAITS_S) - 1)]
            _retry(self, exc, countdown=wait, max_retries=_FILING_MAX_RETRIES)
        log.error("voice_transcription.filing_gave_up", work_order_id=work_order_id, storage_path=storage_path,
                  error=str(exc))
        raise

    log.info("voice_transcription.complete",
             work_order_id=work_order_id,
             item_id=item_id,
             text_length=len(transcript["text"]),
             failure=failure,
             confidence=transcript["confidence"],
             language=transcript["language"],
             entity_count=len(entities))

    return {
        "status": "failed" if failure else "complete",
        "item_id": item_id,
        "work_order_id": work_order_id,
        "transcript_length": len(transcript["text"]),
        "confidence": transcript["confidence"],
        "language": transcript["language"],
        "entity_count": len(entities),
    }
