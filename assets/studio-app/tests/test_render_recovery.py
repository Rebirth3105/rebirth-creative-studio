import unittest
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from models import Base, ProviderJob, User
from render_recovery import reconcile_stale_render_jobs


class RenderRecoveryTests(unittest.TestCase):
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
        stale = datetime.now(timezone.utc) - timedelta(hours=3)
        with self.factory() as session:
            session.add(User(id=self.owner_id, email="recovery@example.com", password_hash="x"))
            session.add(ProviderJob(
                id=self.job_id,
                owner_id=self.owner_id,
                provider="ffmpeg",
                capability="video_render",
                state="RUNNING",
                idempotency_key="recovery-test",
                request_json={"asset_ids": []},
                result_json={},
                updated_at=stale,
            ))
            session.commit()

    def tearDown(self):
        Base.metadata.drop_all(self.engine)
        self.engine.dispose()

    def _run(self, queue):
        redis_connection = Mock()
        with patch("redis.Redis.from_url", return_value=redis_connection), \
             patch("rq.Queue", return_value=queue), \
             patch("worker.render_job_failure_callback"):
            return reconcile_stale_render_jobs(
                engine=self.engine,
                redis_url="redis://localhost/0",
                now=datetime.now(timezone.utc),
            )

    def test_missing_stale_rq_job_is_requeued_with_recovery_id(self):
        queue = Mock()
        queue.fetch_job.return_value = None
        counts = self._run(queue)
        self.assertEqual(counts["requeued"], 1)
        self.assertEqual(counts["errors"], 0)
        args, kwargs = queue.enqueue.call_args
        self.assertEqual(args[0], "worker.process_render_job")
        self.assertEqual(args[1], str(self.job_id))
        self.assertEqual(kwargs["job_id"], f"rebirth-render-{self.job_id}-recovery-1")
        with self.factory() as session:
            row = session.get(ProviderJob, self.job_id)
            self.assertEqual(row.state, "QUEUED")
            self.assertEqual(row.error_code, "ffmpeg_render_recovered")
            self.assertEqual(row.result_json["render_recovery_count"], 1)

    def test_recent_active_rq_job_is_never_duplicated(self):
        with self.factory() as session:
            row = session.get(ProviderJob, self.job_id)
            row.updated_at = datetime.now(timezone.utc) - timedelta(minutes=2)
            session.commit()
        queue = Mock()
        active = Mock()
        active.get_status.return_value = "started"
        queue.fetch_job.return_value = active
        counts = self._run(queue)
        self.assertEqual(counts["active"], 1)
        queue.enqueue.assert_not_called()
        with self.factory() as session:
            row = session.get(ProviderJob, self.job_id)
            self.assertEqual(row.state, "RUNNING")

    def test_active_prior_recovery_job_is_never_duplicated(self):
        with self.factory() as session:
            row = session.get(ProviderJob, self.job_id)
            row.state = "QUEUED"
            row.updated_at = datetime.now(timezone.utc) - timedelta(minutes=5)
            row.result_json = {"render_recovery_count": 1}
            session.commit()
        active_recovery = Mock()
        active_recovery.get_status.return_value = "started"
        queue = Mock()
        queue.fetch_job.side_effect = [None, active_recovery]
        counts = self._run(queue)
        self.assertEqual(counts["active"], 1)
        queue.enqueue.assert_not_called()
        self.assertEqual(
            [call.args[0] for call in queue.fetch_job.call_args_list],
            [f"rebirth-render-{self.job_id}", f"rebirth-render-{self.job_id}-recovery-1"],
        )

    def test_orphaned_started_rq_job_is_recovered_after_worker_timeout(self):
        queue = Mock()
        orphaned = Mock()
        orphaned.get_status.return_value = "started"
        queue.fetch_job.return_value = orphaned
        counts = self._run(queue)
        self.assertEqual(counts["requeued"], 1)
        queue.enqueue.assert_called_once()


if __name__ == "__main__":
    unittest.main()
