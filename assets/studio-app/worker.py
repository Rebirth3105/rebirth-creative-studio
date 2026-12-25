"""RQ worker entrypoint for durable provider jobs.

No adapter is registered by default. Jobs fail explicitly until a real provider
adapter is installed and its capability/credentials are verified.
"""
from __future__ import annotations

import asyncio
import random
import uuid
from decimal import Decimal
from typing import Any

from fastapi import HTTPException

from database import build_engine, session_factory
from models import Asset, LyricsRevision, ProviderJob as ProviderJobRecord, UsageRecord, User
from assets import CONSENT_PURPOSE, IMAGE_CONSENT_PURPOSE, create_provider_source_url, require_external_media_consent
from providers import Capability, JobState as AdapterJobState
from queueing import enqueue_provider_poll
from provider_adapters import build_provider_registry


_ENGINE = None


class ExternalMediaConsentError(Exception):
    """Raised when authorization is absent or revoked before provider transfer."""



def _get_worker_engine():
    global _ENGINE
    if _ENGINE is None:
        _ENGINE = build_engine()
    return _ENGINE


def _update_job(factory: Any, job_id: uuid.UUID, **changes: Any) -> bool:
    with factory() as session:
        row = session.query(ProviderJobRecord).filter(
            ProviderJobRecord.id == job_id
        ).with_for_update().first()
        if row is None or row.state in {"CANCELLED", "COMPLETED", "FAILED"}:
            return False
        for key, value in changes.items():
            setattr(row, key, value)
        session.commit()
        return True




def _record_usage(factory: Any, job_id: uuid.UUID, provider_result: dict[str, Any] | None) -> None:
    result = dict(provider_result or {})
    with factory() as session:
        row = session.get(ProviderJobRecord, job_id)
        if row is None:
            return
        existing = session.query(UsageRecord).filter(UsageRecord.job_id == job_id).first()
        if existing is not None:
            return
        estimated = result.get("estimated_cost_usd")
        if estimated is None:
            estimated = row.estimated_cost
        actual = result.get("actual_cost_usd")
        session.add(UsageRecord(
            owner_id=row.owner_id,
            job_id=row.id,
            provider=row.provider,
            capability=row.capability,
            units=Decimal(str(result["estimated_credits"])) if result.get("estimated_credits") is not None else None,
            estimated_cost=Decimal(str(estimated)) if estimated is not None else None,
            actual_cost=Decimal(str(actual)) if actual is not None else None,
            currency="USD",
        ))
        session.commit()


def _complete_job(factory: Any, job_id: uuid.UUID, result: dict[str, Any] | None,
                  provider_job_id: str | None = None) -> None:
    result_data = dict(result or {})
    with factory() as session:
        row = session.query(ProviderJobRecord).filter(
            ProviderJobRecord.id == job_id
        ).with_for_update().first()
        if row is None or row.state in {"CANCELLED", "COMPLETED", "FAILED"}:
            return
        storage_key = result_data.get("storage_key")
        if storage_key:
            asset = Asset(
                owner_id=row.owner_id,
                project_id=row.project_id,
                kind=result_data["kind"],
                storage_key=storage_key,
                mime_type=result_data["mime_type"],
                size_bytes=int(result_data["size_bytes"]),
                sha256=result_data["sha256"],
                metadata_json={
                    "provider": result_data.get("provider"),
                    "provider_job_id": provider_job_id,
                    "model": result_data.get("model"),
                    "capability": result_data.get("capability"),
                },
            )
            session.add(asset)
            session.flush()
            row.result_asset_id = asset.id
        lyrics_text = str(result_data.get("lyrics") or "").strip()
        if lyrics_text and row.project_id:
            latest = session.query(LyricsRevision.revision_number).filter(
                LyricsRevision.project_id == row.project_id
            ).order_by(LyricsRevision.revision_number.desc()).first()
            next_revision = (latest[0] if latest else 0) + 1
            session.add(LyricsRevision(
                owner_id=row.owner_id,
                project_id=row.project_id,
                revision_number=next_revision,
                title=str(result_data.get("title") or "Untitled Song"),
                lyrics=lyrics_text,
            ))
        row.provider_job_id = provider_job_id
        row.state = "COMPLETED"
        row.progress = Decimal("100")
        row.result_json = result_data
        row.error_code = None
        row.error_message = None
        session.commit()


