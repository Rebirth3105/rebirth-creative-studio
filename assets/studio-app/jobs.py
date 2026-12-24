"""Authenticated provider job estimate, submission, status, and cancellation API."""
from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, text
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from auth_routes import _rate_limit, get_auth_db, get_current_user, require_csrf
from models import Asset, Project, ProviderJob as ProviderJobRecord, User
from assets import CONSENT_PURPOSE, TRANSCRIPTION_PURPOSE, require_external_media_consent
from pricing import estimate_job_cost
from provider_adapters import build_provider_registry
from providers import Capability
from queueing import enqueue_provider_job
from storage import S3MediaStorage


router = APIRouter(prefix="/api/jobs", tags=["provider-jobs"])
TERMINAL_STATES = {"COMPLETED", "FAILED", "CANCELLED"}


class JobEstimateRequest(BaseModel):
    project_id: str
    provider: str = Field(min_length=1, max_length=100)
    capability: str = Field(min_length=1, max_length=80)
    payload: dict[str, Any]


class JobCreateRequest(JobEstimateRequest):
    confirm_cost: bool
    confirmed_cost_usd: Decimal
    idempotency_key: str | None = Field(default=None, max_length=160)


def _owned_project(project_id: str, user: User, db: Session) -> Project:
    try:
        parsed_id = uuid.UUID(project_id)
    except ValueError:
        raise HTTPException(404, "Project not found.")
    project = db.query(Project).filter(
        Project.id == parsed_id, Project.owner_id == user.id
    ).first()
    if project is None:
        raise HTTPException(404, "Project not found.")
    return project


def _prepare(provider: str, capability_value: str, payload: dict[str, Any]):
    try:
        capability = Capability(capability_value)
    except ValueError:
        raise HTTPException(422, "Unsupported provider capability.")
    if any(key.startswith("_") for key in payload):
        raise HTTPException(422, "Reserved provider payload fields are not accepted.")
    try:
        encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError):
        raise HTTPException(422, "Provider payload must be valid JSON.")
    if len(encoded) > 64 * 1024:
        raise HTTPException(413, "Provider request payload exceeds 64 KiB.")
    registry = build_provider_registry()
    adapter = registry.get_adapter(provider)
    if adapter is None or capability not in adapter.capabilities:
        raise HTTPException(409, "No compatible real provider adapter is configured for this capability.")
    status = next((item for item in registry.status() if item["capability"] == capability.value), None)
    if not status or status["provider"] != provider or status["state"] != "configured_unverified":
        raise HTTPException(409, "The configured provider credential or adapter is unavailable.")
    return capability, adapter


async def _estimate(body: JobEstimateRequest, user: User, db: Session):
    project = _owned_project(body.project_id, user, db)
    try:
        requested_capability = Capability(body.capability)
    except ValueError:
        raise HTTPException(422, "Unsupported provider capability.")
    if requested_capability in {Capability.AUDIO_TO_VIDEO, Capability.TRANSCRIPTION}:
        source_asset_id = body.payload.get("source_asset_id")
        if not isinstance(source_asset_id, str):
            raise HTTPException(422, "Audio-to-video requires a persisted source_asset_id.")
        try:
            parsed_asset_id = uuid.UUID(source_asset_id)
        except ValueError:
            raise HTTPException(422, "Audio source asset identifier is invalid.")
        source_asset = db.query(Asset).filter(
            Asset.id == parsed_asset_id, Asset.owner_id == user.id
        ).first()
        if source_asset is None or source_asset.project_id != project.id:
            raise HTTPException(404, "Audio source asset not found in this project.")
        if requested_capability == Capability.TRANSCRIPTION and (
            source_asset.status != "READY"
            or source_asset.kind not in {"source_audio", "recording", "mix", "vocal", "instrumental", "stem"}
            or source_asset.mime_type not in {"audio/mpeg", "audio/wav", "audio/x-wav", "audio/mp4", "audio/webm"}
        ):
            raise HTTPException(422, "Transcription requires a verified, supported audio asset in this project.")
        # This check runs on the server for both estimates and submissions. A
        # browser checkbox or a consent for another provider/asset/purpose is
        # never sufficient authorization.
        purpose = TRANSCRIPTION_PURPOSE if requested_capability == Capability.TRANSCRIPTION else CONSENT_PURPOSE
        require_external_media_consent(
            db, user, source_asset, body.provider, purpose,
        )
    capability, adapter = _prepare(body.provider, body.capability, body.payload)
    try:
        health = await adapter.health_check()
    except Exception:
        health = None
    if health is None or not health.healthy:
        raise HTTPException(503, "Provider health check failed; no job was submitted.")
    try:
        amount, details = estimate_job_cost(body.provider, capability, body.payload)
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(409, str(exc))
    return capability, amount, details



