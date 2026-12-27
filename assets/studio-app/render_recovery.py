"""Best-effort recovery for durable FFmpeg jobs after web/worker restarts.

Only old render records are inspected. Active RQ jobs are never duplicated.
Recovery uses a distinct RQ ID and the same database job ID, so the worker
revalidates ownership and source assets before doing any work.
"""
from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Any

from database import build_engine, session_factory
from models import ProviderJob as ProviderJobRecord
from queueing import QUEUE_NAME, require_redis_url

logger = logging.getLogger("rebirth.render_recovery")
QUEUED_STALE_AFTER = timedelta(minutes=15)
RUNNING_STALE_AFTER = timedelta(hours=2, minutes=15)
ACTIVE_RQ_STATES = {"queued", "started", "deferred", "scheduled"}


def _status(job: Any) -> str | None:
    if job is None:
        return None
    value = job.get_status(refresh=True)
    return str(getattr(value, "value", value)).lower().split(".")[-1]


def reconcile_stale_render_jobs(
    *,
    engine: Any = None,
    redis_url: str | None = None,
    now: datetime | None = None,
) -> dict[str, int]:
    """Re-enqueue stale/missing render jobs; safe to call on every app startup."""
    from redis import Redis
    from rq import Queue, Retry
    from worker import render_job_failure_callback

    current = now or datetime.now(timezone.utc)
    db_engine = engine or build_engine()
    factory = session_factory(db_engine)
    connection = Redis.from_url(
        require_redis_url(redis_url),
        socket_connect_timeout=5,
        socket_timeout=10,
        health_check_interval=30,
    )
    queue = Queue(QUEUE_NAME, connection=connection)
    counts = {"examined": 0, "requeued": 0, "active": 0, "too_recent": 0, "errors": 0}

    with factory() as session:
        candidates = session.query(ProviderJobRecord).filter(
            ProviderJobRecord.provider == "ffmpeg",
            ProviderJobRecord.capability == "video_render",
            ProviderJobRecord.state.in_(("QUEUED", "RUNNING", "VALIDATING")),
        ).order_by(ProviderJobRecord.updated_at.asc()).limit(200).all()
        candidate_ids = [row.id for row in candidates]

    for job_id in candidate_ids:
        counts["examined"] += 1
        try:
            with factory() as session:
                row = session.query(ProviderJobRecord).filter(
                    ProviderJobRecord.id == job_id
                ).with_for_update().first()
                if row is None or row.state not in {"QUEUED", "RUNNING", "VALIDATING"}:
                    continue
                updated = row.updated_at
                if updated.tzinfo is None:
                    updated = updated.replace(tzinfo=timezone.utc)
                age = current - updated
                stale_after = QUEUED_STALE_AFTER if row.state == "QUEUED" else RUNNING_STALE_AFTER

                # Check the original ID and every previously issued recovery ID.
                # Otherwise a second restart can miss a live recovery job and
                # enqueue another copy of the same durable render.
                original_id = f"rebirth-render-{row.id}"
                result_data = dict(row.result_json or {})
                try:
                    recovery_count = max(0, int(result_data.get("render_recovery_count", 0)))
                except (TypeError, ValueError):
                    recovery_count = 0
                known_ids = [original_id] + [
                    f"{original_id}-recovery-{number}"
                    for number in range(1, recovery_count + 1)
                ]
                active_job_found = False
                for rq_id in known_ids:
                    status = _status(queue.fetch_job(rq_id))
                    if status not in ACTIVE_RQ_STATES:
                        continue
                    # A started task may be orphaned only after the worker's
                    # hard timeout plus grace, regardless of its DB state label.
                    orphaned_started = (
                        status == "started" and age >= RUNNING_STALE_AFTER
                    )
                    if not orphaned_started:
                        active_job_found = True
                        break
                if active_job_found:
                    counts["active"] += 1
                    continue

                if age < stale_after:
                    counts["too_recent"] += 1
                    continue

                # Use monotonically increasing recovery IDs; never overwrite a
                # possibly retained failed/finished RQ job record.
                recovery_number = recovery_count + 1
                recovery_rq_id = f"{original_id}-recovery-{recovery_number}"
                queue.enqueue(
                    "worker.process_render_job",
                    str(row.id),
                    job_id=recovery_rq_id,
                    job_timeout=2 * 60 * 60,
                    result_ttl=24 * 60 * 60,
                    failure_ttl=7 * 24 * 60 * 60,
                    retry=Retry(max=2, interval=[30, 120]),
                    on_failure=render_job_failure_callback,
                )
                result_data["render_recovery_count"] = recovery_number
                result_data["last_render_recovery_at"] = current.isoformat()
                row.result_json = result_data
                row.state = "QUEUED"
                row.error_code = "ffmpeg_render_recovered"
                row.error_message = "The render was recovered after its worker stopped unexpectedly and has been queued again."
                session.commit()
                counts["requeued"] += 1
        except Exception:
            counts["errors"] += 1
            logger.exception("Could not reconcile durable render job %s", job_id)
    try:
        connection.close()
    except Exception:
        pass
    return counts


def reconcile_on_startup() -> None:
    """Skip cleanly when cloud DB/Redis are not configured (e.g. local lyrics mode)."""
    if not os.getenv("DATABASE_URL") or not os.getenv("REDIS_URL"):
        return
    try:
        counts = reconcile_stale_render_jobs()
        logger.info("Durable render recovery completed: %s", counts)
    except Exception:
        logger.exception("Durable render recovery could not run; normal startup continues.")