def _is_cancelled(factory: Any, job_id: uuid.UUID) -> bool:
    with factory() as session:
        row = session.get(ProviderJobRecord, job_id)
        return row is None or row.state == "CANCELLED"


async def _submit_with_consent_lock(
    job_id: uuid.UUID, adapter: Any, capability: Capability,
    payload: dict[str, Any], factory: Any,
):
    if capability not in {Capability.AUDIO_TO_VIDEO, Capability.IMAGE_TO_VIDEO}:
        return await adapter.submit(capability, payload)

    # Hold the consent row lock only across the provider's initial submission.
    # A concurrent revoke waits for this transaction: if revoke wins first,
    # submission is denied; if submission wins first, revoke applies to future
    # transfers and cannot retroactively recall data already sent.
    with factory() as session:
        job = session.query(ProviderJobRecord).filter(
            ProviderJobRecord.id == job_id
        ).with_for_update().first()
        if job is None or job.state == "CANCELLED":
            return None
        is_image = capability == Capability.IMAGE_TO_VIDEO
        media_label = "image" if is_image else "audio"
        purpose = IMAGE_CONSENT_PURPOSE if is_image else CONSENT_PURPOSE
        try:
            source_id = uuid.UUID(str((job.request_json or {}).get("source_asset_id", "")))
        except ValueError as exc:
            raise ExternalMediaConsentError(f"{media_label.title()}-to-video job has no valid persisted source asset.") from exc
        owner = session.get(User, job.owner_id)
        asset = session.query(Asset).filter(
            Asset.id == source_id,
            Asset.owner_id == job.owner_id,
            Asset.project_id == job.project_id,
        ).first()
        expected_kind = "source_image" if is_image else None
        if owner is None or asset is None or (expected_kind and asset.kind != expected_kind):
            raise ExternalMediaConsentError(f"The {media_label} source is not owned by this account and project or has an invalid media type.")
        try:
            consent = require_external_media_consent(
                session, owner, asset, job.provider, purpose, lock=True,
            )
        except HTTPException as exc:
            raise ExternalMediaConsentError(str(exc.detail)) from exc
        try:
            provider_payload = dict(payload)
            if is_image:
                if asset.mime_type not in {"image/jpeg", "image/png"} or asset.size_bytes > 16 * 1024 * 1024:
                    raise ExternalMediaConsentError("Runway image-to-video requires a verified JPEG or PNG no larger than 16 MiB.")
                # The object remains private. Its expiring HMAC URL is bound to
                # this exact consent record; revocation blocks later HEAD/GETs.
                provider_payload["_source_image_url"] = create_provider_source_url(
                    asset.id, consent.id, expires_seconds=900,
                )
            submitted = await adapter.submit(capability, provider_payload)
            job.provider_job_id = submitted.provider_job_id
            job.state = submitted.state.value
            if submitted.progress is not None and 0 <= submitted.progress <= 100:
                job.progress = Decimal(str(submitted.progress))
            if submitted.result:
                job.result_json = dict(submitted.result)
            session.commit()
            return submitted
        except Exception:
            session.rollback()
            raise


