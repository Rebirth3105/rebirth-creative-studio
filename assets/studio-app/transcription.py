"""Authenticated speech transcription and forced alignment endpoints.

Provider calls are user-triggered, metered operations. Every request requires
explicit provider-processing authorization and stores the source audio privately.
"""
from __future__ import annotations

import hashlib
import math
import os
import uuid
import shutil
import subprocess
import tempfile
from decimal import Decimal, InvalidOperation, ROUND_CEILING
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from auth_routes import _rate_limit, get_auth_db, get_current_user, require_csrf
from models import Asset, ConsentRecord, Project, Transcript, TranscriptionJob, User
from queueing import enqueue_transcription_job
from storage import MAX_MEDIA_BYTES, S3MediaStorage

router = APIRouter(prefix="/api/transcriptions", tags=["transcription"])
API_BASE = "https://api.elevenlabs.io/v1"
ALLOWED_TYPES = {"audio/mpeg", "audio/mp3", "audio/wav", "audio/x-wav", "audio/mp4", "audio/webm"}
MAX_TRANSCRIPT_TEXT = 500_000
MAX_AUDIO_DURATION_SECONDS = 15 * 60 * 60
CONSENT_TEXT_VERSION = "speech-processing-v1"


def _probe_audio_duration(audio: bytes, filename: str, operation: str = "transcribe") -> float:
    """Derive duration server-side; never trust a browser-supplied duration for billing."""
    executable = shutil.which("ffprobe")
    if not executable:
        raise HTTPException(503, "FFprobe is required for server-side transcription cost estimation.")
    suffix = os.path.splitext(filename)[1][:12] or ".audio"
    path = None
    try:
        with tempfile.NamedTemporaryFile(prefix="rebirth-stt-", suffix=suffix, delete=False) as source:
            source.write(audio)
            path = source.name
        result = subprocess.run(
            [executable, "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", path],
            capture_output=True, text=True, timeout=30, check=False,
        )
        if result.returncode != 0:
            raise HTTPException(422, "The uploaded audio duration could not be verified.")
        duration = float(result.stdout.strip())
        maximum = 10 * 60 * 60 if operation == "align" else MAX_AUDIO_DURATION_SECONDS
        if not 0.1 <= duration <= maximum:
            limit = "10 hours" if operation == "align" else "15 hours"
            raise HTTPException(422, f"Audio duration must be between 0.1 seconds and {limit}.")
        return duration
    except (ValueError, subprocess.TimeoutExpired):
        raise HTTPException(422, "The uploaded audio duration could not be verified.")
    finally:
        if path:
            try:
                os.unlink(path)
            except OSError:
                pass


def _estimate_metered_cost(duration_seconds: float, operation: str) -> Decimal:
    rate_name = (
        "ELEVENLABS_ALIGNMENT_COST_PER_MINUTE_USD"
        if operation == "align" else "ELEVENLABS_STT_COST_PER_MINUTE_USD"
    )
    raw_rate = os.getenv(rate_name, "").strip()
    if not raw_rate:
        raise HTTPException(503, f"{rate_name} must be configured before metered speech processing.")
    try:
        rate = Decimal(raw_rate)
        margin = Decimal(os.getenv("AI_COST_ESTIMATE_MARGIN", "1.20"))
    except InvalidOperation:
        raise HTTPException(503, "Speech processing pricing configuration is invalid.")
    if not rate.is_finite() or not margin.is_finite() or rate <= 0 or not Decimal("1.0") <= margin <= Decimal("3.0"):
        raise HTTPException(503, "Speech processing pricing configuration is invalid.")
    amount = Decimal(str(duration_seconds)) / Decimal("60") * rate * margin
    return amount.quantize(Decimal("0.0001"), rounding=ROUND_CEILING)


def _cost_confirmation_error(amount: Decimal, duration_seconds: float, operation: str):
    return HTTPException(409, detail={
        "code": "cost_confirmation_required",
        "operation": operation,
        "duration_seconds": round(duration_seconds, 3),
        "estimated_cost_usd": str(amount),
        "message": "Review and explicitly approve this server-calculated provider cost before submission.",
    })