def _lock_submission_budget(owner_id: uuid.UUID, db: Session) -> None:
    """Serialize quota reservations before checking and committing a new job.

    PostgreSQL advisory locking protects the global budget from concurrent
    submissions by different users. The owner row lock additionally serializes
    that user's active-job and storage-quota reservations. SQLite test/dev
    databases do not implement row/advisory locks; production uses PostgreSQL.
    """
    bind = db.get_bind()
    if bind.dialect.name == "postgresql":
        # Stable application-wide lock key; no user data is included.
        db.execute(text("SELECT pg_advisory_xact_lock(:lock_key)"),
                   {"lock_key": 0x52454249525448})
    owner = db.query(User.id).filter(User.id == owner_id).with_for_update().first()
    if owner is None:
        raise HTTPException(401, "Authenticated account no longer exists.")


def _check_budget(owner_id: uuid.UUID, amount: Decimal, db: Session) -> None:
    raw_budget = os.getenv("AI_USER_DAILY_BUDGET_USD", "").strip()
    if not raw_budget:
        raise HTTPException(503, "AI_USER_DAILY_BUDGET_USD must be configured before paid generation is enabled.")
    try:
        user_budget = Decimal(raw_budget)
        max_active = int(os.getenv("MAX_ACTIVE_PROVIDER_JOBS_PER_USER", "3"))
    except Exception:
        raise HTTPException(503, "AI budget or concurrency configuration is invalid.")
    if user_budget <= 0 or max_active < 1:
        raise HTTPException(503, "AI user budget and active-job limit must be positive.")
    cutoff = datetime.now(timezone.utc) - timedelta(days=1)
    spent = db.query(func.coalesce(func.sum(ProviderJobRecord.estimated_cost), 0)).filter(
        ProviderJobRecord.owner_id == owner_id,
        ProviderJobRecord.created_at >= cutoff,
        ProviderJobRecord.cost_approved_at.isnot(None),
    ).scalar() or Decimal("0")
    if Decimal(str(spent)) + amount > user_budget:
        raise HTTPException(429, "This request exceeds the configured rolling 24-hour user generation budget.")
    active = db.query(func.count(ProviderJobRecord.id)).filter(
        ProviderJobRecord.owner_id == owner_id,
        ProviderJobRecord.state.in_(["QUEUED", "VALIDATING", "RUNNING", "POST_PROCESSING"]),
    ).scalar() or 0
    if active >= max_active:
        raise HTTPException(429, "The maximum number of active provider jobs has been reached.")

    global_raw = os.getenv("AI_GLOBAL_DAILY_BUDGET_USD", "").strip()
    if global_raw:
        try:
            global_budget = Decimal(global_raw)
        except Exception:
            raise HTTPException(503, "AI_GLOBAL_DAILY_BUDGET_USD must be a decimal amount.")
        global_spent = db.query(func.coalesce(func.sum(ProviderJobRecord.estimated_cost), 0)).filter(
            ProviderJobRecord.created_at >= cutoff,
            ProviderJobRecord.cost_approved_at.isnot(None),
        ).scalar() or Decimal("0")
        if global_budget <= 0 or Decimal(str(global_spent)) + amount > global_budget:
            raise HTTPException(429, "The configured global generation budget has been reached.")



def _ensure_media_storage(capability: Capability) -> None:
    if capability not in {Capability.INSTRUMENTAL, Capability.FULL_SONG, Capability.TEXT_TO_VIDEO, Capability.SPEECH, Capability.TRANSCRIPTION}:
        return
    raw_quota = os.getenv("MAX_USER_STORAGE_BYTES", "").strip()
    if not raw_quota:
        raise HTTPException(503, "MAX_USER_STORAGE_BYTES must be configured before media generation is enabled.")
    try:
        if int(raw_quota) <= 0:
            raise ValueError
        storage = S3MediaStorage()
        storage.assert_ready()
    except Exception:
        raise HTTPException(503, "Private media storage is not configured or reachable; no provider job was submitted.")



