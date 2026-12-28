"""Redis/RQ queue primitives. Call only after a durable ProviderJob row is committed."""
from __future__ import annotations

import os
import uuid
from datetime import timedelta
from typing import Any


QUEUE_NAME = "rebirth-provider-jobs"
JOB_TIMEOUT_SECONDS = 2 * 60 * 60


def require_redis_url(redis_url: str | None = None) -> str:
    value = (redis_url or os.getenv("REDIS_URL", "")).strip()
    if not value:
        raise RuntimeError("REDIS_URL is not configured; background generation is unavailable.")
    if not value.startswith(("redis://", "rediss://")):
        raise ValueError("REDIS_URL must use redis:// or rediss://.")
    return value


def make_queue_job_id(job_id: str) -> str:
    try:
        normalized = str(uuid.UUID(str(job_id)))
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValueError("Provider job ID must be a UUID.") from exc
    return f"rebirth-provider-{normalized}"


def get_queue(redis_url: str | None = None) -> Any:
    from redis import Redis
    from rq import Queue

    connection = Redis.from_url(
        require_redis_url(redis_url),
        socket_connect_timeout=5,
        socket_timeout=10,
        health_check_interval=30,
    )
    return Queue(QUEUE_NAME, connection=connection, default_timeout=JOB_TIMEOUT_SECONDS)


def enqueue_provider_job(job_id: str, redis_url: str | None = None) -> str:
    queue = get_queue(redis_url)
    rq_id = make_queue_job_id(job_id)
    queue.enqueue(
        "worker.process_provider_job",
        str(uuid.UUID(str(job_id))),
        job_id=rq_id,
        job_timeout=JOB_TIMEOUT_SECONDS,
        result_ttl=24 * 60 * 60,
        failure_ttl=7 * 24 * 60 * 60,
    )
    return rq_id


def enqueue_render_job(job_id: str, redis_url: str | None = None) -> str:
    """Queue a durable local FFmpeg render after its database row is committed."""
    queue = get_queue(redis_url)
    try:
        normalized = str(uuid.UUID(str(job_id)))
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValueError("Render job ID must be a UUID.") from exc
    rq_id = f"rebirth-render-{normalized}"
    from rq import Retry
    from worker import render_job_failure_callback

    queue.enqueue(
        "worker.process_render_job",
        normalized,
        job_id=rq_id,
        job_timeout=2 * 60 * 60,
        result_ttl=24 * 60 * 60,
        failure_ttl=7 * 24 * 60 * 60,
        retry=Retry(max=2, interval=[30, 120]),
        on_failure=render_job_failure_callback,
    )
    return rq_id


def enqueue_provider_poll(
    job_id: str,
    attempt: int,
    delay_seconds: float,
    redis_url: str | None = None,
) -> str:
    """Durably schedule one provider-status poll through the RQ scheduler.

    The poll attempt is part of the RQ ID so a retry never collides with a
    completed prior poll. Run the worker with --with-scheduler.
    """
    if isinstance(attempt, bool) or not isinstance(attempt, int) or attempt < 1 or attempt > 10000:
        raise ValueError("Provider poll attempt must be a positive bounded integer.")
    if isinstance(delay_seconds, bool) or not isinstance(delay_seconds, (int, float)) or not 1 <= delay_seconds <= 3600:
        raise ValueError("Provider poll delay must be between 1 and 3600 seconds.")
    queue = get_queue(redis_url)
    normalized = str(uuid.UUID(str(job_id)))
    rq_id = f"rebirth-provider-poll-{normalized}-{attempt}"
    queue.enqueue_in(
        timedelta(seconds=float(delay_seconds)),
        "worker.poll_provider_job",
        normalized,
        attempt,
        job_id=rq_id,
        job_timeout=5 * 60,
        result_ttl=24 * 60 * 60,
        failure_ttl=7 * 24 * 60 * 60,
    )
    return rq_id


TRANSCRIPTION_QUEUE_NAME = "rebirth-transcription-jobs"
TRANSCRIPTION_JOB_TIMEOUT_SECONDS = 20 * 60


def make_transcription_queue_job_id(job_id: str) -> str:
    try:
        normalized = str(uuid.UUID(str(job_id)))
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValueError("Transcription job ID must be a UUID.") from exc
    return f"rebirth-transcription-{normalized}"


def enqueue_transcription_job(job_id: str, redis_url: str | None = None) -> str:
    from redis import Redis
    from rq import Queue

    connection = Redis.from_url(
        require_redis_url(redis_url),
        socket_connect_timeout=5,
        socket_timeout=10,
        health_check_interval=30,
    )
    queue = Queue(
        TRANSCRIPTION_QUEUE_NAME,
        connection=connection,
        default_timeout=TRANSCRIPTION_JOB_TIMEOUT_SECONDS,
    )
    rq_id = make_transcription_queue_job_id(job_id)
    queue.enqueue(
        "transcription_worker.process_transcription_job",
        str(uuid.UUID(str(job_id))),
        job_id=rq_id,
        job_timeout=TRANSCRIPTION_JOB_TIMEOUT_SECONDS,
        result_ttl=24 * 60 * 60,
        failure_ttl=7 * 24 * 60 * 60,
    )
    return rq_id
