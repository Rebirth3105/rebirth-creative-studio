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
from assets import CONSENT_PURPOSE, TRANSCRIPTION_PURPOSE, require_external_media_consent
from providers import Capability, JobState as AdapterJobState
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
    if capability not in {Capability.AUDIO_TO_VIDEO, Capability.TRANSCRIPTION}:
        return await adapter.submit(capability, payload)
    purpose = TRANSCRIPTION_PURPOSE if capability == Capability.TRANSCRIPTION else CONSENT_PURPOSE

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
        try:
            source_id = uuid.UUID(str((job.request_json or {}).get("source_asset_id", "")))
        except ValueError as exc:
            raise ExternalMediaConsentError("Audio-to-video job has no valid persisted source asset.") from exc
        owner = session.get(User, job.owner_id)
        asset = session.query(Asset).filter(
            Asset.id == source_id,
            Asset.owner_id == job.owner_id,
            Asset.project_id == job.project_id,
        ).first()
        if owner is None or asset is None:
            raise ExternalMediaConsentError("The audio source is not owned by this account and project.")
        try:
            require_external_media_consent(
                session, owner, asset, job.provider, purpose, lock=True,
            )
        except HTTPException as exc:
            raise ExternalMediaConsentError(str(exc.detail)) from exc
        try:
            submitted = await adapter.submit(capability, payload)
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
    if _is_cancelled(factory, job_id):
        return "CANCELLED"
    submitted = await _submit_with_consent_lock(job_id, adapter, capability, payload, factory)
    if submitted is None:
        return "CANCELLED"
    provider_job_id = submitted.provider_job_id
    _record_usage(factory, job_id, dict(submitted.result or {}))
    state = submitted.state
    initial_changes: dict[str, Any] = {"provider_job_id": provider_job_id, "state": state.value}
    if submitted.progress is not None and 0 <= submitted.progress <= 100:
        initial_changes["progress"] = Decimal(str(submitted.progress))
    if submitted.result:
        initial_changes["result_json"] = dict(submitted.result)
    _update_job(factory, job_id, **initial_changes)

    if state == AdapterJobState.COMPLETED:
        _complete_job(factory, job_id, dict(submitted.result or {}), provider_job_id)
        return "COMPLETED"
    if state in {AdapterJobState.FAILED, AdapterJobState.CANCELLED}:
        terminal = state.value
        _update_job(factory, job_id, state=terminal, provider_job_id=provider_job_id,
                    error_code="provider_job_failed" if terminal == "FAILED" else None,
                    error_message="The provider reported that this job did not complete." if terminal == "FAILED" else None)
        return terminal

    delay = 5.0
    elapsed = 0.0
    while elapsed < 2 * 60 * 60:
        if _is_cancelled(factory, job_id):
            await adapter.cancel(provider_job_id)
            return "CANCELLED"

        await asyncio.sleep(delay + random.uniform(0, min(2.0, delay * 0.2)))
        elapsed += delay
        current = await adapter.get_job(provider_job_id, payload)
        if _is_cancelled(factory, job_id):
            result = dict(current.result or {})
            storage_key = result.get("storage_key")
            if storage_key:
                try:
                    S3MediaStorage().delete(storage_key)
                except Exception:
                    pass
            await adapter.cancel(provider_job_id)
            return "CANCELLED"

        changes: dict[str, Any] = {
            "provider_job_id": provider_job_id,
            "state": current.state.value,
        }
        if current.progress is not None and 0 <= current.progress <= 100:
            changes["progress"] = Decimal(str(current.progress))
        if current.state == AdapterJobState.COMPLETED:
            _complete_job(factory, job_id, dict(current.result or {}), provider_job_id)
            return "COMPLETED"
        if current.state in {AdapterJobState.FAILED, AdapterJobState.CANCELLED}:
            if current.state == AdapterJobState.FAILED:
                changes.update(error_code="provider_job_failed",
                               error_message="The provider reported that this job did not complete.")
            _update_job(factory, job_id, **changes)
            return current.state.value
        _update_job(factory, job_id, **changes)
        delay = min(30.0, delay * 1.5)

    await adapter.cancel(provider_job_id)
    _update_job(factory, job_id, state="FAILED", error_code="provider_timeout",
                error_message="The provider job exceeded the two-hour execution limit.")
    return "FAILED"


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
        if capability == Capability.TRANSCRIPTION:
            try:
                source_id = uuid.UUID(str(payload.get("source_asset_id") or ""))
            except ValueError:
                row.state = "FAILED"
                row.error_code = "source_asset_required"
                row.error_message = "A valid private source audio asset is required."
                session.commit()
                return row.state
            source = session.query(Asset).filter(
                Asset.id == source_id, Asset.owner_id == row.owner_id,
                Asset.project_id == row.project_id, Asset.status == "READY",
            ).first()
            if source is None or source.kind not in {"source_audio", "recording", "mix", "vocal", "instrumental", "stem"}:
                row.state = "FAILED"
                row.error_code = "source_asset_not_found"
                row.error_message = "The source audio asset is not available in this project."
                session.commit()
                return row.state
            payload["_source_storage_key"] = source.storage_key
            payload["_source_audio_mime"] = source.mime_type
            payload["_source_audio_filename"] = str((source.metadata_json or {}).get("file_name") or "source-audio")

    if capability == Capability.TRANSCRIPTION:
        try:
            from storage import S3MediaStorage
            source_bytes = S3MediaStorage().get_object_bytes(
                payload.pop("_source_storage_key"), max_bytes=500 * 1024 * 1024
            )
            payload["_source_audio_bytes"] = source_bytes
        except Exception:
            _update_job(factory, parsed_id, state="FAILED", error_code="source_asset_unavailable",
                        error_message="The verified private source audio could not be read for transcription.")
            return "FAILED"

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
