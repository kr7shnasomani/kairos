"""A voice note the API accepted reaches the review queue, whatever fails on the way.

Service-free: fakes only. No stack, no secrets, no network.
"""

import hashlib
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from celery.exceptions import Reject, Retry
from structlog.testing import capture_logs

from tests.fakes import Scripted


def _transcribe(monkeypatch, transcript, retries, **sent):
    from api.services import whisper
    from workers import voice_transcription as voice

    sb = Scripted({})
    sb.filter = lambda *_a: sb
    sb.vault = SimpleNamespace(download=lambda _p: b"audio")
    monkeypatch.setattr(voice, "_db", lambda: sb)
    monkeypatch.setattr(voice, "_run_ner", lambda _t: [])
    monkeypatch.setattr(whisper.WhisperService, "__init__", lambda self: None)
    monkeypatch.setattr(whisper.WhisperService, "transcribe", lambda self, *_a: transcript)
    task = voice.transcribe_voice_note
    task.push_request(retries=retries, called_directly=False, is_eager=True)
    try:
        sha = hashlib.sha256(b"audio").hexdigest()
        return task.run("WO-1", "p", sha, "u", "a.webm", recorded_at="2026-01-02T03:30:00+00:00", **sent), [p for t, op, p in sb.writes if t == "quarantine_items"]
    finally:
        task.pop_request()


_OUTAGE = {"text": "", "error": "503", "language": "unknown", "confidence": 0.0}


def test_a_voice_note_survives_a_transcription_outage(monkeypatch):
    """The technician was told "accepted"; one failed call to the provider then dropped the note."""
    from workers import voice_transcription as voice

    monkeypatch.setattr(voice.transcribe_voice_note, "retry", lambda **_k: Retry("later"))
    with pytest.raises(Retry):
        _transcribe(monkeypatch, _OUTAGE, retries=0)
    out, filed = _transcribe(monkeypatch, _OUTAGE, retries=len(voice._RETRY_WAITS_S))
    assert out["status"] == "failed"
    assert len(filed) == 1 and "not transcribed" in filed[0]["content"] and filed[0]["review_status"] == "pending"


def test_a_voice_note_survives_a_database_that_is_away_for_a_moment(monkeypatch):
    """The phone deletes its copy at "accepted"; one failed insert then lost the note without a word."""
    from workers import voice_transcription as voice

    def refuse(_self):
        raise ConnectionError("database away")

    monkeypatch.setattr(voice.transcribe_voice_note, "retry", lambda **_k: Retry("later"))
    monkeypatch.setattr(Scripted, "execute", refuse)
    with pytest.raises(Retry):
        _transcribe(monkeypatch, {"text": "Seal weeps", "language": "en", "confidence": 0.9}, retries=0)


def test_a_voice_note_is_filed_with_what_was_said(monkeypatch):
    out, filed = _transcribe(monkeypatch, {"text": "Seal weeps", "language": "en", "confidence": 0.9}, retries=0)
    assert out["status"] == "complete" and filed[0]["content"] == "Seal weeps"
    assert filed[0]["session_context"]["recorded_at"] == "2026-01-02T03:30:00+00:00"


def test_the_draft_the_phone_wrote_is_used_only_when_transcription_fails_for_good(monkeypatch):
    from workers import voice_transcription as voice

    draft = {"device_transcript": "Seal leaks"}
    _, filed = _transcribe(monkeypatch, {"text": "Seal weeps", "language": "en", "confidence": 0.9}, 0, **draft)
    assert filed[0]["content"] == "Seal weeps" and filed[0]["session_context"]["device_transcript"] == "Seal leaks"
    assert filed[0]["session_context"]["transcribed"] is True
    _, filed = _transcribe(monkeypatch, _OUTAGE, len(voice._RETRY_WAITS_S), **draft)
    assert "not transcribed" in filed[0]["content"] and filed[0]["content"].endswith("Draft written on the device, not checked:\nSeal leaks")
    assert filed[0]["session_context"]["transcribed"] is False


# From here on the tests run Celery's own `retry`, so the limit it enforces is the one under test.

_HEARD = {"text": "Seal weeps", "language": "en", "confidence": 0.9}


