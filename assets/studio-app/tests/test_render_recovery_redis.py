"""Redis-backed restart acceptance for durable render queue recovery.

Runs a private disposable redis-server process on localhost; no cloud service,
credentials, external provider, or paid generation is involved.
"""
import shutil
import socket
import subprocess
import time
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from redis import Redis
from rq import Queue
from rq.job import JobStatus
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from models import Base, ProviderJob, User
from queueing import QUEUE_NAME
from render_recovery import reconcile_stale_render_jobs


@unittest.skipUnless(shutil.which("redis-server"), "redis-server is not installed")
class RedisRenderRestartAcceptance(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)
        self.factory = sessionmaker(bind=self.engine, expire_on_commit=False)
        self.owner_id = uuid.uuid4()
        self.job_id = uuid.uuid4()
        self.now = datetime.now(timezone.utc)
        with self.factory() as db:
            db.add(User(id=self.owner_id, email="redis-recovery@example.com", password_hash="x"))
            db.add(ProviderJob(
                id=self.job_id,
                owner_id=self.owner_id,
                provider="ffmpeg",
                capability="video_render",
                state="RUNNING",
                idempotency_key="redis-restart-acceptance",
                request_json={"asset_ids": [str(uuid.uuid4())]},
                result_json={},
                updated_at=self.now - timedelta(hours=3),
            ))
            db.commit()

        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]
        self.redis_process = subprocess.Popen(
            [
                shutil.which("redis-server"),
                "--bind", "127.0.0.1",
                "--port", str(self.port),
                "--save", "",
                "--appendonly", "no",
                "--protected-mode", "yes",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.redis_url = f"redis://127.0.0.1:{self.port}/0"
        self.connection = Redis.from_url(self.redis_url, socket_connect_timeout=1)
        deadline = time.monotonic() + 8
        while True:
            try:
                if self.connection.ping():
                    break
            except Exception:
                if time.monotonic() >= deadline:
                    self.fail("Disposable redis-server did not become ready.")
                time.sleep(0.1)
        self.queue = Queue(QUEUE_NAME, connection=self.connection)

    def tearDown(self):
        try:
            self.connection.flushdb()
            self.connection.close()
        except Exception:
            pass
        if self.redis_process.poll() is None:
            self.redis_process.terminate()
            try:
                self.redis_process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.redis_process.kill()
                self.redis_process.wait()
        Base.metadata.drop_all(self.engine)
        self.engine.dispose()

    def _reconcile(self, now):
        with patch("worker.render_job_failure_callback"):
            return reconcile_stale_render_jobs(
                engine=self.engine,
                redis_url=self.redis_url,
                now=now,
            )

    def test_worker_restart_recovers_once_and_survives_second_restart(self):
        original_id = f"rebirth-render-{self.job_id}"
        original = self.queue.enqueue(
            "worker.process_render_job",
            str(self.job_id),
            job_id=original_id,
        )
        original.set_status(JobStatus.STARTED)
        original.save()

        first = self._reconcile(self.now)
        self.assertEqual(first["requeued"], 1)
        self.assertEqual(first["errors"], 0)

        recovery_id = f"{original_id}-recovery-1"
        recovered = self.queue.fetch_job(recovery_id)
        self.assertIsNotNone(recovered)
        self.assertEqual(recovered.get_status(refresh=True), JobStatus.QUEUED)

        # Model the first worker process exiting after the recovered task has
        # been claimed. The original task is no longer active; recovery-1 is.
        original.set_status(JobStatus.FAILED)
        original.save()
        recovered.set_status(JobStatus.STARTED)
        recovered.save()

        with self.factory() as db:
            row = db.get(ProviderJob, self.job_id)
            row.updated_at = datetime.now(timezone.utc)
            db.commit()

        second = self._reconcile(datetime.now(timezone.utc))
        self.assertEqual(second["active"], 1)
        self.assertEqual(second["requeued"], 0)
        self.assertIsNone(self.queue.fetch_job(f"{original_id}-recovery-2"))

        with self.factory() as db:
            row = db.get(ProviderJob, self.job_id)
            self.assertEqual(row.state, "QUEUED")
            self.assertEqual(row.result_json["render_recovery_count"], 1)


if __name__ == "__main__":
    unittest.main()
