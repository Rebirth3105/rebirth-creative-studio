"""RQ worker entrypoint for durable provider jobs.

No adapter is registered by default. Jobs fail explicitly until a real provider
adapter is installed and its capability/credentials are verified.
"""
from __future__ import annotations

import asyncio
import random
import uuid
import os
import time
import hashlib
import json
import subprocess
import tempfile
from pathlib import Path
from decimal import Decimal
from typing import Any

from fastapi import HTTPException

from database import build_engine, session_factory
from models import Asset, LyricsRevision, ProviderJob as ProviderJobRecord, UsageRecord, User
from assets import CONSENT_PURPOSE, IMAGE_CONSENT_PURPOSE, create_provider_source_url, require_external_media_consent
from providers import Capability, JobState as AdapterJobState
from queueing import enqueue_provider_poll
from provider_adapters import build_provider_registry
from storage import S3MediaStorage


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




def render_job_failure_callback(job: Any, connection: Any, exc_type: Any,
                                exc_value: Any, traceback: Any) -> None:
    """Mark a render terminally failed only after RQ exhausts bounded retries."""
    try:
        parsed_id = uuid.UUID(str(job.args[0]))
        factory = session_factory(_get_worker_engine())
        _update_job(
            factory, parsed_id,
            state="FAILED",
            error_code="ffmpeg_render_retries_exhausted",
            error_message="The render worker exhausted its automatic retry attempts. Check worker diagnostics and retry the render.",
        )
    except Exception:
        # RQ retains the failed job and traceback in its failure registry.
        # Never let a secondary database error hide the original failure.
        return


def _run_render_command(command: list[str], job_id: uuid.UUID, factory: Any,
                        stderr_path: Path, timeout_seconds: int = 600) -> None:
    """Run FFmpeg while checking durable cancellation and enforcing a deadline."""
    started = time.monotonic()
    with stderr_path.open("wb") as stderr_file:
        process = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=stderr_file,
        )
        while process.poll() is None:
            if _is_cancelled(factory, job_id):
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
                raise RuntimeError("cancelled")
            if time.monotonic() - started > timeout_seconds:
                process.kill()
                process.wait()
                raise TimeoutError("FFmpeg processing exceeded its time limit.")
            time.sleep(1)
        if process.returncode:
            tail = stderr_path.read_bytes()[-1200:].decode("utf-8", errors="replace")
            raise RuntimeError("FFmpeg could not process the selected source media: " + tail)