def _run_voice_task(monkeypatch, retries, *, heard=_HEARD, insert_error=None, download_error=None):
    """One run of the task after `retries` retries. Returns its result and the rows it filed."""
    from api.services import whisper
    from workers import voice_transcription as voice

    db, rows = MagicMock(), []
    db.vault.download.side_effect = download_error or (lambda _p: b"audio")
    table = db.table.return_value
    table.select.return_value.eq.return_value.eq.return_value.eq.return_value.limit.return_value.execute.return_value.data = []

    def insert(row):
        if insert_error:
            raise insert_error
        rows.append(row)
        return MagicMock()

    table.insert.side_effect = insert

    def transcribe(*_a):
        if isinstance(heard, Exception):
            raise heard
        return dict(heard)

    monkeypatch.setattr(voice, "_db", lambda: db)
    monkeypatch.setattr(voice, "_run_ner", lambda _t: [])
    monkeypatch.setattr(whisper.WhisperService, "transcribe", transcribe)
    args = ("WO-1", "voice_notes/WO-1/a.webm", hashlib.sha256(b"audio").hexdigest(), "u", "a.webm")
    task = voice.transcribe_voice_note
    task.push_request(args=args, kwargs={}, retries=retries, called_directly=False, is_eager=True)
    try:
        return task.run(*args), rows
    finally:
        task.pop_request()


def test_a_note_is_filed_after_the_database_refuses_it_on_the_last_shared_retry(monkeypatch):
    """Four failed transcriptions used the whole budget, so one refused insert then lost the note."""
    from workers.voice_transcription import _RETRY_WAITS_S

    with pytest.raises(Retry) as asked:
        _run_voice_task(monkeypatch, 4, heard=_OUTAGE, insert_error=ConnectionError("database away"))
    assert asked.value.when == max(_RETRY_WAITS_S) and asked.value.sig.options["retries"] == 5

    out, rows = _run_voice_task(monkeypatch, 5, heard=_OUTAGE)
    assert out["status"] == "failed" and len(rows) == 1 and "not transcribed" in rows[0]["content"]
    # A provider that is back by then is used.
    out, rows = _run_voice_task(monkeypatch, 5)
    assert out["status"] == "complete" and [r["content"] for r in rows] == ["Seal weeps"]


def test_filing_gives_up_in_the_end_and_says_where_the_recording_is(monkeypatch):
    from workers.voice_transcription import _FILING_MAX_RETRIES

    refused = ConnectionError("database away")
    with pytest.raises(Retry):
        _run_voice_task(monkeypatch, _FILING_MAX_RETRIES - 1, insert_error=refused)
    with capture_logs() as logs, pytest.raises(ConnectionError):
        _run_voice_task(monkeypatch, _FILING_MAX_RETRIES, insert_error=refused)
    gave_up = [e for e in logs if e["event"] == "voice_transcription.filing_gave_up"]
    assert [(e["log_level"], e["storage_path"]) for e in gave_up] == [("error", "voice_notes/WO-1/a.webm")]


@pytest.mark.parametrize("broken", [
    {"heard": _OUTAGE}, {"heard": ValueError("not JSON")}, {"download_error": OSError("storage away")},
], ids=["transcription", "unreadable-reply", "download"])
def test_download_and_transcription_keep_their_own_four_retries(monkeypatch, broken):
    waits = []
    for retries in range(4):
        with pytest.raises(Retry) as asked:
            _run_voice_task(monkeypatch, retries, **broken)
        waits.append(asked.value.when)
    assert waits == [30, 120, 600, 2700]
    for retries in (4, 5, 50):
        out, rows = _run_voice_task(monkeypatch, retries, **broken)
        assert out["status"] == "failed" and len(rows) == 1


def test_no_voice_note_wait_outlasts_the_broker():
    """Redis hands a message held past its visibility timeout to a worker a second time."""
    from kombu.transport.redis import Channel

    from workers.celery_app import celery_app
    from workers.voice_transcription import _RETRY_WAITS_S

    assert max(_RETRY_WAITS_S) < celery_app.conf.broker_transport_options.get("visibility_timeout", Channel.visibility_timeout)


@pytest.mark.parametrize("broken", [
    {"heard": _OUTAGE}, {"download_error": OSError("storage away")}, {"insert_error": ConnectionError("database away")},
], ids=["transcription", "download", "filing"])
def test_a_note_stays_in_the_queue_when_the_queue_refuses_its_retry(monkeypatch, broken):
    """Celery drops a task whose retry message Redis will not take, and nothing had been filed."""
    from workers import voice_transcription as voice

    def refused(**_k):
        raise Reject("OOM command not allowed", requeue=False)

    waited = []
    monkeypatch.setattr(voice.transcribe_voice_note, "retry", refused)
    monkeypatch.setattr(voice.time, "sleep", waited.append)
    with pytest.raises(Reject) as kept:
        _run_voice_task(monkeypatch, 0, **broken)
    assert kept.value.requeue is True and waited == [60]


def test_a_note_survives_a_worker_that_is_killed():
    from workers.voice_transcription import transcribe_voice_note

    assert transcribe_voice_note.acks_late and transcribe_voice_note.reject_on_worker_lost


def test_one_recording_has_one_review_item_id(monkeypatch):
    """Two sends running at once each found nothing filed and filed the note twice."""
    ids = {_run_voice_task(monkeypatch, 0)[1][0]["item_id"] for _ in range(2)}
    assert len(ids) == 1