async def _run_adapter(job_id: uuid.UUID, adapter: Any, capability: Capability,
                       payload: dict[str, Any], factory: Any) -> str:
    """Submit once, then hand provider polling to durable delayed RQ jobs."""
    if _is_cancelled(factory, job_id):
        return "CANCELLED"
    submitted = await _submit_with_consent_lock(job_id, adapter, capability, payload, factory)
    if submitted is None:
        return "CANCELLED"
    provider_job_id = submitted.provider_job_id
    _record_usage(factory, job_id, dict(submitted.result or {}))
    state = submitted.state
    changes: dict[str, Any] = {
        "provider_job_id": provider_job_id,
        "state": state.value,
    }
    if submitted.progress is not None and 0 <= submitted.progress <= 100:
        changes["progress"] = Decimal(str(submitted.progress))
    if submitted.result:
        changes["result_json"] = dict(submitted.result)
    if state == AdapterJobState.COMPLETED:
        _complete_job(factory, job_id, dict(submitted.result or {}), provider_job_id)
        return "COMPLETED"
    if state in {AdapterJobState.FAILED, AdapterJobState.CANCELLED}:
        terminal = state.value
        changes.update(
            error_code="provider_job_failed" if terminal == "FAILED" else None,
            error_message="The provider reported that this job did not complete." if terminal == "FAILED" else None,
        )
        _update_job(factory, job_id, **changes)
        return terminal

    # Persist the polling origin and attempt counter before scheduling. The
    # external provider task ID is already stored, so a worker restart never
    # resubmits the paid generation request.
    from datetime import datetime, timezone
    with factory() as session:
        row = session.query(ProviderJobRecord).filter(
            ProviderJobRecord.id == job_id
        ).with_for_update().first()
        if row is None or row.state == "CANCELLED":
            return "CANCELLED"
        result_data = dict(row.result_json or {})
        result_data["provider_poll_started_at"] = datetime.now(timezone.utc).isoformat()
        result_data["provider_poll_attempt"] = 1
        row.provider_job_id = provider_job_id
        row.state = state.value
        row.progress = Decimal(str(submitted.progress)) if submitted.progress is not None and 0 <= submitted.progress <= 100 else row.progress
        row.result_json = result_data
        session.commit()
    try:
        enqueue_provider_poll(str(job_id), attempt=1, delay_seconds=5)
    except Exception:
        _update_job(
            factory, job_id, state="RUNNING",
            error_code="provider_poll_queue_unavailable",
            error_message="Provider accepted the task, but durable status polling could not be scheduled. Operator recovery is required; the task was not resubmitted.",
        )
    return "RUNNING"


def poll_provider_job(job_id: str, attempt: int = 1) -> str:
    """Poll one provider task and schedule the next check without occupying a worker."""
    parsed_id = uuid.UUID(str(job_id))
    engine = _get_worker_engine()
    factory = session_factory(engine)
    with factory() as session:
        row = session.query(ProviderJobRecord).filter(
            ProviderJobRecord.id == parsed_id
        ).first()
        if row is None:
            return "MISSING"
        if row.state in {"COMPLETED", "FAILED", "CANCELLED"}:
            return row.state
        provider_id = row.provider
        provider_job_id = row.provider_job_id
        try:
            capability = Capability(row.capability)
        except ValueError:
            _update_job(factory, parsed_id, state="FAILED",
                        error_code="unsupported_capability",
                        error_message="The requested provider capability is not supported.")
            return "FAILED"
        payload = dict(row.request_json or {})
        poll_data = dict(row.result_json or {})
        started_at = poll_data.get("provider_poll_started_at")
        if not provider_job_id or not isinstance(started_at, str):
            _update_job(factory, parsed_id, state="FAILED",
                        error_code="provider_poll_state_missing",
                        error_message="Provider polling metadata is missing; task was not resubmitted.")
            return "FAILED"

    registry = build_provider_registry()
    adapter = registry.get_adapter(provider_id)
    if adapter is None or capability not in adapter.capabilities:
        _update_job(factory, parsed_id, state="FAILED",
                    error_code="provider_adapter_unavailable",
                    error_message="The provider adapter required to poll this task is unavailable.")
        return "FAILED"
    if _is_cancelled(factory, parsed_id):
        try:
            asyncio.run(adapter.cancel(provider_job_id))
        except Exception:
            pass
        return "CANCELLED"

    try:
        current = asyncio.run(adapter.get_job(provider_job_id, payload))
    except Exception:
        # Retry transient provider/network failures with bounded backoff.
        current = None
    if current is not None:
        changes: dict[str, Any] = {
            "provider_job_id": provider_job_id,
            "state": current.state.value,
            "error_code": None,
            "error_message": None,
        }
        if current.progress is not None and 0 <= current.progress <= 100:
            changes["progress"] = Decimal(str(current.progress))
        if current.state == AdapterJobState.COMPLETED:
            _record_usage(factory, parsed_id, dict(current.result or {}))
            _complete_job(factory, parsed_id, dict(current.result or {}), provider_job_id)
            return "COMPLETED"
        if current.state in {AdapterJobState.FAILED, AdapterJobState.CANCELLED}:
            if current.state == AdapterJobState.FAILED:
                changes.update(error_code="provider_job_failed",
                               error_message="The provider reported that this job did not complete.")
            _update_job(factory, parsed_id, **changes)
            return current.state.value
        _update_job(factory, parsed_id, **changes)

    from datetime import datetime, timezone
    try:
        started = datetime.fromisoformat(started_at.replace("Z", "+00:00"))
        elapsed = (datetime.now(timezone.utc) - started).total_seconds()
    except (TypeError, ValueError):
        elapsed = 2 * 60 * 60 + 1
    if elapsed >= 2 * 60 * 60 or attempt >= 240:
        try:
            asyncio.run(adapter.cancel(provider_job_id))
        except Exception:
            pass
        _update_job(factory, parsed_id, state="FAILED",
                    error_code="provider_timeout",
                    error_message="The provider task exceeded the two-hour execution limit.")
        return "FAILED"

    next_attempt = attempt + 1
    delay = min(60, max(5, int(5 * (1.5 ** min(attempt - 1, 6)))))
    with factory() as session:
        row = session.query(ProviderJobRecord).filter(
            ProviderJobRecord.id == parsed_id
        ).with_for_update().first()
        if row is None or row.state in {"COMPLETED", "FAILED", "CANCELLED"}:
            return row.state if row else "MISSING"
        result_data = dict(row.result_json or {})
        result_data["provider_poll_attempt"] = next_attempt
        row.result_json = result_data
        session.commit()
    try:
        enqueue_provider_poll(str(parsed_id), attempt=next_attempt, delay_seconds=delay)
    except Exception:
        _update_job(factory, parsed_id, state="RUNNING",
                    error_code="provider_poll_queue_unavailable",
                    error_message="The provider task remains active, but its next durable poll could not be scheduled.")
    return "RUNNING"


