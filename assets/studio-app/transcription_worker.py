"""RQ worker for durable speech transcription and forced alignment."""
from __future__ import annotations

import asyncio
import math
import uuid
from decimal import Decimal, InvalidOperation
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException

from database import build_engine, session_factory
from models import Asset, ConsentRecord, Transcript, TranscriptionJob
from storage import MAX_MEDIA_BYTES, S3MediaStorage
from transcription import _api_key, _provider_post, _validate_words

_ENGINE = None


def _factory():
    global _ENGINE
    if _ENGINE is None:
        _ENGINE = build_engine()
    return session_factory(_ENGINE)


def _read_source(asset: Asset) -> bytes:
    storage = S3MediaStorage()
    response = storage.client.get_object(Bucket=storage.config.bucket, Key=asset.storage_key)
    body = response["Body"]
    try:
        audio = body.read(MAX_MEDIA_BYTES + 1)
    finally:
        body.close()
    if not audio or len(audio) > MAX_MEDIA_BYTES:
        raise ValueError("Stored source audio is empty or exceeds the processing limit.")
    return audio


def _validate_characters(characters, duration_limit: float | None = None):
    """Validate provider character timings against the verified source duration."""
    if not isinstance(characters, list) or len(characters) > 1_000_000:
        raise ValueError("Provider returned invalid character timing data.")
    if duration_limit is not None and (
        not isinstance(duration_limit, (int, float))
        or isinstance(duration_limit, bool)
        or not math.isfinite(float(duration_limit))
        or duration_limit <= 0
    ):
        raise ValueError("Verified source duration is invalid.")
    clean = []
    previous_start = 0.0
    for item in characters:
        if (not isinstance(item, dict)
                or not isinstance(item.get("start"), (int, float))
                or isinstance(item.get("start"), bool)
                or not isinstance(item.get("end"), (int, float))
                or isinstance(item.get("end"), bool)
                or not math.isfinite(float(item["start"]))
                or not math.isfinite(float(item["end"]))
                or item["start"] < 0 or item["end"] < item["start"]
                or item["end"] - item["start"] > 120
                or item["start"] + 0.001 < previous_start
                or (duration_limit is not None and item["end"] > duration_limit + 2)):
            raise ValueError("Provider returned invalid character timing data.")
        previous_start = float(item["start"])
        clean.append({
            "text": str(item.get("text") or ""),
            "start": float(item["start"]),
            "end": float(item["end"]),
        })
    return clean


def _provider_call_with_consent(factory, owner_id, asset_id, path, data, audio, filename, content_type):
    """Hold the matching consent row lock throughout the external data transfer."""
    with factory() as db:
        consent = db.query(ConsentRecord).filter(
            ConsentRecord.owner_id == owner_id,
            ConsentRecord.asset_id == asset_id,
            ConsentRecord.provider == "elevenlabs",
            ConsentRecord.purpose == "speech_processing",
            ConsentRecord.revoked_at.is_(None),
            ConsentRecord.rights_confirmed.is_(True),
        ).order_by(ConsentRecord.granted_at.desc()).with_for_update().first()
        if consent is None:
            raise PermissionError("Explicit ElevenLabs processing consent is missing or revoked.")
        result = asyncio.run(_provider_post(
            path, data=data, audio=audio, filename=filename, content_type=content_type,
        ))
        db.commit()
        return result

