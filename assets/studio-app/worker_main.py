"""Start the combined RQ worker with delayed scheduling and restart recovery.

Configure the Render Background Worker start command as:
    python worker_main.py
"""
from __future__ import annotations

from redis import Redis
from rq import Queue, Worker

from queueing import (
    QUEUE_NAME,
    TRANSCRIPTION_QUEUE_NAME,
    require_redis_url,
)
from render_recovery import reconcile_on_startup


def main() -> None:
    redis_url = require_redis_url()
    # Run recovery before consuming new work. This does not call any paid
    # provider; it only reconciles local FFmpeg render records.
    reconcile_on_startup()
    connection = Redis.from_url(
        redis_url,
        socket_connect_timeout=5,
        socket_timeout=10,
        health_check_interval=30,
    )
    queues = [
        Queue(QUEUE_NAME, connection=connection),
        Queue(TRANSCRIPTION_QUEUE_NAME, connection=connection),
    ]
    worker = Worker(queues, connection=connection)
    worker.work(with_scheduler=True)


if __name__ == "__main__":
    main()
