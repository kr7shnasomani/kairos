"""
Voice transcription worker — Layer 3 / Layer 6.
Celery task: download audio from vault, transcribe via Groq Whisper API,
run NER on transcript, route result to quarantine_items.
"""

import hashlib
import os
import sys
import uuid
from datetime import UTC, datetime
from typing import Any

import structlog
from supabase import create_client

from workers.celery_app import celery_app

# Workers run outside the FastAPI process — add /app to path for service imports
sys.path.insert(0, "/app")

log = structlog.get_logger(__name__)


def _supabase():
    return create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_ROLE_KEY"])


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


class _NotTranscribed(Exception):
    """The recording could not be turned into text. Retried, then filed for a person to listen to."""


@celery_app.task(bind=True, queue="transcription", name="workers.voice_transcription.transcribe_voice_note",
                 max_retries=len(_RETRY_WAITS_S))
def transcribe_voice_note(
    self,
    work_order_id: str,
    storage_path: str,
    sha256: str,
    submitted_by: str,
    filename: str,
    # What the API resolved and checked. Looking it up again here could pick another asset.
    asset_id: str | None = None,
) -> dict[str, Any]:
    log.info("voice_transcription.started",
             work_order_id=work_order_id, storage_path=storage_path)

    sb = _supabase()
    bucket = os.environ.get("SUPABASE_STORAGE_BUCKET", "kairos-vault")

    # Download audio bytes from immutable vault
    try:
        audio_bytes = sb.storage.from_(bucket).download(storage_path)
    except Exception as exc:
        log.error("voice_transcription.download_failed", error=str(exc))
        if self.request.retries < self.max_retries:
            raise self.retry(exc=exc, countdown=_RETRY_WAITS_S[self.request.retries]) from exc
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
        transcript = WhisperService().transcribe(audio_bytes, filename)
        if not transcript.get("text"):
            reason = transcript.get("error")
            log.warning("voice_transcription.empty_transcript", work_order_id=work_order_id, error=reason)
            if reason and self.request.retries < self.max_retries:
                raise self.retry(exc=_NotTranscribed(reason), countdown=_RETRY_WAITS_S[self.request.retries])
            failure = "the transcription service failed" if reason else "no speech was recognised"

    # A note that cannot be transcribed still reaches the review queue: the technician was told it was
    # accepted, and a task that just ended here lost it.
    content = transcript["text"] or (
        f"Voice note not transcribed, {failure}. The recording is kept: listen to it and write down what was said."
    )
    entities = _run_ner(transcript["text"]) if transcript["text"] else []

    # Sent again while this task was waiting to retry: one recording is one review item.
    filed = sb.table("quarantine_items").select("item_id").eq("input_type", "voice_note") \
        .eq("session_context->>sha256", sha256).limit(1).execute()
    if filed.data:
        return {"status": "duplicate", "item_id": filed.data[0]["item_id"], "work_order_id": work_order_id}

    # Insert into quarantine_items
    item_id = str(uuid.uuid4())
    now = datetime.now(UTC).isoformat()
    sb.table("quarantine_items").insert({
        "item_id": item_id,
        "asset_id": asset_id,
        "work_order_id": work_order_id,
        "input_type": "voice_note",
        "content": content,
        "submitted_by": submitted_by,
        "submitted_at": now,
        "review_status": "pending",
        "session_context": {
            "language": transcript["language"],
            "confidence": transcript["confidence"],
            "storage_path": storage_path,
            "sha256": sha256,
            "filename": filename,
            "entities": entities,
            "segments": transcript.get("segments", []),
        },
    }).execute()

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