CONSENT_TEXT = "I authorize ElevenLabs to process this audio for transcription and word-level alignment, and confirm that I have the rights to submit it."


def _valid_audio_signature(content_type: str, audio: bytes) -> bool:
    signatures = {
        "audio/mpeg": lambda data: data.startswith(b"ID3") or (
            len(data) > 1 and data[0] == 0xFF and (data[1] & 0xE0) == 0xE0
        ),
        "audio/mp3": lambda data: data.startswith(b"ID3") or (
            len(data) > 1 and data[0] == 0xFF and (data[1] & 0xE0) == 0xE0
        ),
        "audio/wav": lambda data: data.startswith(b"RIFF") and data[8:12] == b"WAVE",
        "audio/x-wav": lambda data: data.startswith(b"RIFF") and data[8:12] == b"WAVE",
        "audio/mp4": lambda data: len(data) > 8 and data[4:8] == b"ftyp",
        "audio/webm": lambda data: data.startswith(bytes.fromhex("1a45dfa3")),
    }
    validator = signatures.get(content_type)
    return bool(validator and validator(audio[:512]))


def _api_key(operation: str = "transcription") -> str:
    alignment = operation == "alignment"
    provider = os.getenv("AI_ALIGNMENT_PROVIDER" if alignment else "AI_TRANSCRIPTION_PROVIDER", "elevenlabs").strip().lower()
    if provider != "elevenlabs":
        return ""
    key_name = "AI_ALIGNMENT_API_KEY" if alignment else "AI_TRANSCRIPTION_API_KEY"
    return os.getenv(key_name, "").strip() or os.getenv("ELEVENLABS_API_KEY", "").strip()


def _owned_project(project_id: str, user: User, db: Session) -> Project:
    try:
        parsed = uuid.UUID(project_id)
    except ValueError:
        raise HTTPException(404, "Project not found.")
    project = db.query(Project).filter(Project.id == parsed, Project.owner_id == user.id).first()
    if project is None:
        raise HTTPException(404, "Project not found.")
    return project


def _owned_transcript(transcript_id: str, user: User, db: Session) -> Transcript:
    try:
        parsed = uuid.UUID(transcript_id)
    except ValueError:
        raise HTTPException(404, "Transcript not found.")
    row = db.query(Transcript).filter(
        Transcript.id == parsed, Transcript.owner_id == user.id
    ).first()
    if row is None:
        raise HTTPException(404, "Transcript not found.")
    return row