def _storage_reservation(capability: Capability, payload: dict[str, Any]) -> int:
    if capability in {Capability.INSTRUMENTAL, Capability.FULL_SONG}:
        if capability == Capability.INSTRUMENTAL:
            duration_ms = int(payload.get("music_length_ms", 0))
        else:
            plan = payload.get("composition_plan") or {}
            duration_ms = sum(int(chunk.get("duration_ms", 0)) for chunk in plan.get("chunks", []))
        if duration_ms <= 0:
            raise HTTPException(422, "A valid output duration is required for storage reservation.")
        return min(500 * 1024 * 1024, 2 * 1024 * 1024 + duration_ms * 64)
    if capability == Capability.TRANSCRIPTION:
        duration = payload.get("duration_seconds")
        if not isinstance(duration, (int, float)) or not 0.1 <= float(duration) <= 54000:
            raise HTTPException(422, "A source duration estimate between 0.1 seconds and 15 hours is required.")
        return min(20 * 1024 * 1024, 1024 * 1024 + int(float(duration) * 2048))
    if capability == Capability.SPEECH:
        text = str(payload.get("text") or "")
        if not text:
            raise HTTPException(422, "Speech text is required for storage reservation.")
        return min(100 * 1024 * 1024, 1024 * 1024 + len(text) * 4096)
    if capability == Capability.TEXT_TO_VIDEO:
        duration = int(payload.get("duration", 0))
        resolution = str(payload.get("resolution", "720p")).lower()
        bytes_per_second = {"480p": 1_000_000, "720p": 2_000_000, "1080p": 3_000_000, "2k": 5_000_000}.get(resolution)
        if duration <= 0 or bytes_per_second is None:
            raise HTTPException(422, "A supported video duration and resolution are required for storage reservation.")
        return min(500 * 1024 * 1024, 2 * 1024 * 1024 + duration * bytes_per_second)
    return 0


def _check_storage_quota(owner_id: uuid.UUID, reservation: int, db: Session) -> None:
    if reservation <= 0:
        return
    try:
        quota = int(os.getenv("MAX_USER_STORAGE_BYTES", "0"))
    except Exception:
        quota = 0
    if quota <= 0:
        raise HTTPException(503, "MAX_USER_STORAGE_BYTES must be configured before media generation is enabled.")
    used = db.query(func.coalesce(func.sum(Asset.size_bytes), 0)).filter(
        Asset.owner_id == owner_id,
        Asset.status.in_(["READY", "PENDING_UPLOAD"]),
    ).scalar() or 0
    active_jobs = db.query(ProviderJobRecord).filter(
        ProviderJobRecord.owner_id == owner_id,
        ProviderJobRecord.state.in_(["QUEUED", "VALIDATING", "RUNNING", "POST_PROCESSING"]),
    ).all()
    reserved = sum(int((item.result_json or {}).get("storage_reservation_bytes", 0)) for item in active_jobs)
    if int(used) + reserved + reservation > quota:
        raise HTTPException(413, "This generation exceeds the configured user media storage quota.")


