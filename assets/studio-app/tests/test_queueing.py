import unittest
import uuid

from unittest.mock import patch

from queueing import (
    enqueue_provider_poll, enqueue_render_job, make_queue_job_id, make_transcription_queue_job_id, require_redis_url,
)


class QueueingTests(unittest.TestCase):
    def test_redis_url_is_required(self):
        with self.assertRaises(RuntimeError):
            require_redis_url("")

    def test_only_redis_schemes_are_accepted(self):
        self.assertEqual(require_redis_url("rediss://cache.example/0"), "rediss://cache.example/0")
        with self.assertRaises(ValueError):
            require_redis_url("https://cache.example")

    def test_transcription_queue_job_id_is_stable_and_separate(self):
        job_id = str(uuid.uuid4())
        self.assertEqual(make_transcription_queue_job_id(job_id), make_transcription_queue_job_id(job_id))
        self.assertTrue(make_transcription_queue_job_id(job_id).startswith("rebirth-transcription-"))
        self.assertNotEqual(make_transcription_queue_job_id(job_id), make_queue_job_id(job_id))

    def test_provider_poll_uses_delayed_scheduler_and_attempt_scoped_id(self):
        job_id = str(uuid.uuid4())
        from unittest.mock import Mock
        queue = Mock()
        with patch("queueing.get_queue", return_value=queue):
            result = enqueue_provider_poll(job_id, attempt=3, delay_seconds=15)
        self.assertEqual(result, f"rebirth-provider-poll-{job_id}-3")
        queue.enqueue_in.assert_called_once()
        args, kwargs = queue.enqueue_in.call_args
        self.assertEqual(args[1], "worker.poll_provider_job")
        self.assertEqual(args[2:], (job_id, 3))
        self.assertEqual(kwargs["job_id"], result)
        self.assertEqual(kwargs["job_timeout"], 300)

    def test_render_job_uses_durable_provider_queue_with_stable_id(self):
        job_id = str(uuid.uuid4())
        from unittest.mock import Mock
        queue = Mock()
        with patch("queueing.get_queue", return_value=queue):
            result = enqueue_render_job(job_id)
        self.assertEqual(result, f"rebirth-render-{job_id}")
        queue.enqueue.assert_called_once()
        args, kwargs = queue.enqueue.call_args
        self.assertEqual(args[0], "worker.process_render_job")
        self.assertEqual(args[1], job_id)
        self.assertEqual(kwargs["job_id"], result)
        self.assertEqual(kwargs["job_timeout"], 7200)
        self.assertEqual(kwargs["retry"].max, 2)
        self.assertEqual(kwargs["retry"].intervals, [30, 120])
        self.assertEqual(kwargs["on_failure"].__name__, "render_job_failure_callback")

    def test_provider_poll_rejects_invalid_attempt_and_delay(self):
        job_id = str(uuid.uuid4())
        with self.assertRaises(ValueError):
            enqueue_provider_poll(job_id, attempt=0, delay_seconds=5)
        with self.assertRaises(ValueError):
            enqueue_provider_poll(job_id, attempt=1, delay_seconds=0)

    def test_queue_job_id_is_stable_and_uuid_scoped(self):
        job_id = str(uuid.uuid4())
        self.assertEqual(make_queue_job_id(job_id), make_queue_job_id(job_id))
        self.assertTrue(make_queue_job_id(job_id).startswith("rebirth-provider-"))
        with self.assertRaises(ValueError):
            make_queue_job_id("../not-a-uuid")


if __name__ == "__main__":
    unittest.main()
