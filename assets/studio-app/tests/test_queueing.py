import unittest
import uuid

from queueing import make_queue_job_id, make_transcription_queue_job_id, require_redis_url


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

    def test_queue_job_id_is_stable_and_uuid_scoped(self):
        job_id = str(uuid.uuid4())
        self.assertEqual(make_queue_job_id(job_id), make_queue_job_id(job_id))
        self.assertTrue(make_queue_job_id(job_id).startswith("rebirth-provider-"))
        with self.assertRaises(ValueError):
            make_queue_job_id("../not-a-uuid")


if __name__ == "__main__":
    unittest.main()