def process_render_job(job_id: str) -> str:
    """Render verified project video assets in the background and persist an MP4."""
    parsed_id = uuid.UUID(str(job_id))
    engine = _get_worker_engine()
    factory = session_factory(engine)
    with factory() as session:
        row = session.query(ProviderJobRecord).filter(
            ProviderJobRecord.id == parsed_id
        ).with_for_update().first()
        if row is None:
            raise ValueError("Render job record does not exist.")
        if row.state in {"CANCELLED", "COMPLETED", "FAILED"}:
            return row.state
        if row.provider != "ffmpeg" or row.capability != "video_render":
            row.state = "FAILED"
            row.error_code = "invalid_render_job"
            row.error_message = "The queued task is not a valid FFmpeg render job."
            session.commit()
            return "FAILED"
        try:
            source_ids = [uuid.UUID(value) for value in (row.request_json or {}).get("asset_ids", [])]
        except (TypeError, ValueError):
            source_ids = []
        if not 1 <= len(source_ids) <= 12:
            row.state = "FAILED"
            row.error_code = "invalid_render_sources"
            row.error_message = "The render job must contain between one and twelve verified source clips."
            session.commit()
            return "FAILED"
        source_rows = session.query(Asset).filter(
            Asset.id.in_(source_ids),
            Asset.owner_id == row.owner_id,
            Asset.project_id == row.project_id,
            Asset.status == "READY",
        ).all()
        by_id = {asset.id: asset for asset in source_rows}
        if len(by_id) != len(source_ids):
            row.state = "FAILED"
            row.error_code = "render_source_unavailable"
            row.error_message = "One or more verified source clips are no longer available."
            session.commit()
            return "FAILED"
        sources = [{
            "id": str(by_id[item].id),
            "kind": by_id[item].kind,
            "storage_key": by_id[item].storage_key,
            "mime_type": by_id[item].mime_type,
            "size_bytes": int(by_id[item].size_bytes),
        } for item in source_ids]
        if any(item["kind"] not in {"source_video", "generated_video", "render"}
               or item["mime_type"] not in {"video/mp4", "video/quicktime", "video/webm"}
               or item["size_bytes"] <= 0 or item["size_bytes"] > 250 * 1024 * 1024
               for item in sources) or sum(item["size_bytes"] for item in sources) > 500 * 1024 * 1024:
            row.state = "FAILED"
            row.error_code = "render_source_invalid"
            row.error_message = "Render sources exceed the supported type or size limits."
            session.commit()
            return "FAILED"
        owner_id = str(row.owner_id)
        project_id = str(row.project_id)
        row.state = "RUNNING"
        row.progress = Decimal("1")
        row.error_code = None
        row.error_message = None
        session.commit()

    storage = None
    temporary_key = None
    try:
        storage = S3MediaStorage()
        storage.assert_ready()
        with tempfile.TemporaryDirectory(prefix="rebirth-render-") as temp_dir:
            root = Path(temp_dir)
            normalized: list[Path] = []
            total_source_duration = 0.0
            for index, source in enumerate(sources):
                if _is_cancelled(factory, parsed_id):
                    return "CANCELLED"
                extension = {"video/mp4": ".mp4", "video/quicktime": ".mov", "video/webm": ".webm"}[source["mime_type"]]
                input_path = root / f"source-{index:02d}{extension}"
                storage._validate_key(source["storage_key"])
                response = storage.client.get_object(Bucket=storage.config.bucket, Key=source["storage_key"])
                body = response["Body"]
                total = 0
                try:
                    with input_path.open("wb") as output_file:
                        while True:
                            chunk = body.read(1024 * 1024)
                            if not chunk:
                                break
                            total += len(chunk)
                            if total > source["size_bytes"] or total > 250 * 1024 * 1024:
                                raise RuntimeError("Source media exceeded its verified size.")
                            output_file.write(chunk)
                finally:
                    body.close()
                if total != source["size_bytes"]:
                    raise RuntimeError("A source media object was incomplete.")
                probe = subprocess.run(
                    ["ffprobe", "-v", "error", "-show_entries",
                     "format=duration:stream=codec_type,width,height", "-of", "json", str(input_path)],
                    capture_output=True, text=True, timeout=30,
                )
                if probe.returncode:
                    raise RuntimeError("A source clip does not contain readable video metadata.")
                probe_data = json.loads(probe.stdout)
                source_streams = probe_data.get("streams", [])
                video_streams = [item for item in source_streams if item.get("codec_type") == "video"]
                if not video_streams:
                    raise RuntimeError("A source clip does not contain a readable video stream.")
                source_duration = float((probe_data.get("format") or {}).get("duration", 0))
                if source_duration < 1 or source_duration > 600:
                    raise RuntimeError("Each source clip must have a duration between 1 second and 10 minutes.")
                if any(int(item.get("width", 0)) > 3840 or int(item.get("height", 0)) > 2160
                       or int(item.get("width", 0)) <= 0 or int(item.get("height", 0)) <= 0
                       for item in video_streams):
                    raise RuntimeError("Source clips must not exceed 4K resolution.")
                total_source_duration += source_duration
                if total_source_duration > 1800:
                    raise RuntimeError("The combined source duration must not exceed 30 minutes.")
                has_audio = any(item.get("codec_type") == "audio" for item in source_streams)
                normalized_path = root / f"normalized-{index:02d}.mp4"
                common = [
                    "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-filter_threads", "2", "-y",
                    "-i", str(input_path),
                ]
                if not has_audio:
                    common.extend(["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000"])
                common.extend([
                    "-map", "0:v:0", "-map", "0:a:0" if has_audio else "1:a:0",
                    "-vf", "scale=1280:720:force_original_aspect_ratio=decrease,pad=1280:720:(ow-iw)/2:(oh-ih)/2,fps=30,format=yuv420p",
                    "-c:v", "libx264", "-preset", "veryfast", "-threads", "2", "-crf", "23",
                    "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2",
                ])
                if has_audio:
                    common.extend(["-af", "apad"])
                common.extend(["-shortest", "-movflags", "+faststart", str(normalized_path)])
                _run_render_command(common, parsed_id, factory, root / f"normalize-{index:02d}.log")
                normalized.append(normalized_path)
                _update_job(factory, parsed_id, state="RUNNING",
                            progress=Decimal(str(5 + (index + 1) * 65 / len(sources))))
            if _is_cancelled(factory, parsed_id):
                return "CANCELLED"
            _update_job(factory, parsed_id, state="RUNNING", progress=Decimal("75"))
            listing = root / "concat.txt"
            listing.write_text(
                "".join("file '" + item.as_posix().replace("'", "'\\''") + "'\n" for item in normalized),
                encoding="utf-8",
            )
            output_path = root / "rebirth-export.mp4"
            _run_render_command([
                "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
                "-f", "concat", "-safe", "0", "-i", str(listing),
                "-c", "copy", "-movflags", "+faststart", str(output_path),
            ], parsed_id, factory, root / "concat.log")
            if _is_cancelled(factory, parsed_id):
                return "CANCELLED"
            probe = subprocess.run(
                ["ffprobe", "-v", "error", "-show_entries", "format=duration,size:stream=codec_type,codec_name",
                 "-of", "json", str(output_path)],
                capture_output=True, text=True, timeout=30,
            )
            if probe.returncode:
                raise RuntimeError("The rendered MP4 could not be inspected.")
            metadata = json.loads(probe.stdout)
            streams = metadata.get("streams", [])
            video_streams = [item for item in streams if item.get("codec_type") == "video"]
            duration = float((metadata.get("format") or {}).get("duration", 0))
            size_bytes = output_path.stat().st_size
            duration_tolerance = max(1.0, total_source_duration * 0.02)
            if (not video_streams or duration <= 0
                    or abs(duration - total_source_duration) > duration_tolerance
                    or size_bytes <= 0 or size_bytes > 500 * 1024 * 1024):
                raise RuntimeError("The MP4 output failed stream, duration or 500 MiB size validation.")
            _update_job(factory, parsed_id, state="RUNNING", progress=Decimal("95"))
            digest = hashlib.sha256()
            with output_path.open("rb") as rendered:
                for chunk in iter(lambda: rendered.read(1024 * 1024), b""):
                    digest.update(chunk)
            with output_path.open("rb") as rendered:
                stored = storage.put_fileobj(
                    owner_id, project_id, "render", "video/mp4",
                    rendered, size_bytes, digest.hexdigest(),
                )
            temporary_key = stored["storage_key"]
            with factory() as session:
                row = session.query(ProviderJobRecord).filter(
                    ProviderJobRecord.id == parsed_id
                ).with_for_update().first()
                if row is None or row.state == "CANCELLED":
                    storage.delete(temporary_key)
                    return "CANCELLED"
                asset = Asset(
                    owner_id=row.owner_id,
                    project_id=row.project_id,
                    kind="render",
                    storage_key=stored["storage_key"],
                    mime_type="video/mp4",
                    size_bytes=stored["size_bytes"],
                    sha256=stored["sha256"],
                    metadata_json={
                        "renderer": "ffmpeg",
                        "job_id": str(row.id),
                        "duration_seconds": duration,
                        "video_codec": video_streams[0].get("codec_name"),
                        "source_asset_ids": [item["id"] for item in sources],
                    },
                )
                session.add(asset)
                session.flush()
                row.result_asset_id = asset.id
                row.result_json = {
                    "duration_seconds": duration,
                    "size_bytes": size_bytes,
                    "mime_type": "video/mp4",
                    "source_count": len(sources),
                    "video_codec": video_streams[0].get("codec_name"),
                }
                row.state = "COMPLETED"
                row.progress = Decimal("100")
                row.error_code = None
                row.error_message = None
                session.commit()
        return "COMPLETED"
    except Exception as exc:
        if temporary_key and storage is not None:
            try:
                storage.delete(temporary_key)
            except Exception:
                pass
        if str(exc) == "cancelled" or _is_cancelled(factory, parsed_id):
            return "CANCELLED"
        # Keep the durable record retryable. RQ schedules two bounded retries;
        # its final-failure callback moves the record to FAILED. The output
        # object is removed above before retrying, so attempts cannot leak assets.
        with factory() as session:
            row = session.query(ProviderJobRecord).filter(
                ProviderJobRecord.id == parsed_id
            ).with_for_update().first()
            if row is not None and row.state not in {"CANCELLED", "COMPLETED", "FAILED"}:
                result_data = dict(row.result_json or {})
                result_data["render_retry_count"] = int(result_data.get("render_retry_count", 0)) + 1
                row.result_json = result_data
                row.state = "QUEUED"
                row.error_code = "ffmpeg_render_retrying"
                row.error_message = "A temporary render failure occurred. The worker will retry automatically."
                session.commit()
        raise