def _serialize(row: Transcript) -> dict[str, Any]:
    return {
        "id": str(row.id), "project_id": str(row.project_id),
        "asset_id": str(row.asset_id), "provider": row.provider,
        "model": row.model, "language_code": row.language_code,
        "language_probability": float(row.language_probability) if row.language_probability is not None else None, "text": row.text,
        "words": row.words_json or [], "characters": row.characters_json or [],
        "alignment_loss": float(row.alignment_loss) if row.alignment_loss is not None else None, "aligned": bool(row.aligned_at),
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def _validate_words(words: Any, duration_limit: float | None = None) -> list[dict[str, Any]]:
    if not isinstance(words, list) or len(words) > 100_000:
        raise ValueError("Provider returned an invalid word-timing collection.")
    clean = []
    previous_start = 0.0
    for item in words:
        if not isinstance(item, dict):
            raise ValueError("Provider returned a malformed word timing.")
        word = str(item.get("text") or "")
        start, end = item.get("start"), item.get("end")
        if (not word or not isinstance(start, (int, float)) or isinstance(start, bool)
                or not isinstance(end, (int, float)) or isinstance(end, bool)
                or not math.isfinite(float(start)) or not math.isfinite(float(end))
                or start < 0 or end < start or end - start > 120
                or start + 0.001 < previous_start
                or (duration_limit is not None and (
                    not math.isfinite(float(duration_limit)) or end > duration_limit + 2
                ))):
            raise ValueError("Provider returned invalid or non-monotonic word timestamps.")
        previous_start = float(start)
        clean.append({
            "text": word, "start": float(start), "end": float(end),
            "type": str(item.get("type") or "word"),
            "speaker_id": item.get("speaker_id"),
        })
    return clean


async def _provider_post(path: str, *, data: dict[str, str], audio: bytes,
                         filename: str, content_type: str) -> dict[str, Any]:
    key = _api_key("alignment" if path == "/forced-alignment" else "transcription")
    if not key:
        raise HTTPException(503, "Speech provider credentials are not configured.")
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(600.0, connect=10.0)) as client:
            response = await client.post(
                f"{API_BASE}{path}", headers={"xi-api-key": key},
                data=data, files={"file": (filename, audio, content_type)},
            )
    except httpx.TimeoutException:
        raise HTTPException(504, "Speech provider request timed out. Retry only after checking provider usage.")
    except httpx.HTTPError:
        raise HTTPException(502, "Speech provider could not be reached.")
    if response.status_code == 401:
        raise HTTPException(502, "Speech provider rejected the configured credentials.")
    if response.status_code == 429:
        raise HTTPException(429, "Speech provider rate limit reached. Try again later.")
    if response.status_code >= 400:
        raise HTTPException(502, f"Speech provider rejected the request (HTTP {response.status_code}).")
    try:
        result = response.json()
    except ValueError:
        raise HTTPException(502, "Speech provider returned an invalid response.")
    if not isinstance(result, dict):
        raise HTTPException(502, "Speech provider returned an invalid response.")
    return result


def _serialize_task(row: TranscriptionJob) -> dict[str, Any]:
    result = dict(row.result_json or {})
    return {
        "job_id": str(row.id),
        "operation": row.operation,
        "state": row.state,
        "progress": float(row.progress or 0),
        "transcript_id": result.get("transcript_id") or (str(row.transcript_id) if row.transcript_id else None),
        "result": result,
        "error_code": row.error_code,
        "error_message": row.error_message,
        "attempt_count": row.attempt_count,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        "completed_at": row.completed_at.isoformat() if row.completed_at else None,
    }


def _enqueue_task(row: TranscriptionJob, db: Session) -> dict[str, Any]:
    try:
        enqueue_transcription_job(str(row.id))
    except Exception:
        row.state = "FAILED"
        row.error_code = "queue_unavailable"
        row.error_message = "Background processing is unavailable. Configure Redis and the transcription worker."
        row.completed_at = datetime.now(timezone.utc)
        db.commit()
        raise HTTPException(503, row.error_message)
    return _serialize_task(row)


