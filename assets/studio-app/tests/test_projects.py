import os
import unittest
from unittest.mock import patch

import httpx
from fastapi import FastAPI
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from auth_routes import _memory_hits, _memory_lock, get_auth_db, router as auth_router
from models import Base
from projects import router as projects_router


class ProjectOwnershipTests(unittest.IsolatedAsyncioTestCase):
    TEST_PASSWORD = "p" * 16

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

        def override_db():
            with self.factory() as session:
                yield session

        self.app.dependency_overrides[get_auth_db] = override_db
        transport = httpx.ASGITransport(app=self.app)
        self.client_a = httpx.AsyncClient(transport=transport, base_url="http://testserver")
        self.client_b = httpx.AsyncClient(transport=transport, base_url="http://testserver")
        self.env = patch.dict(os.environ, {
            "AUTH_SECRET_KEY": "c" * 48,
            "REGISTRATION_INVITE_CODE": "invite-" + "d" * 32,
            "APP_BASE_URL": "http://testserver",
        })
        self.env.start()
        await self._register(self.client_a, "owner-a@example.com")
        await self._register(self.client_b, "owner-b@example.com")

    async def asyncTearDown(self):
        await self.client_a.aclose()
        await self.client_b.aclose()
        self.env.stop()
        Base.metadata.drop_all(self.engine)
        self.engine.dispose()

    async def _register(self, client, email):
        csrf = (await client.get("/api/auth/csrf")).json()["csrf_token"]
        response = await client.post(
            "/api/auth/register",
            headers={"X-CSRF-Token": csrf},
            json={
                "email": email,
                "password": self.TEST_PASSWORD,
                "invite_code": "invite-" + "d" * 32,
            },
        )
        self.assertEqual(response.status_code, 200, response.text)

    async def test_projects_are_persistent_and_owner_isolated(self):
        csrf = self.client_a.cookies.get("rebirth_csrf")
        created = await self.client_a.post(
            "/api/projects",
            headers={"X-CSRF-Token": csrf},
            json={
                "title": "Local project backup",
                "manifest": {
                    "name": "Local project backup",
                    "lyrics": "A complete song draft",
                    "tracks": [{"name": "guide.wav", "type": "audio", "duration": 12}],
                },
            },
        )
        self.assertEqual(created.status_code, 200, created.text)
        project_id = created.json()["id"]

        own = await self.client_a.get(f"/api/projects/{project_id}")
        self.assertEqual(own.status_code, 200)
        self.assertEqual(own.json()["manifest"]["lyrics"], "A complete song draft")
        self.assertEqual(own.json()["version"], 1)

        csrf = self.client_a.cookies.get("rebirth_csrf")
        updated = await self.client_a.put(
            f"/api/projects/{project_id}",
            headers={"X-CSRF-Token": csrf},
            json={
                "title": "Updated project",
                "expected_version": 1,
                "manifest": {"lyrics": "Revised lyrics"},
            },
        )
        self.assertEqual(updated.status_code, 200, updated.text)
        self.assertEqual(updated.json()["version"], 2)

        stale = await self.client_a.put(
            f"/api/projects/{project_id}",
            headers={"X-CSRF-Token": csrf},
            json={
                "title": "Stale overwrite",
                "expected_version": 1,
                "manifest": {"lyrics": "Must not overwrite"},
            },
        )
        self.assertEqual(stale.status_code, 409)

        versions = await self.client_a.get(f"/api/projects/{project_id}/versions")
        self.assertEqual([item["version"] for item in versions.json()["versions"]], [2, 1])
        original = await self.client_a.get(f"/api/projects/{project_id}/versions/1")
        self.assertEqual(original.json()["manifest"]["lyrics"], "A complete song draft")

        restored = await self.client_a.post(
            f"/api/projects/{project_id}/restore/1",
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(restored.status_code, 200)
        self.assertEqual(restored.json()["version"], 3)
        self.assertEqual(restored.json()["manifest"]["lyrics"], "A complete song draft")

        other_user = await self.client_b.get(f"/api/projects/{project_id}")
        self.assertEqual(other_user.status_code, 404)

        listing = await self.client_a.get("/api/projects")
        self.assertEqual(len(listing.json()["projects"]), 1)

        csrf = self.client_a.cookies.get("rebirth_csrf")
        imported = await self.client_a.post(
            "/api/projects/import-local",
            headers={"X-CSRF-Token": csrf},
            json={"title": "Imported copy", "manifest": {"lyrics": "Preserved local data"}},
        )
        self.assertEqual(imported.status_code, 200)
        self.assertNotEqual(imported.json()["id"], project_id)
        self.assertEqual(len((await self.client_a.get("/api/projects")).json()["projects"]), 2)

    async def test_cloud_manifest_rejects_browser_only_media_urls(self):
        csrf = self.client_a.cookies.get("rebirth_csrf")
        response = await self.client_a.post(
            "/api/projects",
            headers={"X-CSRF-Token": csrf},
            json={"title": "Invalid", "manifest": {"tracks": [{"url": "blob:https://example.test/id"}]}},
        )
        self.assertEqual(response.status_code, 422)


if __name__ == "__main__":
    unittest.main()
