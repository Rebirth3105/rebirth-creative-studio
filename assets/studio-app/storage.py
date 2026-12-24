"""Private S3-compatible object storage primitives.

No public bucket ACLs are used. Upload and download URLs are short-lived and
must only be issued after the caller has authenticated and authorized ownership.
This module deliberately exposes no HTTP route by itself.
"""
from __future__ import annotations

import os
import re
import hashlib
import uuid
from dataclasses import dataclass
from typing import Any


MAX_MEDIA_BYTES = 500 * 1024 * 1024
ALLOWED_MEDIA_TYPES = {
    "audio/mpeg", "audio/wav", "audio/x-wav", "audio/mp4", "audio/webm",
    "video/mp4", "video/quicktime", "video/webm", "image/jpeg",
    "image/png", "image/webp", "text/vtt", "application/zip",
}
EXTENSIONS = {
    "audio/mpeg": "mp3", "audio/wav": "wav", "audio/x-wav": "wav",
    "audio/mp4": "m4a", "audio/webm": "webm", "video/mp4": "mp4",
    "video/quicktime": "mov", "video/webm": "webm", "image/jpeg": "jpg",
    "image/png": "png", "image/webp": "webp", "text/vtt": "vtt",
    "application/zip": "zip",
}
ALLOWED_KINDS = {
    "source_audio", "recording", "instrumental", "vocal", "stem",
    "mix", "source_video", "generated_video", "render", "thumbnail",
    "subtitle", "waveform", "project_manifest",
}


@dataclass(frozen=True)
class S3Config:
    bucket: str
    region: str
    endpoint_url: str | None = None
    access_key_id: str | None = None
    secret_access_key: str | None = None

    @classmethod
    def from_env(cls, environ: dict[str, str] | None = None) -> "S3Config":
        env = environ if environ is not None else os.environ
        if env.get("STORAGE_PROVIDER", "").strip().lower() != "s3":
            raise RuntimeError("STORAGE_PROVIDER must be set to 's3'.")
        bucket = env.get("S3_BUCKET", "").strip()
        region = env.get("S3_REGION", "").strip()
        access = env.get("S3_ACCESS_KEY_ID", "").strip() or None
        secret = env.get("S3_SECRET_ACCESS_KEY", "").strip() or None
        if not bucket or not region:
            raise RuntimeError("S3_BUCKET and S3_REGION are required.")
        if bool(access) != bool(secret):
            raise RuntimeError("S3 access key ID and secret access key must be configured together.")
        return cls(
            bucket=bucket,
            region=region,
            endpoint_url=env.get("S3_ENDPOINT_URL", "").strip() or None,
            access_key_id=access,
            secret_access_key=secret,
        )


def validate_upload(kind: str, content_type: str, size_bytes: int) -> str:
    if kind not in ALLOWED_KINDS:
        raise ValueError("Unsupported media asset kind.")
    if content_type not in ALLOWED_MEDIA_TYPES:
        raise ValueError("Unsupported media content type.")
    if not isinstance(size_bytes, int) or size_bytes <= 0 or size_bytes > MAX_MEDIA_BYTES:
        raise ValueError("Media size must be between 1 byte and 500 MiB.")
    return EXTENSIONS[content_type]


def make_object_key(owner_id: str, project_id: str | None, kind: str, extension: str) -> str:
    try:
        owner = uuid.UUID(str(owner_id))
        project = uuid.UUID(str(project_id)) if project_id else None
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValueError("Owner and project identifiers must be UUIDs.") from exc
    if kind not in ALLOWED_KINDS or not re.fullmatch(r"[a-z0-9]{1,8}", extension):
        raise ValueError("Invalid asset kind or extension.")
    project_segment = str(project) if project else "unassigned"
    return f"users/{owner}/projects/{project_segment}/{kind}/{uuid.uuid4().hex}.{extension}"


