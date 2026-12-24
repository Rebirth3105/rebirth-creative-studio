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

from database import build_engine, session_factory
from models import ProviderJob as ProviderJobRecord
from providers import Capability, ProviderRegistry, JobState as AdapterJobState


_ENGINE = None


def _get_worker_engine():
    global _ENGINE
    if _ENGINE is None:
        _ENGINE = build_engine()
    return _ENGINE


def _update_job(factory: Any, job_id: uuid.UUID, **changes: Any) -> bool:
    with factory() as session:
        row = session.get(ProviderJobRecord, job_id)
        if row is None or row.state in {"CANCELLED", "COMPLETED"}:
            return False
        for key, value in changes.items():
            setattr(row, key, value)
        session.commit()
        return True


def _is_cancelled(factory: Any, job_id: uuid.UUID) -> bool:
    with factory() as session:
        row = session.get(ProviderJobRecord, job_id)
        return row is None or row.state == "CANCELLED"


async def _run_adapter(job_id: uuid.UUID, adapter: Any, capability: Capability,
                       payload: dict[str, Any], factory: Any) -> str:
    submitted = await adapter.submit(capability, payload)
    provider_job_id = submitted.provider_job_id
    state = submitted.state
    initial_changes: dict[str, Any] = {"provider_job_id": provider_job_id, "state": state.value}
    if submitted.progress is not None and 0 <= submitted.progress <= 100:
        initial_changes["progress"] = Decimal(str(submitted.progress))
    _update_job(factory, job_id, **initial_changes)

    if state == AdapterJobState.COMPLETED:
        _update_job(factory, job_id, state="COMPLETED", progress=Decimal("100"),
                    provider_job_id=provider_job_id, result_json=dict(submitted.result or {}),
                    error_code=None, error_message=None)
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
        current = await adapter.get_job(provider_job_id)

        changes: dict[str, Any] = {
            "provider_job_id": provider_job_id,
            "state": current.state.value,
        }
        if current.progress is not None and 0 <= current.progress <= 100:
            changes["progress"] = Decimal(str(current.progress))
        if current.state == AdapterJobState.COMPLETED:
            changes.update(progress=Decimal("100"), result_json=dict(current.result or {}),
                           error_code=None, error_message=None)
            _update_job(factory, job_id, **changes)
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
        payload = dict(row.request_json or {})

    registry = ProviderRegistry()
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
    except Exception:
        _update_job(factory, parsed_id, state="FAILED", error_code="provider_request_failed",
                    error_message="The provider request failed. Check server diagnostics without exposing credentials.")
        return "FAILED"