def _safe_result(row: ProviderJobRecord) -> dict[str, Any]:
    result = dict(row.result_json or {})
    result.pop("storage_key", None)
    result.pop("storage_reservation_bytes", None)
    return {
        "id": str(row.id),
        "project_id": str(row.project_id) if row.project_id else None,
        "provider": row.provider,
        "capability": row.capability,
        "state": row.state,
        "progress": float(row.progress) if row.progress is not None else None,
        "estimated_cost_usd": str(row.estimated_cost) if row.estimated_cost is not None else None,
        "actual_cost_usd": str(row.actual_cost) if row.actual_cost is not None else None,
        "provider_job_id": row.provider_job_id,
        "result_asset_id": str(row.result_asset_id) if row.result_asset_id else None,
        "result": result,
        "error_code": row.error_code,
        "error_message": row.error_message,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


@router.post("/estimate")
async def estimate_job(body: JobEstimateRequest, request: Request, user: User = Depends(get_current_user),
                       db: Session = Depends(get_auth_db)):
    _rate_limit(request, "provider-job-estimate", limit=30, window=3600)
    capability, amount, details = await _estimate(body, user, db)
    return {
        "provider": body.provider,
        "capability": capability.value,
        "estimated_cost_usd": str(amount),
        "currency": "USD",
        "details": details,
        "requires_explicit_confirmation": True,
    }


@router.post("")
async def create_job(body: JobCreateRequest, request: Request,
                     user: User = Depends(get_current_user), db: Session = Depends(get_auth_db)):
    require_csrf(request)
    _rate_limit(request, "provider-job-create", limit=10, window=3600)
    if not body.confirm_cost:
        raise HTTPException(400, "Explicit cost confirmation is required.")
    project = _owned_project(body.project_id, user, db)
    capability, amount, details = await _estimate(body, user, db)
    confirmed = body.confirmed_cost_usd.quantize(Decimal("0.0001"))
    if confirmed != amount:
        raise HTTPException(409, "The confirmed estimate differs from the current server estimate. Request a new estimate.")
    _ensure_media_storage(capability)
    storage_reservation = _storage_reservation(capability, body.payload)
    _lock_submission_budget(user.id, db)

    # The idempotency lookup must happen after the submission lock. Otherwise
    # two simultaneous requests can both miss the same key before either
    # commits, causing a uniqueness failure instead of returning one job.
    if body.idempotency_key:
        existing = db.query(ProviderJobRecord).filter(
            ProviderJobRecord.owner_id == user.id,
            ProviderJobRecord.idempotency_key == body.idempotency_key,
        ).first()
        if existing:
            if (
                existing.project_id != project.id
                or existing.provider != body.provider
                or existing.capability != capability.value
                or existing.request_json != body.payload
            ):
                raise HTTPException(409, "Idempotency key was already used for a different request.")
            return _safe_result(existing)

    _check_storage_quota(user.id, storage_reservation, db)
    _check_budget(user.id, amount, db)
    job = ProviderJobRecord(
        owner_id=user.id,
        project_id=project.id,
        provider=body.provider,
        capability=capability.value,
        state="QUEUED",
        idempotency_key=body.idempotency_key or str(uuid.uuid4()),
        request_json=body.payload,
        estimated_cost=amount,
        cost_approved_at=datetime.now(timezone.utc),
        result_json={"cost_estimate": details, "storage_reservation_bytes": storage_reservation},
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    try:
        enqueue_provider_job(str(job.id))
    except Exception:
        job.state = "FAILED"
        job.error_code = "queue_unavailable"
        job.error_message = "Background job queue is unavailable; no provider request was submitted."
        db.commit()
        raise HTTPException(503, f"Job was recorded but not queued. Job ID: {job.id}")
    return _safe_result(job)


@router.get("")
def list_jobs(user: User = Depends(get_current_user), db: Session = Depends(get_auth_db)):
    rows = db.query(ProviderJobRecord).filter(
        ProviderJobRecord.owner_id == user.id
    ).order_by(ProviderJobRecord.created_at.desc()).limit(100).all()
    return {"jobs": [_safe_result(row) for row in rows]}


@router.get("/{job_id}")
def get_job(job_id: str, user: User = Depends(get_current_user),
            db: Session = Depends(get_auth_db)):
    try:
        parsed_id = uuid.UUID(job_id)
    except ValueError:
        raise HTTPException(404, "Job not found.")
    row = db.query(ProviderJobRecord).filter(
        ProviderJobRecord.id == parsed_id, ProviderJobRecord.owner_id == user.id
    ).first()
    if row is None:
        raise HTTPException(404, "Job not found.")
    return _safe_result(row)


@router.post("/{job_id}/cancel")
def cancel_job(job_id: str, request: Request, user: User = Depends(get_current_user),
               db: Session = Depends(get_auth_db)):
    require_csrf(request)
    try:
        parsed_id = uuid.UUID(job_id)
    except ValueError:
        raise HTTPException(404, "Job not found.")
    row = db.query(ProviderJobRecord).filter(
        ProviderJobRecord.id == parsed_id, ProviderJobRecord.owner_id == user.id
    ).with_for_update().first()
    if row is None:
        raise HTTPException(404, "Job not found.")
    if row.state in TERMINAL_STATES:
        return _safe_result(row)
    if row.state == "VALIDATING":
        raise HTTPException(409, "The worker is validating the request. Cancellation is available before submission or for supported running tasks.")
    if row.state == "RUNNING" and row.provider != "runway":
        raise HTTPException(409, "This provider call cannot be interrupted after submission.")
    row.state = "CANCELLED"
    row.error_code = "cancelled_by_user"
    row.error_message = "Cancellation requested by the project owner."
    db.commit()
    return _safe_result(row)
