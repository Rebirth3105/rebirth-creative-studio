"""Authenticated speech transcription and forced alignment endpoints.

Provider calls are user-triggered, metered operations. Every request requires
explicit provider-processing authorization and stores the source audio privately.
"""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone
from typing import Any

import httpx
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from auth_routes import _rate_limit, get_auth_db, get_current_user, require_csrf
from models import Asset, Project, Transcript, User
from storage import MAX_MEDIA_BYTES, S3MediaStorage

router = APIRouter(prefix="/api/transcriptions", tags=["transcription"])
API_BASE = "https://api.elevenlabs.io/v1"
ALLOWED_TYPES = {"audio/mpeg", "audio/mp3", "audio/wav", "audio/x-wav", "audio/mp4", "audio/webm"}
MAX_TRANSCRIPT_TEXT = 500_000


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


def _api_key() -> str:
    provider = os.getenv("AI_TRANSCRIPTION_PROVIDER", "elevenlabs").strip().lower()
    if provider != "elevenlabs":
        return ""
    return (os.getenv("AI_TRANSCRIPTION_API_KEY", "").strip()
            or os.getenv("ELEVENLABS_API_KEY", "").strip())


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
                or start < 0 or end < start or end - start > 120
                or start + 0.001 < previous_start
                or (duration_limit is not None and end > duration_limit + 2)):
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
    key = _api_key()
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


@router.post("")
async def transcribe_audio(
    request: Request,
    project_id: str = Form(...),
    provider_processing_authorized: bool = Form(False),
    rights_confirmed: bool = Form(False),
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_auth_db),
):
    require_csrf(request)
    _rate_limit(request, "speech-transcription", limit=5, window=3600)
    if not provider_processing_authorized or not rights_confirmed:
        raise HTTPException(400, "Explicit authorization for ElevenLabs processing and confirmation of media rights are required.")
    project = _owned_project(project_id, user, db)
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
            raise HTTPException(413, "Audio exceeds the 500 MiB studio upload limit.")
        chunks.append(chunk)
    await file.close()
    audio = b"".join(chunks)
    if len(audio) < 1024:
        raise HTTPException(422, "Audio file is empty or too short.")
    if not _api_key():
        raise HTTPException(503, "Speech provider credentials are not configured.")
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
        metadata_json={"original_filename": filename, "provider_processing": "elevenlabs_scribe"},
    )
    db.add(asset)
    db.flush()
    try:
        result = await _provider_post(
            "/speech-to-text",
            data={"model_id": "scribe_v2", "timestamps_granularity": "word"},
            audio=audio, filename=filename, content_type=content_type,
        )
        text = str(result.get("text") or "").strip()
        if not text or len(text) > MAX_TRANSCRIPT_TEXT or not result.get("words"):
            raise ValueError("Speech provider returned an empty transcript or no word timings.")
        words = _validate_words(result.get("words") or [])
    except HTTPException:
        db.rollback()
        try:
            storage.delete(stored["storage_key"])
        except Exception:
            pass
        raise
    except ValueError:
        db.rollback()
        try:
            storage.delete(stored["storage_key"])
        except Exception:
            pass
        raise HTTPException(502, "Speech provider returned invalid transcript data.")
    row = Transcript(
        owner_id=user.id, project_id=project.id, asset_id=asset.id,
        provider="elevenlabs", model="scribe_v2", text=text,
        language_code=result.get("language_code"),
        language_probability=result.get("language_probability"),
        words_json=words, characters_json=[],
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return _serialize(row)


class TranscriptUpdate(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_TRANSCRIPT_TEXT)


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


@router.post("/{transcript_id}/align")
async def align_transcript(transcript_id: str, request: Request,
                           user: User = Depends(get_current_user),
                           db: Session = Depends(get_auth_db)):
    require_csrf(request)
    _rate_limit(request, "forced-alignment", limit=5, window=3600)
    row = _owned_transcript(transcript_id, user, db)
    if not row.text.strip():
        raise HTTPException(422, "Add transcript text before alignment.")
    asset = db.query(Asset).filter(
        Asset.id == row.asset_id, Asset.owner_id == user.id, Asset.status == "READY"
    ).first()
    if asset is None:
        raise HTTPException(404, "Source audio asset not found.")
    try:
        storage = S3MediaStorage()
        response = storage.client.get_object(Bucket=storage.config.bucket, Key=asset.storage_key)
        body = response["Body"]
        try:
            audio = body.read(MAX_MEDIA_BYTES + 1)
        finally:
            body.close()
    except Exception:
        raise HTTPException(503, "Private source audio could not be retrieved.")
    if not audio or len(audio) > MAX_MEDIA_BYTES:
        raise HTTPException(422, "Stored source audio is invalid or exceeds the processing limit.")
    result = await _provider_post(
        "/forced-alignment",
        data={"text": row.text},
        audio=audio, filename="source-audio", content_type=asset.mime_type,
    )
    try:
        words = _validate_words(result.get("words") or [])
        characters = result.get("characters") or []
        if not words:
            raise ValueError("No word timing data returned.")
        for item in characters:
            if (not isinstance(item, dict) or not isinstance(item.get("start"), (int, float))
                    or not isinstance(item.get("end"), (int, float))
                    or item["start"] < 0 or item["end"] < item["start"]):
                raise ValueError("Invalid character timing.")
        loss = result.get("loss")
        if loss is not None and (not isinstance(loss, (int, float)) or loss < 0):
            raise ValueError("Invalid alignment loss.")
    except ValueError:
        raise HTTPException(502, "Forced-alignment provider returned invalid timing data.")
    row.words_json = words
    row.characters_json = characters
    row.alignment_loss = float(loss) if loss is not None else None
    row.aligned_at = datetime.now(timezone.utc)
    row.updated_at = row.aligned_at
    db.commit()
    db.refresh(row)
    return _serialize(row)