class S3MediaStorage:
    def __init__(self, config: S3Config | None = None, client: Any | None = None) -> None:
        self.config = config or S3Config.from_env()
        if client is None:
            import boto3
            kwargs: dict[str, Any] = {"region_name": self.config.region}
            if self.config.endpoint_url:
                kwargs["endpoint_url"] = self.config.endpoint_url
            if self.config.access_key_id and self.config.secret_access_key:
                kwargs["aws_access_key_id"] = self.config.access_key_id
                kwargs["aws_secret_access_key"] = self.config.secret_access_key
            client = boto3.client("s3", **kwargs)
        self.client = client

    def assert_ready(self) -> None:
        self.client.head_bucket(Bucket=self.config.bucket)

    def create_upload_form(
        self, owner_id: str, project_id: str | None, kind: str,
        content_type: str, size_bytes: int, expires_seconds: int = 300,
    ) -> dict[str, Any]:
        extension = validate_upload(kind, content_type, size_bytes)
        key = make_object_key(owner_id, project_id, kind, extension)
        fields = {
            "Content-Type": content_type,
            "x-amz-server-side-encryption": "AES256",
        }
        conditions = [
            {"Content-Type": content_type},
            {"x-amz-server-side-encryption": "AES256"},
            ["content-length-range", size_bytes, size_bytes],
        ]
        post = self.client.generate_presigned_post(
            Bucket=self.config.bucket, Key=key, Fields=fields,
            Conditions=conditions, ExpiresIn=min(max(expires_seconds, 60), 900),
        )
        return {"key": key, "upload": post, "expires_in": min(max(expires_seconds, 60), 900)}


    def put_bytes(
        self, owner_id: str, project_id: str | None, kind: str,
        content_type: str, content: bytes,
    ) -> dict[str, Any]:
        size_bytes = len(content)
        extension = validate_upload(kind, content_type, size_bytes)
        key = make_object_key(owner_id, project_id, kind, extension)
        digest = hashlib.sha256(content).hexdigest()
        self.client.put_object(
            Bucket=self.config.bucket,
            Key=key,
            Body=content,
            ContentType=content_type,
            ServerSideEncryption="AES256",
            Metadata={"sha256": digest},
        )
        return {
            "storage_key": key,
            "kind": kind,
            "mime_type": content_type,
            "size_bytes": size_bytes,
            "sha256": digest,
        }


    def put_fileobj(
        self, owner_id: str, project_id: str | None, kind: str,
        content_type: str, body: Any, size_bytes: int, sha256: str,
    ) -> dict[str, Any]:
        extension = validate_upload(kind, content_type, size_bytes)
        if not isinstance(sha256, str) or len(sha256) != 64:
            raise ValueError("A SHA-256 content digest is required.")
        key = make_object_key(owner_id, project_id, kind, extension)
        body.seek(0)
        self.client.put_object(
            Bucket=self.config.bucket,
            Key=key,
            Body=body,
            ContentType=content_type,
            ServerSideEncryption="AES256",
            Metadata={"sha256": sha256},
        )
        return {
            "storage_key": key,
            "kind": kind,
            "mime_type": content_type,
            "size_bytes": size_bytes,
            "sha256": sha256,
        }

    def create_download_url(self, key: str, expires_seconds: int = 300) -> str:
        self._validate_key(key)
        return self.client.generate_presigned_url(
            "get_object",
            Params={"Bucket": self.config.bucket, "Key": key},
            ExpiresIn=min(max(expires_seconds, 60), 900),
        )

    def head(self, key: str) -> dict[str, Any]:
        self._validate_key(key)
        result = self.client.head_object(Bucket=self.config.bucket, Key=key)
        return {
            "size_bytes": int(result.get("ContentLength", 0)),
            "content_type": result.get("ContentType", ""),
            "etag": str(result.get("ETag", "")).strip('"'),
        }

    def delete(self, key: str) -> None:
        self._validate_key(key)
        self.client.delete_object(Bucket=self.config.bucket, Key=key)

    @staticmethod
    def _validate_key(key: str) -> None:
        if not isinstance(key, str) or not key.startswith("users/") or ".." in key or key.startswith("/"):
            raise ValueError("Invalid private media object key.")