def process_provider_job(job_id: str) -> str:
    parsed_id = uuid.UUID(str(job_id))
    engine = _get_worker_engine()
    factory = session_factory(engine)

    with factory() as session:
        row = session.get(ProviderJobRecord, parsed_id)
        if row is None:
            raise ValueError("Provider job record does not exist.")
        if row.state in {"CANCELLED", "COMPLETED"}:
            return row.state
        row.state = "VALIDATING"
        session.commit()
        provider_id = row.provider
        try:
            capability = Capability(row.capability)
        except ValueError:
            row.state = "FAILED"
            row.error_code = "unsupported_capability"
            row.error_message = "The requested provider capability is not supported."
            session.commit()
            return row.state
        if row.estimated_cost is None or row.cost_approved_at is None:
            row.state = "FAILED"
            row.error_code = "cost_approval_required"
            row.error_message = "A confirmed cost estimate is required before this provider job can run."
            session.commit()
            return row.state
        payload = dict(row.request_json or {})
        payload["_owner_id"] = str(row.owner_id)
        payload["_project_id"] = str(row.project_id) if row.project_id else None
        payload["_estimated_cost"] = str(row.estimated_cost)

    registry = build_provider_registry()
    adapter = registry.get_adapter(provider_id)
    if adapter is None:
        _update_job(factory, parsed_id, state="FAILED", error_code="provider_adapter_unavailable",
                    error_message="No real adapter is installed for the selected provider.")
        return "FAILED"
    if capability not in adapter.capabilities:
        _update_job(factory, parsed_id, state="FAILED", error_code="capability_unsupported",
                    error_message="The selected provider does not support this capability.")
        return "FAILED"

    capability_status = next(
        (item for item in registry.status() if item["capability"] == capability.value),
        None,
    )
    if not capability_status or capability_status["provider"] != provider_id or capability_status["state"] != "configured_unverified":
        _update_job(factory, parsed_id, state="FAILED", error_code="provider_not_configured",
                    error_message="The selected provider or its server-side credential is not configured.")
        return "FAILED"

    try:
        health = asyncio.run(adapter.health_check())
    except Exception:
        health = None
    if health is None or not health.healthy:
        _update_job(factory, parsed_id, state="FAILED", error_code="provider_health_check_failed",
                    error_message="The selected provider failed its health check.")
        return "FAILED"

    _update_job(factory, parsed_id, state="RUNNING", error_code=None, error_message=None)
    try:
        return asyncio.run(_run_adapter(parsed_id, adapter, capability, payload, factory))
    except ExternalMediaConsentError as exc:
        _update_job(factory, parsed_id, state="FAILED", error_code="external_media_consent_required",
                    error_message=str(exc))
        return "FAILED"
    except Exception:
        _update_job(factory, parsed_id, state="FAILED", error_code="provider_request_failed",
                    error_message="The provider request failed. Check server diagnostics without exposing credentials.")
        return "FAILED"