@router.post("", status_code=202)
async def transcribe_audio(
    request: Request,
    project_id: str = Form(...),
    provider_processing_authorized: bool = Form(False),
    rights_confirmed: bool = Form(False),
    idempotency_key: str = Form(""),
    confirm_cost: bool = Form(False),
    confirmed_cost_usd: str = Form(""),
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_auth_db),
):
    require_csrf(request)
    _rate_limit(request, "speech-transcription", limit=5, window=3600)
    if not provider_processing_authorized or not rights_confirmed:
        raise HTTPException(400, "Explicit authorization for ElevenLabs processing and confirmation of media rights are required.")
    project = _owned_project(project_id, user, db)
    key = (idempotency_key or str(uuid.uuid4())).strip()
    if not key or len(key) > 160:
        raise HTTPException(422, "A valid transcription idempotency key is required.")
    existing = db.query(TranscriptionJob).filter(
        TranscriptionJob.owner_id == user.id,
        TranscriptionJob.idempotency_key == key,
    ).first()
    if existing is not None:
        await file.close()
        if existing.project_id != project.id or existing.operation != "transcribe":
            raise HTTPException(409, "This idempotency key is already bound to another task.")
        if existing.state == "FAILED" and existing.error_code == "queue_unavailable":
            existing.state = "QUEUED"
            existing.error_code = None
            existing.error_message = None
            existing.completed_at = None
            db.commit()
            db.refresh(existing)
            return _enqueue_task(existing, db)
        return _serialize_task(existing)
    content_type = (file.content_type or "").split(";", 1)[0].lower()
    if content_type not in ALLOWED_TYPES:
        raise HTTPException(415, "Unsupported audio type. Use MP3, WAV, M4A or WebM.")
    filename = (file.filename or "recording").replace("/", "_").replace("\\", "_")[:180]
    chunks, total = [], 0
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > MAX_MEDIA_BYTES:
            await file.close()
            raise HTTPException(413, "Audio exceeds the 500 MiB studio upload limit.")
        chunks.append(chunk)
    await file.close()
    audio = b"".join(chunks)
    if len(audio) < 1024:
        raise HTTPException(422, "Audio file is empty or too short.")
    if not _valid_audio_signature(content_type, audio):
        raise HTTPException(415, "Audio bytes do not match the declared media type.")
    if not _api_key():
        raise HTTPException(503, "Speech provider credentials are not configured.")
    duration_seconds = _probe_audio_duration(audio, filename)
    estimated_cost = _estimate_metered_cost(duration_seconds, "transcribe")
    try:
        confirmed_amount = Decimal(confirmed_cost_usd) if confirmed_cost_usd else None
    except InvalidOperation:
        confirmed_amount = None
    if not confirm_cost or confirmed_amount != estimated_cost:
        raise _cost_confirmation_error(estimated_cost, duration_seconds, "transcribe")
    storage = S3MediaStorage()
    try:
        stored = storage.put_bytes(
            str(user.id), str(project.id), "speech_audio",
            "audio/mpeg" if content_type == "audio/mp3" else (
                "audio/wav" if content_type == "audio/x-wav" else content_type
            ),
            audio,
        )
    except Exception:
        raise HTTPException(503, "Private media storage is not configured or available.")
    asset = Asset(
        owner_id=user.id, project_id=project.id, kind="speech_audio",
        storage_key=stored["storage_key"], mime_type=stored["mime_type"],
        size_bytes=stored["size_bytes"], sha256=stored["sha256"], status="READY",
        metadata_json={"original_filename": filename, "provider_processing": "elevenlabs_scribe", "duration_seconds": duration_seconds, "estimated_cost_usd": str(estimated_cost)},
    )
    db.add(asset)
    db.flush()
    consent = ConsentRecord(
        owner_id=user.id, asset_id=asset.id, provider="elevenlabs",
        purpose="speech_processing", consent_text_version=CONSENT_TEXT_VERSION,
        consent_text_sha256=hashlib.sha256(CONSENT_TEXT.encode("utf-8")).hexdigest(),
        rights_confirmed=True,
    )
    task = TranscriptionJob(
        owner_id=user.id, project_id=project.id, asset_id=asset.id,
        operation="transcribe", state="QUEUED", idempotency_key=key,
        progress=0, result_json={"estimated_cost_usd": str(estimated_cost), "duration_seconds": duration_seconds},
    )
    db.add(consent)
    db.add(task)
    try:
        db.commit()
        db.refresh(task)
    except Exception:
        db.rollback()
        try:
            storage.delete(stored["storage_key"])
        except Exception:
            pass
        raise HTTPException(409, "Could not persist the transcription request. Retry with a new idempotency key.")
    return _enqueue_task(task, db)


@router.post("/jobs/{job_id}/cancel")
def cancel_transcription_job(job_id: str, request: Request,
                             user: User = Depends(get_current_user),
                             db: Session = Depends(get_auth_db)):
    require_csrf(request)
    try:
        parsed = uuid.UUID(job_id)
    except ValueError:
        raise HTTPException(404, "Transcription job not found.")
    row = db.query(TranscriptionJob).filter(
        TranscriptionJob.id == parsed, TranscriptionJob.owner_id == user.id
    ).with_for_update().first()
    if row is None:
        raise HTTPException(404, "Transcription job not found.")
    if row.state in {"COMPLETED", "FAILED", "CANCELLED"}:
        return _serialize_task(row)
    if row.state != "QUEUED":
        raise HTTPException(409, "A provider request is already running and cannot be safely cancelled.")
    row.state = "CANCELLED"
    row.error_code = "cancelled_by_user"
    row.error_message = "Cancelled before the provider request started."
    row.completed_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(row)
    return _serialize_task(row)


