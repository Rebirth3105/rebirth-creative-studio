"""Adversarial offline tests for private object upload verification."""
import unittest
import uuid
from io import BytesIO

from storage import S3Config, S3MediaStorage


class TrackedBody(BytesIO):
    was_closed = False

    def close(self):
        self.was_closed = True
        super().close()


class FakeS3:
    def __init__(self, content, *, size=None, content_type="audio/mpeg"):
        self.content = content
        self.size = len(content) if size is None else size
        self.content_type = content_type
        self.body = None
        self.get_calls = 0

    def head_object(self, **kwargs):
        return {"ContentLength": self.size, "ContentType": self.content_type}

    def get_object(self, **kwargs):
        self.get_calls += 1
        self.body = TrackedBody(self.content)
        return {"Body": self.body}


class StorageVerificationEdgeTests(unittest.TestCase):
    def setUp(self):
        self.owner = str(uuid.uuid4())
        self.key = (
            f"users/{self.owner}/projects/unassigned/source_audio/"
            f"{uuid.uuid4().hex}.mp3"
        )

    def _storage(self, client):
        return S3MediaStorage(
            config=S3Config(bucket="private-media", region="auto",
                            endpoint_url="https://account.r2.cloudflarestorage.com"),
            client=client,
        )

    def test_metadata_mismatch_rejects_before_downloading_object(self):
        client = FakeS3(b"ID3" + b"audio", content_type="application/octet-stream")
        with self.assertRaisesRegex(ValueError, "size or content type"):
            self._storage(client).verify_uploaded_object(
                self.key, len(client.content), "audio/mpeg"
            )
        self.assertEqual(client.get_calls, 0)

    def test_truncated_uploaded_object_is_rejected_and_stream_closed(self):
        content = b"ID3" + b"audio-data"
        client = FakeS3(content, size=len(content) + 5)
        with self.assertRaisesRegex(ValueError, "incomplete"):
            self._storage(client).verify_uploaded_object(
                self.key, len(content) + 5, "audio/mpeg"
            )
        self.assertTrue(client.body.was_closed)

    def test_object_larger_than_approved_upload_is_rejected_and_stream_closed(self):
        content = b"ID3" + b"x" * 32
        client = FakeS3(content, size=len(content) - 1)
        with self.assertRaisesRegex(ValueError, "exceeds the approved size"):
            self._storage(client).verify_uploaded_object(
                self.key, len(content) - 1, "audio/mpeg"
            )
        self.assertTrue(client.body.was_closed)

    def test_well_formed_owner_namespace_key_can_be_verified(self):
        # Authorization and cross-user isolation are enforced by the asset API;
        # this storage primitive validates key structure, not request identity.
        content = b"ID3" + b"valid-audio"
        client = FakeS3(content)
        other_owner_key = (
            f"users/{uuid.uuid4()}/projects/unassigned/source_audio/"
            f"{uuid.uuid4().hex}.mp3"
        )
        verified = self._storage(client).verify_uploaded_object(
            other_owner_key, len(content), "audio/mpeg"
        )
        self.assertEqual(verified["size_bytes"], len(content))
        self.assertEqual(client.get_calls, 1)


if __name__ == "__main__":
    unittest.main()
