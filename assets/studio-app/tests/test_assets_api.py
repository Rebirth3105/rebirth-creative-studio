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
from models import Asset, Base
from projects import router as projects_router


class FakeStorage:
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


if __name__ == "__main__":
    unittest.main()
