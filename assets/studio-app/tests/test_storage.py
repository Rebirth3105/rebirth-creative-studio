import unittest
import uuid

from storage import S3Config, make_object_key, validate_upload


class StorageTests(unittest.TestCase):
    def test_tigris_client_forces_virtual_hosted_bucket_addressing(self):
        from unittest.mock import patch
        from storage import S3MediaStorage

        config = S3Config(
            bucket="private-media",
            region="auto",
            endpoint_url="https://t3.storage.dev",
            access_key_id="tid_test",
            secret_access_key="tsec_test",
        )
        with patch("boto3.client") as make_client:
            S3MediaStorage(config=config)
        kwargs = make_client.call_args.kwargs
        self.assertEqual(kwargs["endpoint_url"], "https://t3.storage.dev")
        self.assertEqual(kwargs["region_name"], "auto")
        self.assertEqual(kwargs["config"].s3["addressing_style"], "virtual")
        self.assertEqual(kwargs["aws_access_key_id"], "tid_test")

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

    def test_private_source_video_and_render_assets_accept_supported_mp4_types(self):
        self.assertEqual(validate_upload("source_video", "video/mp4", 1024), "mp4")
        self.assertEqual(validate_upload("source_video", "video/quicktime", 1024), "mov")
        self.assertEqual(validate_upload("source_video", "video/webm", 1024), "webm")
        self.assertEqual(validate_upload("render", "video/mp4", 1024), "mp4")
        with self.assertRaises(ValueError):
            validate_upload("source_video", "image/jpeg", 1024)

    def test_source_image_upload_requires_jpeg_or_png_within_provider_limit(self):
        self.assertEqual(validate_upload("source_image", "image/jpeg", 1024), "jpg")
        self.assertEqual(validate_upload("source_image", "image/png", 1024), "png")
        with self.assertRaisesRegex(ValueError, "Source images must be JPEG or PNG"):
            validate_upload("source_image", "image/webp", 1024)
        with self.assertRaisesRegex(ValueError, "Source images must be JPEG or PNG"):
            validate_upload("source_image", "image/jpeg", 17 * 1024 * 1024)

    def test_object_key_is_generated_and_owner_scoped(self):
        owner = str(uuid.uuid4())
        project = str(uuid.uuid4())
        first = make_object_key(owner, project, "source_audio", "mp3")
        second = make_object_key(owner, project, "source_audio", "mp3")
        self.assertTrue(first.startswith(f"users/{owner}/projects/{project}/source_audio/"))
        self.assertNotEqual(first, second)
        self.assertNotIn("..", first)


    def test_put_bytes_uses_private_encryption_and_content_hash(self):
        class FakeClient:
            def put_object(self, **kwargs):
                self.kwargs = kwargs

        from storage import S3MediaStorage
        client = FakeClient()
        config = S3Config(bucket="private-media", region="us-east-1")
        storage = S3MediaStorage(config=config, client=client)
        owner = str(uuid.uuid4())
        result = storage.put_bytes(owner, None, "mix", "audio/mpeg", b"audio-data")
        self.assertEqual(client.kwargs["ServerSideEncryption"], "AES256")
        self.assertEqual(client.kwargs["ContentType"], "audio/mpeg")
        self.assertEqual(client.kwargs["Metadata"]["sha256"], result["sha256"])
        self.assertTrue(result["storage_key"].startswith(f"users/{owner}/"))


    def test_put_fileobj_uploads_stream_with_private_encryption(self):
        import hashlib
        from io import BytesIO
        from storage import S3MediaStorage

        class FakeClient:
            def put_object(self, **kwargs):
                self.kwargs = kwargs

        body = b"video-bytes"
        client = FakeClient()
        storage = S3MediaStorage(
            config=S3Config(bucket="private-media", region="us-east-1"),
            client=client,
        )
        result = storage.put_fileobj(
            str(uuid.uuid4()), None, "generated_video", "video/mp4",
            BytesIO(body), len(body), hashlib.sha256(body).hexdigest(),
        )
        self.assertEqual(client.kwargs["ServerSideEncryption"], "AES256")
        self.assertEqual(client.kwargs["Body"].read(), body)
        self.assertEqual(result["size_bytes"], len(body))



    def test_put_fileobj_rejects_size_or_digest_mismatch_before_upload(self):
        import hashlib
        from io import BytesIO
        from storage import S3MediaStorage

        class FakeClient:
            called = False

            def put_object(self, **kwargs):
                self.called = True

        body = b"trusted-bytes"
        client = FakeClient()
        storage = S3MediaStorage(
            config=S3Config(bucket="private-media", region="us-east-1"),
            client=client,
        )
        owner = str(uuid.uuid4())
        with self.assertRaisesRegex(ValueError, "size or SHA-256"):
            storage.put_fileobj(
                owner, None, "generated_video", "video/mp4",
                BytesIO(body), len(body), hashlib.sha256(b"different").hexdigest(),
            )
        self.assertFalse(client.called)

        with self.assertRaisesRegex(ValueError, "size or SHA-256"):
            storage.put_fileobj(
                owner, None, "generated_video", "video/mp4",
                BytesIO(body), len(body) - 1, hashlib.sha256(body).hexdigest(),
            )
        self.assertFalse(client.called)

    def test_put_fileobj_rejects_non_hex_digest(self):
        from io import BytesIO
        from storage import S3MediaStorage

        class FakeClient:
            def put_object(self, **kwargs):
                raise AssertionError("Upload must not be attempted")

        storage = S3MediaStorage(
            config=S3Config(bucket="private-media", region="us-east-1"),
            client=FakeClient(),
        )
        with self.assertRaisesRegex(ValueError, "hexadecimal"):
            storage.put_fileobj(
                str(uuid.uuid4()), None, "generated_video", "video/mp4",
                BytesIO(b"video"), 5, "z" * 64,
            )

    def test_verify_uploaded_object_streams_hash_and_checks_magic_bytes(self):
        import hashlib
        from io import BytesIO
        from storage import S3MediaStorage

        content = b"ID3" + b"\x04\x00" + b"\x00" * 600

        class FakeClient:
            def head_object(self, **kwargs):
                return {"ContentLength": len(content), "ContentType": "audio/mpeg"}

            def get_object(self, **kwargs):
                return {"Body": BytesIO(content)}

        storage = S3MediaStorage(
            config=S3Config(bucket="private-media", region="us-east-1"),
            client=FakeClient(),
        )
        key = f"users/{uuid.uuid4()}/projects/unassigned/source_audio/{uuid.uuid4().hex}.mp3"
        verified = storage.verify_uploaded_object(key, len(content), "audio/mpeg")
        self.assertEqual(verified["sha256"], hashlib.sha256(content).hexdigest())
        self.assertEqual(verified["size_bytes"], len(content))

    def test_verify_uploaded_object_rejects_mismatched_media_signature(self):
        from io import BytesIO
        from storage import S3MediaStorage

        content = b"<html>not audio</html>"

        class FakeClient:
            def head_object(self, **kwargs):
                return {"ContentLength": len(content), "ContentType": "audio/mpeg"}

            def get_object(self, **kwargs):
                return {"Body": BytesIO(content)}

        storage = S3MediaStorage(
            config=S3Config(bucket="private-media", region="us-east-1"),
            client=FakeClient(),
        )
        key = f"users/{uuid.uuid4()}/projects/unassigned/source_audio/{uuid.uuid4().hex}.mp3"
        with self.assertRaisesRegex(ValueError, "does not match"):
            storage.verify_uploaded_object(key, len(content), "audio/mpeg")

    def test_private_object_key_validation_rejects_malformed_paths(self):
        from storage import S3MediaStorage

        owner = str(uuid.uuid4())
        project = str(uuid.uuid4())
        valid = f"users/{owner}/projects/{project}/source_audio/{'a' * 32}.mp3"
        S3MediaStorage._validate_key(valid)
        S3MediaStorage._validate_key(
            f"users/{owner}/projects/unassigned/render/{'b' * 32}.mp4"
        )

        invalid_keys = [
            f"users/{owner}/projects/{project}/source_audio/../secret.mp3",
            f"users/{owner}/projects/{project}/source_audio/{'a' * 32}.exe",
            f"users/{owner}/projects/{project}/unknown/{'a' * 32}.mp3",
            f"users/not-a-uuid/projects/{project}/source_audio/{'a' * 32}.mp3",
            f"users/{owner}/projects/not-a-uuid/source_audio/{'a' * 32}.mp3",
            f"users/{owner}/projects/{project}/source_audio/{'a' * 32}.mp3/extra",
            f"users//projects/{project}/source_audio/{'a' * 32}.mp3",
            f"/users/{owner}/projects/{project}/source_audio/{'a' * 32}.mp3",
        ]
        for key in invalid_keys:
            with self.subTest(key=key), self.assertRaises(ValueError):
                S3MediaStorage._validate_key(key)

    def test_invalid_owner_and_kind_are_rejected(self):
        with self.assertRaises(ValueError):
            make_object_key("../owner", None, "source_audio", "mp3")
        with self.assertRaises(ValueError):
            make_object_key(str(uuid.uuid4()), None, "unknown", "mp3")


    def test_presigned_upload_expiry_is_clamped_and_size_is_exact(self):
        from storage import S3MediaStorage

        class FakeClient:
            def generate_presigned_post(self, **kwargs):
                self.kwargs = kwargs
                return {"url": "https://private.example/upload", "fields": {"key": kwargs["Key"]}}

        client = FakeClient()
        storage = S3MediaStorage(
            config=S3Config(bucket="private-media", region="us-east-1"),
            client=client,
        )
        owner = str(uuid.uuid4())
        project = str(uuid.uuid4())
        short = storage.create_upload_form(
            owner, project, "source_audio", "audio/mpeg", 2048, expires_seconds=1
        )
        self.assertEqual(short["expires_in"], 60)
        self.assertEqual(client.kwargs["ExpiresIn"], 60)
        self.assertIn(["content-length-range", 2048, 2048], client.kwargs["Conditions"])
        self.assertEqual(client.kwargs["Fields"]["x-amz-server-side-encryption"], "AES256")

        long = storage.create_upload_form(
            owner, project, "source_audio", "audio/mpeg", 2048, expires_seconds=3600
        )
        self.assertEqual(long["expires_in"], 900)
        self.assertEqual(client.kwargs["ExpiresIn"], 900)


if __name__ == "__main__":
    unittest.main()