@router.get("/consents")
def list_speech_consents(user: User = Depends(get_current_user), db: Session = Depends(get_auth_db)):
    rows = db.query(ConsentRecord).filter(
        ConsentRecord.owner_id == user.id,
        ConsentRecord.purpose == "speech_processing",
    ).order_by(ConsentRecord.granted_at.desc()).limit(200).all()
    return {"consents": [{
        "id": str(row.id), "asset_id": str(row.asset_id) if row.asset_id else None,
        "provider": row.provider, "granted_at": row.granted_at.isoformat() if row.granted_at else None,
        "revoked_at": row.revoked_at.isoformat() if row.revoked_at else None,
        "consent_text_version": row.consent_text_version,
    } for row in rows]}

@router.post("/consents/{consent_id}/revoke")
def revoke_speech_consent(consent_id: str, request: Request,
                          user: User = Depends(get_current_user),
                          db: Session = Depends(get_auth_db)):
    require_csrf(request)
    try:
        parsed = uuid.UUID(consent_id)
    except ValueError:
        raise HTTPException(404, "Speech-processing consent record not found.")
    row = db.query(ConsentRecord).filter(
        ConsentRecord.id == parsed, ConsentRecord.owner_id == user.id,
        ConsentRecord.purpose == "speech_processing",
    ).with_for_update().first()
    if row is None:
        raise HTTPException(404, "Speech-processing consent record not found.")
    if row.revoked_at is None:
        row.revoked_at = datetime.now(timezone.utc)
        db.commit()
    return {"id": str(row.id), "revoked": True, "revoked_at": row.revoked_at.isoformat()}
@router.get("/jobs/{job_id}")
def get_transcription_job(job_id: str, user: User = Depends(get_current_user),
                          db: Session = Depends(get_auth_db)):
    try:
        parsed = uuid.UUID(job_id)
    except ValueError:
        raise HTTPException(404, "Transcription job not found.")
    row = db.query(TranscriptionJob).filter(
        TranscriptionJob.id == parsed, TranscriptionJob.owner_id == user.id
    ).first()
    if row is None:
        raise HTTPException(404, "Transcription job not found.")
    if row.state == "RUNNING":
        started = row.started_at
        if started is not None and started.tzinfo is None:
            started = started.replace(tzinfo=timezone.utc)
        if started is None or datetime.now(timezone.utc) - started >= timedelta(minutes=25):
            row.state = "FAILED"
            row.error_code = "worker_interrupted"
            row.error_message = "The worker stopped during processing. Check provider usage before submitting a new request."
            row.completed_at = datetime.now(timezone.utc)
            db.commit()
            db.refresh(row)
    return _serialize_task(row)


class TranscriptUpdate(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_TRANSCRIPT_TEXT)


class CostConfirmation(BaseModel):
    confirm_cost: bool = False
    confirmed_cost_usd: str = ""


@router.get("")
def list_transcripts(project_id: str, user: User = Depends(get_current_user),
                     db: Session = Depends(get_auth_db)):
    project = _owned_project(project_id, user, db)
    rows = db.query(Transcript).filter(
        Transcript.owner_id == user.id, Transcript.project_id == project.id
    ).order_by(Transcript.created_at.desc()).limit(100).all()
    return {"transcripts": [_serialize(row) for row in rows]}


@router.get("/{transcript_id}")
def get_transcript(transcript_id: str, user: User = Depends(get_current_user),
                   db: Session = Depends(get_auth_db)):
    return _serialize(_owned_transcript(transcript_id, user, db))


