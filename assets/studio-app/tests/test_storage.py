import unittest
import uuid

from storage import S3Config, make_object_key, validate_upload


class StorageTests(unittest.TestCase):
    def test_s3_config_requires_bucket_and_region(self):
        with self.assertRaises(RuntimeError):
            S3Config.from_env({"STORAGE_PROVIDER": "s3"})

    def test_s3_credentials_must_be_a_pair(self):
        with self.assertRaises(RuntimeError):
            S3Config.from_env({
                "STORAGE_PROVIDER": "s3", "S3_BUCKET": "private",
                "S3_REGION": "us-east-1", "S3_ACCESS_KEY_ID": "only-half",
            })

    def test_upload_size_and_content_type_are_enforced(self):
        self.assertEqual(validate_upload("source_audio", "audio/mpeg", 1024), "mp3")
        with self.assertRaises(ValueError):
            validate_upload("source_audio", "text/html", 100)
        with self.assertRaises(ValueError):
            validate_upload("source_audio", "audio/mpeg", 600 * 1024 * 1024)

    def test_object_key_is_generated_and_owner_scoped(self):
        owner = str(uuid.uuid4())
        project = str(uuid.uuid4())
        first = make_object_key(owner, project, "source_audio", "mp3")
        second = make_object_key(owner, project, "source_audio", "mp3")
        self.assertTrue(first.startswith(f"users/{owner}/projects/{project}/source_audio/"))
        self.assertNotEqual(first, second)
        self.assertNotIn("..", first)

    def test_invalid_owner_and_kind_are_rejected(self):
        with self.assertRaises(ValueError):
            make_object_key("../owner", None, "source_audio", "mp3")
        with self.assertRaises(ValueError):
            make_object_key(str(uuid.uuid4()), None, "unknown", "mp3")


if __name__ == "__main__":
    unittest.main()
