import os
import unittest
from unittest.mock import patch

import httpx
from fastapi import FastAPI
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from assets import router as assets_router
from auth_routes import _memory_hits, _memory_lock, get_auth_db, router as auth_router
from models import Asset, Base, ConsentRecord
from projects import router as projects_router


class FakeStorage:
    def assert_ready(self):
        return None

    def create_upload_form(self, owner_id, project_id, kind, content_type, size_bytes, expires_seconds=900):
        return {
            "key": f"users/{owner_id}/projects/{project_id}/{kind}/upload-test.mp3",
            "upload": {"url": "https://private-media.example/upload", "fields": {"key": "private"}},
            "expires_in": 900,
        }

    def verify_uploaded_object(self, key, expected_size, expected_type):
        return {"size_bytes": expected_size, "mime_type": expected_type, "sha256": "b" * 64}

    def delete(self, key):
        return None

    def create_download_url(self, key, expires_seconds=300):
        return "https://private-media.example/signed/" + key


class AssetAccessTests(unittest.IsolatedAsyncioTestCase):
    TEST_PASSWORD = "p" * 16
    INVITE = "invite-" + "g" * 32

    async def asyncSetUp(self):
        with _memory_lock:
            _memory_hits.clear()
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)
        self.factory = sessionmaker(bind=self.engine, expire_on_commit=False)
        self.app = FastAPI()
        self.app.include_router(auth_router)
        self.app.include_router(projects_router)
        self.app.include_router(assets_router)

        def override_db():
            with self.factory() as session:
                yield session

        self.app.dependency_overrides[get_auth_db] = override_db
        transport = httpx.ASGITransport(app=self.app)
        self.owner = httpx.AsyncClient(transport=transport, base_url="http://testserver")
        self.other = httpx.AsyncClient(transport=transport, base_url="http://testserver")
        self.env = patch.dict(os.environ, {
            "AUTH_SECRET_KEY": "g" * 48,
            "REGISTRATION_INVITE_CODE": self.INVITE,
            "APP_BASE_URL": "http://testserver",
            "MAX_USER_STORAGE_BYTES": "2000000",
        })
        self.env.start()
        await self._register(self.owner, "asset-owner@example.com")
        await self._register(self.other, "asset-other@example.com")
        user = (await self.owner.get("/api/auth/me")).json()
        project_csrf = self.owner.cookies.get("rebirth_csrf")
        project = await self.owner.post(
            "/api/projects",
            headers={"X-CSRF-Token": project_csrf},
            json={"title": "Asset project", "manifest": {}},
        )
        self.project_id = project.json()["id"]
        self.asset_id = str(__import__("uuid").uuid4())
        from uuid import UUID
        with self.factory() as db:
            db.add(Asset(
                id=UUID(self.asset_id),
                owner_id=UUID(user["id"]),
                project_id=UUID(self.project_id),
                kind="generated_video",
                storage_key="private/user/generated/video.mp4",
                mime_type="video/mp4",
                size_bytes=1024,
                sha256="a" * 64,
                metadata_json={},
            ))
            db.commit()
        self.storage_patch = patch("assets.S3MediaStorage", return_value=FakeStorage())
        self.storage_patch.start()

    async def asyncTearDown(self):
        self.storage_patch.stop()
        await self.owner.aclose()
        await self.other.aclose()
        self.env.stop()
        Base.metadata.drop_all(self.engine)
        self.engine.dispose()

    async def _register(self, client, email):
        csrf = (await client.get("/api/auth/csrf")).json()["csrf_token"]
        response = await client.post(
            "/api/auth/register",
            headers={"X-CSRF-Token": csrf},
            json={"email": email, "password": self.TEST_PASSWORD, "invite_code": self.INVITE},
        )
        self.assertEqual(response.status_code, 200, response.text)


    async def test_upload_intent_requires_owner_quota_and_verified_completion(self):
        csrf = self.owner.cookies.get("rebirth_csrf")
        body = {
            "project_id": self.project_id,
            "kind": "source_audio",
            "content_type": "audio/mpeg",
            "size_bytes": 512,
            "rights_confirmed": True,
        }
        intent = await self.owner.post(
            "/api/assets/upload-intents",
            headers={"X-CSRF-Token": csrf},
            json=body,
        )
        self.assertEqual(intent.status_code, 200, intent.text)
        asset_id = intent.json()["asset_id"]
        with self.factory() as db:
            consent = db.query(ConsentRecord).filter(ConsentRecord.asset_id == __import__("uuid").UUID(asset_id)).first()
            self.assertIsNotNone(consent)
            self.assertTrue(consent.rights_confirmed)
            self.assertEqual(consent.provider, "private_storage")

        pending_download = await self.owner.get("/api/assets/" + asset_id + "/download")
        self.assertEqual(pending_download.status_code, 409)

        complete = await self.owner.post(
            "/api/assets/" + asset_id + "/complete",
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(complete.status_code, 200, complete.text)
        self.assertEqual(complete.json()["status"], "READY")
        self.assertEqual(complete.json()["sha256"], "b" * 64)

        download = await self.owner.get("/api/assets/" + asset_id + "/download")
        self.assertEqual(download.status_code, 200)

        listed = await self.owner.get("/api/assets?project_id=" + self.project_id)
        self.assertEqual(listed.status_code, 200)
        self.assertTrue(any(row["id"] == asset_id for row in listed.json()["assets"]))

        denied = await self.other.get("/api/assets/" + asset_id)
        self.assertEqual(denied.status_code, 404)

    async def test_upload_rejects_unsupported_type_and_excess_storage_quota(self):
        csrf = self.owner.cookies.get("rebirth_csrf")
        invalid = await self.owner.post(
            "/api/assets/upload-intents",
            headers={"X-CSRF-Token": csrf},
            json={"project_id": self.project_id, "kind": "source_audio", "content_type": "application/x-msdownload", "size_bytes": 512, "rights_confirmed": True},
        )
        self.assertEqual(invalid.status_code, 422)

        os.environ["MAX_USER_STORAGE_BYTES"] = "100"
        over_quota = await self.owner.post(
            "/api/assets/upload-intents",
            headers={"X-CSRF-Token": csrf},
            json={"project_id": self.project_id, "kind": "source_audio", "content_type": "audio/mpeg", "size_bytes": 512, "rights_confirmed": True},
        )
        self.assertEqual(over_quota.status_code, 413)


    async def test_private_upload_requires_server_enforced_rights_confirmation(self):
        csrf = self.owner.cookies.get("rebirth_csrf")
        response = await self.owner.post(
            "/api/assets/upload-intents",
            headers={"X-CSRF-Token": csrf},
            json={"project_id": self.project_id, "kind": "source_audio", "content_type": "audio/mpeg", "size_bytes": 512, "rights_confirmed": False},
        )
        self.assertEqual(response.status_code, 400)

    async def test_asset_metadata_and_signed_download_are_owner_protected(self):
        metadata = await self.owner.get("/api/assets/" + self.asset_id)
        self.assertEqual(metadata.status_code, 200)
        self.assertNotIn("storage_key", metadata.json())

        download = await self.owner.get("/api/assets/" + self.asset_id + "/download")
        self.assertEqual(download.status_code, 200)
        self.assertEqual(download.json()["expires_in_seconds"], 300)
        self.assertIn("signed", download.json()["url"])

        denied = await self.other.get("/api/assets/" + self.asset_id + "/download")
        self.assertEqual(denied.status_code, 404)


    async def test_other_user_cannot_create_upload_intent_for_foreign_project(self):
        csrf = self.other.cookies.get("rebirth_csrf")
        response = await self.other.post(
            "/api/assets/upload-intents",
            headers={"X-CSRF-Token": csrf},
            json={
                "project_id": self.project_id,
                "kind": "source_audio",
                "content_type": "audio/mpeg",
                "size_bytes": 512,
                "rights_confirmed": True,
            },
        )
        self.assertEqual(response.status_code, 404)
        self.assertNotIn("asset_id", response.json())

    async def test_other_user_cannot_read_foreign_asset_metadata_or_download(self):
        metadata = await self.other.get("/api/assets/" + self.asset_id)
        download = await self.other.get("/api/assets/" + self.asset_id + "/download")
        self.assertEqual(metadata.status_code, 404)
        self.assertEqual(download.status_code, 404)


if __name__ == "__main__":
    unittest.main()


    async def test_other_user_cannot_create_upload_intent_for_foreign_project(self):
        csrf = self.other.cookies.get("rebirth_csrf")
        response = await self.other.post(
            "/api/assets/upload-intents",
            headers={"X-CSRF-Token": csrf},
            json={
                "project_id": self.project_id,
                "kind": "source_audio",
                "content_type": "audio/mpeg",
                "size_bytes": 512,
                "rights_confirmed": True,
            },
        )
        self.assertEqual(response.status_code, 404)
        self.assertNotIn("asset_id", response.json())

    async def test_other_user_cannot_read_foreign_asset_metadata_or_download(self):
        metadata = await self.other.get("/api/assets/" + self.asset_id)
        download = await self.other.get("/api/assets/" + self.asset_id + "/download")
        self.assertEqual(metadata.status_code, 404)
        self.assertEqual(download.status_code, 404)
