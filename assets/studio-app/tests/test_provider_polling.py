import unittest
import uuid
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import worker
from models import Base, ProviderJob as ProviderJobRecord
from providers import Capability, JobState


class DurableProviderPollingTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)
        self.factory = sessionmaker(bind=self.engine, expire_on_commit=False)
        self.job_id = uuid.uuid4()
        with self.factory() as db:
            db.add(ProviderJobRecord(
                id=self.job_id,
                owner_id=uuid.uuid4(),
                provider="runway",
                capability=Capability.TEXT_TO_VIDEO.value,
                state="VALIDATING",
                idempotency_key="durable-poll-test",
                request_json={"promptText": "A test scene"},
                estimated_cost=Decimal("0.10"),
                cost_approved_at=__import__("datetime").datetime.now(__import__("datetime").timezone.utc),
                result_json={"cost_estimate": {"amount": "0.10"}},
            ))
            db.commit()

    def tearDown(self):
        Base.metadata.drop_all(self.engine)
        self.engine.dispose()

    def test_submission_schedules_poll_and_returns_without_waiting(self):
        submitted = SimpleNamespace(
            provider_job_id="provider-task-123",
            state=JobState.QUEUED,
            progress=0,
            result=None,
        )

        async def submit(*args, **kwargs):
            return submitted

        with patch.object(worker, "_is_cancelled", return_value=False), \
             patch.object(worker, "_submit_with_consent_lock", side_effect=submit), \
             patch.object(worker, "_record_usage"), \
             patch.object(worker, "enqueue_provider_poll") as enqueue, \
             patch.object(worker.asyncio, "sleep", side_effect=AssertionError("polling must not sleep in the submit worker")):
            result = __import__("asyncio").run(worker._run_adapter(
                self.job_id, object(), Capability.TEXT_TO_VIDEO, {}, self.factory,
            ))

        self.assertEqual(result, "RUNNING")
        enqueue.assert_called_once_with(str(self.job_id), attempt=1, delay_seconds=5)
        with self.factory() as db:
            row = db.get(ProviderJobRecord, self.job_id)
            self.assertEqual(row.provider_job_id, "provider-task-123")
            self.assertEqual(row.state, "QUEUED")
            self.assertEqual(row.result_json["provider_poll_attempt"], 1)
            self.assertIn("provider_poll_started_at", row.result_json)


if __name__ == "__main__":
    unittest.main()
