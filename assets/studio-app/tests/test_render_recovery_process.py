"""Process-level RQ restart acceptance for durable render recovery.

A disposable local Redis and SQLite database are used. The first real RQ
worker process is killed while a job is STARTED; reconciliation then queues
the durable render task, and a second worker process executes it. No cloud
services, credentials, or paid providers are involved.
"""
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from redis import Redis
from rq import Queue
from rq.job import JobStatus
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from models import Base, ProviderJob, User
from queueing import QUEUE_NAME
from render_recovery import reconcile_stale_render_jobs


WORKER_SCRIPT = r"""
import sys
from sqlalchemy import create_engine
import worker
worker._ENGINE = create_engine(sys.argv[1], connect_args={"check_same_thread": False})
from redis import Redis
from rq import SimpleWorker
from queueing import QUEUE_NAME
connection = Redis.from_url(sys.argv[2], socket_connect_timeout=2)
runner = SimpleWorker([QUEUE_NAME], connection=connection)
runner.work(burst=True, logging_level="WARNING")
"""


@unittest.skipUnless(shutil.which("redis-server"), "redis-server is not installed")
class RenderRecoveryProcessAcceptance(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="rebirth-rq-process-")
        self.db_path = str(Path(self.temp_dir.name) / "acceptance.sqlite3")
        self.database_url = "sqlite:///" + self.db_path
        self.engine = create_engine(
            self.database_url,
            connect_args={"check_same_thread": False},
        )
        Base.metadata.create_all(self.engine)
        self.factory = sessionmaker(bind=self.engine, expire_on_commit=False)
        self.owner_id = uuid.uuid4()
        self.job_id = uuid.uuid4()
        now = datetime.now(timezone.utc)
        with self.factory() as db:
            db.add(User(
                id=self.owner_id,
                email="rq-process-recovery@example.com",
                password_hash="x",
            ))
            db.add(ProviderJob(
                id=self.job_id,
                owner_id=self.owner_id,
                provider="ffmpeg",
                capability="video_render",
                state="RUNNING",
                idempotency_key="rq-process-restart-acceptance",
                request_json={"asset_ids": []},
                result_json={},
                updated_at=now - timedelta(hours=3),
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
        self.worker_processes = []

    def tearDown(self):
        for process in self.worker_processes:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)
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
        self.temp_dir.cleanup()

    def _start_worker(self):
        env = os.environ.copy()
        app_root = str(Path(__file__).resolve().parents[1])
        env["PYTHONPATH"] = app_root + os.pathsep + env.get("PYTHONPATH", "")
        process = subprocess.Popen(
            [sys.executable, "-c", WORKER_SCRIPT, self.database_url, self.redis_url],
            cwd=app_root,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.worker_processes.append(process)
        return process

    def test_killed_worker_process_is_recovered_by_a_new_worker_process(self):
        original_id = f"rebirth-render-{self.job_id}"
        original = self.queue.enqueue(
            "time.sleep",
            60,
            job_id=original_id,
            job_timeout=120,
        )

        first_worker = self._start_worker()
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            original.refresh()
            if original.get_status() == JobStatus.STARTED:
                break
            if first_worker.poll() is not None:
                stderr = first_worker.stderr.read() if first_worker.stderr else ""
                self.fail("First RQ worker exited before claiming the job: " + stderr[-2000:])
            time.sleep(0.1)
        else:
            self.fail("First RQ worker did not claim the original job.")

        # Kill the actual worker process while its RQ job is STARTED.
        first_worker.kill()
        first_worker.wait(timeout=5)
        original.refresh()
        self.assertEqual(original.get_status(), JobStatus.STARTED)

        recovery = reconcile_stale_render_jobs(
            engine=self.engine,
            redis_url=self.redis_url,
            now=datetime.now(timezone.utc),
        )
        self.assertEqual(recovery["requeued"], 1)
        self.assertEqual(recovery["errors"], 0)
        recovery_id = f"{original_id}-recovery-1"
        recovered = self.queue.fetch_job(recovery_id)
        self.assertIsNotNone(recovered)
        self.assertEqual(recovered.get_status(refresh=True), JobStatus.QUEUED)

        # The replacement worker executes the actual durable render entrypoint.
        # This fixture intentionally has no source clips, so the worker must
        # reject it deterministically without touching object storage.
        second_worker = self._start_worker()
        second_worker.wait(timeout=30)
        self.assertEqual(second_worker.returncode, 0)
        recovered.refresh()
        self.assertEqual(recovered.get_status(), JobStatus.FINISHED)
        self.assertEqual(recovered.result, "FAILED")

        with self.factory() as db:
            row = db.get(ProviderJob, self.job_id)
            self.assertEqual(row.state, "FAILED")
            self.assertEqual(row.error_code, "invalid_render_sources")
            self.assertEqual(row.result_json["render_recovery_count"], 1)
            self.assertIsNone(row.result_asset_id)


if __name__ == "__main__":
    unittest.main()