def process_transcription_job(job_id: str) -> str:
    """Execute one persisted transcription/alignment task from the RQ queue."""
    parsed = uuid.UUID(str(job_id))
    factory = _factory()
    with factory() as db:
        task = db.query(TranscriptionJob).filter(
            TranscriptionJob.id == parsed
        ).with_for_update().first()
        if task is None:
            return "NOT_FOUND"
        if task.state in {"COMPLETED", "FAILED", "CANCELLED"}:
            return task.state
        try:
            approved_cost = Decimal(str((task.result_json or {}).get("estimated_cost_usd", "")))
            approved_duration = float((task.result_json or {}).get("duration_seconds", 0))
            max_duration = 10 * 60 * 60 if task.operation == "align" else 15 * 60 * 60
            if not approved_cost.is_finite() or approved_cost <= 0 or not 0 < approved_duration <= max_duration:
                raise InvalidOperation
        except (InvalidOperation, TypeError, ValueError):
            task.state = "FAILED"
            task.error_code = "cost_approval_required"
            task.error_message = "A server-calculated cost estimate and explicit approval are required before provider processing."
            task.completed_at = datetime.now(timezone.utc)
            db.commit()
            return "FAILED"
        # RQ's job ID is stable. Do not issue a second metered provider request
        # if the same task is delivered again while its first attempt is active.
        if task.state == "RUNNING":
            started = task.started_at
            if started is not None and started.tzinfo is None:
                started = started.replace(tzinfo=timezone.utc)
            if started is not None and datetime.now(timezone.utc) - started < timedelta(minutes=25):
                return "ALREADY_RUNNING"
            # Never repeat a metered provider call automatically after worker loss.
            task.state = "FAILED"
            task.error_code = "worker_interrupted"
            task.error_message = "The worker stopped during processing. Check provider usage before submitting a new request."
            task.completed_at = datetime.now(timezone.utc)
            db.commit()
            return "FAILED"
        task.state = "RUNNING"
        task.progress = 5
        task.attempt_count += 1
        task.started_at = datetime.now(timezone.utc)
        task.error_code = None
        task.error_message = None
        asset = db.query(Asset).filter(
            Asset.id == task.asset_id,
            Asset.owner_id == task.owner_id,
            Asset.project_id == task.project_id,
            Asset.status == "READY",
            Asset.kind == "speech_audio",
        ).first()
        transcript = None
        if task.operation == "align" and task.transcript_id:
            transcript = db.query(Transcript).filter(
                Transcript.id == task.transcript_id,
                Transcript.owner_id == task.owner_id,
                Transcript.project_id == task.project_id,
                Transcript.asset_id == task.asset_id,
            ).first()
        operation = task.operation
        task_id = task.id
        filename = str((asset.metadata_json or {}).get("original_filename") or "recording") if asset else "recording"
        db.commit()

    try:
        if not _api_key("alignment" if operation == "align" else "transcription"):
            raise RuntimeError("Speech provider credentials are not configured for this operation.")
        if asset is None:
            raise ValueError("The private source audio asset is unavailable.")
        if operation == "align" and (transcript is None or not transcript.text.strip()):
            raise ValueError("The transcript to align is unavailable.")
        audio = _read_source(asset)
        with factory() as db:
            task = db.get(TranscriptionJob, task_id)
            if task is None or task.state != "RUNNING":
                return "CANCELLED"
            task.progress = 20
            db.commit()

        if operation == "transcribe":
            result = _provider_call_with_consent(
                factory, task.owner_id, asset.id, "/speech-to-text",
                {"model_id": "scribe_v3", "timestamps_granularity": "word", "diarize": "true"},
                audio, filename, asset.mime_type,
            )
            text_value = str(result.get("text") or "").strip()
            if not text_value or len(text_value) > 500_000 or not result.get("words"):
                raise ValueError("The speech provider returned an empty transcript or no word timings.")
            words = _validate_words(result.get("words") or [], duration_limit=approved_duration)
            transcript = Transcript(
                owner_id=task.owner_id,
                project_id=task.project_id,
                asset_id=asset.id,
                provider="elevenlabs",
                model="scribe_v3",
                language_code=result.get("language_code"),
                language_probability=result.get("language_probability"),
                text=text_value,
                words_json=words,
                characters_json=[],
            )
            with factory() as db:
                current = db.get(TranscriptionJob, task_id)
                if current is None or current.state != "RUNNING":
                    return "CANCELLED"
                db.add(transcript)
                db.flush()
                current.transcript_id = transcript.id
                current.result_json = {**(current.result_json or {}), "transcript_id": str(transcript.id), "word_count": len(words)}
                current.state = "COMPLETED"
                current.progress = 100
                current.completed_at = datetime.now(timezone.utc)
                db.commit()
            return "COMPLETED"

        if operation == "align":
            result = _provider_call_with_consent(
                factory, task.owner_id, asset.id, "/forced-alignment",
                {"text": transcript.text}, audio, filename, asset.mime_type,
            )
            words = _validate_words(result.get("words") or [], duration_limit=approved_duration)
            if not words:
                raise ValueError("The alignment provider returned no word timings.")
            characters = _validate_characters(result.get("characters") or [], duration_limit=approved_duration)
            loss = result.get("loss")
            if loss is not None and (
                not isinstance(loss, (int, float)) or isinstance(loss, bool) or loss < 0
            ):
                raise ValueError("The alignment provider returned an invalid loss value.")
            with factory() as db:
                current = db.get(TranscriptionJob, task_id)
                saved = db.get(Transcript, transcript.id)
                if current is None or current.state != "RUNNING" or saved is None:
                    return "CANCELLED"
                now = datetime.now(timezone.utc)
                saved.words_json = words
                saved.characters_json = characters
                saved.alignment_loss = float(loss) if loss is not None else None
                saved.aligned_at = now
                saved.updated_at = now
                current.result_json = {**(current.result_json or {}), "transcript_id": str(saved.id), "word_count": len(words)}
                current.state = "COMPLETED"
                current.progress = 100
                current.completed_at = now
                db.commit()
            return "COMPLETED"

        raise ValueError("Unsupported transcription task operation.")
    except Exception as exc:
        # Provider responses are sanitized by _provider_post; do not persist
        # arbitrary exception strings that might contain request details.
        message = exc.detail if isinstance(exc, HTTPException) else str(exc)
        if not message or len(message) > 240 or any(secret in message.lower() for secret in ("api_key", "xi-api-key", "authorization")):
            message = "The transcription provider task failed. Check server diagnostics."
        with factory() as db:
            current = db.get(TranscriptionJob, task_id)
            if current is not None and current.state not in {"COMPLETED", "CANCELLED"}:
                current.state = "FAILED"
                current.progress = 0
                current.error_code = "transcription_task_failed"
                current.error_message = message
                current.completed_at = datetime.now(timezone.utc)
                db.commit()
        return "FAILED"