@router.patch("/{transcript_id}")
def update_transcript(transcript_id: str, body: TranscriptUpdate, request: Request,
                      user: User = Depends(get_current_user),
                      db: Session = Depends(get_auth_db)):
    require_csrf(request)
    row = _owned_transcript(transcript_id, user, db)
    row.text = body.text.strip()
    row.aligned_at = None
    row.words_json = []
    row.characters_json = []
    row.alignment_loss = None
    row.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(row)
    return _serialize(row)


@router.post("/{transcript_id}/align", status_code=202)
async def align_transcript(transcript_id: str, request: Request,
                           body: CostConfirmation = Body(default=CostConfirmation()),
                           user: User = Depends(get_current_user),
                           db: Session = Depends(get_auth_db)):
    require_csrf(request)
    _rate_limit(request, "forced-alignment", limit=5, window=3600)
    row = _owned_transcript(transcript_id, user, db)
    if not row.text.strip():
        raise HTTPException(422, "Add transcript text before alignment.")
    if not _api_key("alignment"):
        raise HTTPException(503, "Forced-alignment provider credentials are not configured.")
    asset = db.query(Asset).filter(
        Asset.id == row.asset_id, Asset.owner_id == user.id, Asset.status == "READY"
    ).first()
    if asset is None:
        raise HTTPException(404, "Source audio asset not found.")
    consent = db.query(ConsentRecord).filter(
        ConsentRecord.owner_id == user.id,
        ConsentRecord.asset_id == asset.id,
        ConsentRecord.provider == "elevenlabs",
        ConsentRecord.purpose == "speech_processing",
        ConsentRecord.revoked_at.is_(None),
        ConsentRecord.rights_confirmed.is_(True),
    ).order_by(ConsentRecord.granted_at.desc()).first()
    if consent is None:
        raise HTTPException(403, "Current explicit consent for ElevenLabs speech processing is required.")
    key = (request.headers.get("Idempotency-Key") or str(uuid.uuid4())).strip()
    if not key or len(key) > 140:
        raise HTTPException(422, "A valid alignment idempotency key is required.")
    key = "align-" + key
    existing = db.query(TranscriptionJob).filter(
        TranscriptionJob.owner_id == user.id,
        TranscriptionJob.idempotency_key == key,
    ).first()
    if existing is not None:
        if existing.transcript_id != row.id or existing.operation != "align":
            raise HTTPException(409, "This idempotency key is already bound to another task.")
        if existing.state == "FAILED" and existing.error_code == "queue_unavailable":
            existing.state = "QUEUED"
            existing.error_code = None
            existing.error_message = None
            existing.completed_at = None
            db.commit()
            db.refresh(existing)
            return _enqueue_task(existing, db)
        return _serialize_task(existing)
    storage = S3MediaStorage()
    try:
        response = storage.client.get_object(Bucket=storage.config.bucket, Key=asset.storage_key)
        source_body = response["Body"]
        try:
            audio = source_body.read(MAX_MEDIA_BYTES + 1)
        finally:
            source_body.close()
    except Exception:
        raise HTTPException(503, "Private source audio is unavailable for alignment cost estimation.")
    if not audio or len(audio) > MAX_MEDIA_BYTES:
        raise HTTPException(413, "Source audio exceeds the alignment processing limit.")
    filename = str((asset.metadata_json or {}).get("original_filename") or "recording")
    duration_seconds = _probe_audio_duration(audio, filename, operation="align")
    estimated_cost = _estimate_metered_cost(duration_seconds, "align")
    try:
        confirmed_amount = Decimal(body.confirmed_cost_usd) if body.confirmed_cost_usd else None
    except InvalidOperation:
        confirmed_amount = None
    if not body.confirm_cost or confirmed_amount != estimated_cost:
        raise _cost_confirmation_error(estimated_cost, duration_seconds, "align")
    task = TranscriptionJob(
        owner_id=user.id, project_id=row.project_id, asset_id=asset.id,
        transcript_id=row.id, operation="align", state="QUEUED",
        idempotency_key=key, progress=0,
        result_json={"estimated_cost_usd": str(estimated_cost), "duration_seconds": duration_seconds},
    )
    db.add(task)
    db.commit()
    db.refresh(task)
    return _enqueue_task(task, db)
