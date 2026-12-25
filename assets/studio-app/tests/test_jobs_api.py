import uuid
import os
import unittest
from unittest.mock import patch

import httpx
from fastapi import FastAPI
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from auth_routes import _memory_hits, _memory_lock, get_auth_db, router as auth_router
from jobs import router as jobs_router
from models import Asset, Base, User
from projects import router as projects_router
from providers import Capability, ProviderHealth


class FakeRunwayAdapter:
    provider_id = "runway"
    capabilities = frozenset({Capability.TEXT_TO_VIDEO})

    async def health_check(self):
        return ProviderHealth(True, "test provider healthy")


class FakeStorage:
    def assert_ready(self):
        return None


class FakeRegistry:
    def __init__(self):
        self.adapter = FakeRunwayAdapter()

    def get_adapter(self, provider_id):
        return self.adapter if provider_id == "runway" else None

    def status(self):
        return [{
            "capability": "text_to_video",
            "provider": "runway",
            "state": "configured_unverified",
        }]


class ProviderJobApiTests(unittest.IsolatedAsyncioTestCase):
    TEST_PASSWORD = "p" * 16
    INVITE = "invite-" + "e" * 32

    async def asyncSetUp(self):
        with _memory_lock:
            _memory_hits.clear()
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
        self.app.include_router(jobs_router)

        def override_db():
            with self.factory() as session:
                yield session

        self.app.dependency_overrides[get_auth_db] = override_db
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app),
            base_url="http://testserver",
        )
        self.env = patch.dict(os.environ, {
            "AUTH_SECRET_KEY": "f" * 48,
            "REGISTRATION_INVITE_CODE": self.INVITE,
            "APP_BASE_URL": "http://testserver",
            "AI_VIDEO_PROVIDER": "runway",
            "AI_VIDEO_API_KEY": "x" * 32,
            "AI_COST_ESTIMATE_MARGIN": "1.2",
            "AI_USER_DAILY_BUDGET_USD": "10.00",
            "MAX_USER_STORAGE_BYTES": "2000000000",
        })
        self.env.start()
        self.registry_patch = patch("jobs.build_provider_registry", return_value=FakeRegistry())
        self.registry_patch.start()
        self.queue_patch = patch("jobs.enqueue_provider_job")
        self.enqueue = self.queue_patch.start()
        self.render_queue_patch = patch("jobs.enqueue_render_job")
        self.enqueue_render = self.render_queue_patch.start()
        self.storage_patch = patch("jobs.S3MediaStorage", return_value=FakeStorage())
        self.storage_patch.start()
        csrf = (await self.client.get("/api/auth/csrf")).json()["csrf_token"]
        registered = await self.client.post(
            "/api/auth/register",
            headers={"X-CSRF-Token": csrf},
            json={"email": "job-owner@example.com", "password": self.TEST_PASSWORD, "invite_code": self.INVITE},
        )
        self.assertEqual(registered.status_code, 200, registered.text)
        self.csrf = self.client.cookies.get("rebirth_csrf")
        created = await self.client.post(
            "/api/projects",
            headers={"X-CSRF-Token": self.csrf},
            json={"title": "Video project", "manifest": {"name": "Video project"}},
        )
        self.assertEqual(created.status_code, 200, created.text)
        self.project_id = created.json()["id"]

    async def asyncTearDown(self):
        self.registry_patch.stop()
        self.queue_patch.stop()
        self.render_queue_patch.stop()
        self.storage_patch.stop()
        await self.client.aclose()
        self.env.stop()
        Base.metadata.drop_all(self.engine)
        self.engine.dispose()

    def _payload(self):
        return {
            "project_id": self.project_id,
            "provider": "runway",
            "capability": "text_to_video",
            "payload": {
                "promptText": "A cinematic sunset over the ocean",
                "duration": 5,
                "resolution": "720p",
                "ratio": "16:9",
            },
        }

    async def test_postgres_submission_lock_serializes_budget_reservations(self):
        from unittest.mock import Mock
        from jobs import _lock_submission_budget
        import uuid

        owner_id = uuid.uuid4()
        db = Mock()
        db.get_bind.return_value.dialect.name = "postgresql"
        db.query.return_value.filter.return_value.with_for_update.return_value.first.return_value = (owner_id,)

        _lock_submission_budget(owner_id, db)

        db.execute.assert_called_once()
        statement = str(db.execute.call_args.args[0])
        self.assertIn("pg_advisory_xact_lock", statement)
        db.query.assert_called_once()
        db.query.return_value.filter.return_value.with_for_update.assert_called_once()

    async def test_estimate_confirmation_submission_status_and_cancel(self):
        estimated = await self.client.post("/api/jobs/estimate", json=self._payload())
        self.assertEqual(estimated.status_code, 200, estimated.text)
        self.assertEqual(estimated.json()["estimated_cost_usd"], "0.3600")

        body = {
            **self._payload(),
            "confirm_cost": True,
            "confirmed_cost_usd": "0.3600",
            "idempotency_key": "job-request-001",
        }
        created = await self.client.post(
            "/api/jobs", headers={"X-CSRF-Token": self.csrf}, json=body
        )
        self.assertEqual(created.status_code, 200, created.text)
        self.assertEqual(created.json()["state"], "QUEUED")
        self.enqueue.assert_called_once()

        duplicate = await self.client.post(
            "/api/jobs", headers={"X-CSRF-Token": self.csrf}, json=body
        )
        self.assertEqual(duplicate.status_code, 200)
        self.assertEqual(duplicate.json()["id"], created.json()["id"])
        self.enqueue.assert_called_once()

        status = await self.client.get("/api/jobs/" + created.json()["id"])
        self.assertEqual(status.status_code, 200)
        self.assertEqual(status.json()["estimated_cost_usd"], "0.3600")

        cancelled = await self.client.post(
            "/api/jobs/" + created.json()["id"] + "/cancel",
            headers={"X-CSRF-Token": self.csrf},
        )
        self.assertEqual(cancelled.status_code, 200)
        self.assertEqual(cancelled.json()["state"], "CANCELLED")


    async def test_durable_render_requires_owned_verified_assets_and_is_idempotent(self):
        import uuid
        with self.factory() as db:
            owner = db.query(User).filter(User.email == "job-owner@example.com").first()
            asset = Asset(
                owner_id=owner.id,
                project_id=uuid.UUID(self.project_id),
                kind="source_video",
                storage_key=f"users/{owner.id}/projects/{self.project_id}/source_video/source.mp4",
                mime_type="video/mp4",
                size_bytes=1024,
                sha256="a" * 64,
                status="READY",
                metadata_json={},
            )
            db.add(asset)
            db.commit()
            asset_id = str(asset.id)

        body = {
            "project_id": self.project_id,
            "asset_ids": [asset_id],
            "idempotency_key": "render-request-001",
        }
        created = await self.client.post(
            "/api/jobs/renders", headers={"X-CSRF-Token": self.csrf}, json=body
        )
        self.assertEqual(created.status_code, 200, created.text)
        self.assertEqual(created.json()["provider"], "ffmpeg")
        self.assertEqual(created.json()["capability"], "video_render")
        self.assertEqual(created.json()["state"], "QUEUED")
        self.enqueue_render.assert_called_once_with(created.json()["id"])

        duplicate = await self.client.post(
            "/api/jobs/renders", headers={"X-CSRF-Token": self.csrf}, json=body
        )
        self.assertEqual(duplicate.status_code, 200, duplicate.text)
        self.assertEqual(duplicate.json()["id"], created.json()["id"])
        self.enqueue_render.assert_called_once()

        os.environ["MAX_ACTIVE_PROVIDER_JOBS_PER_USER"] = "1"
        second_body = {**body, "idempotency_key": "render-request-002"}
        over_limit = await self.client.post(
            "/api/jobs/renders", headers={"X-CSRF-Token": self.csrf}, json=second_body
        )
        self.assertEqual(over_limit.status_code, 429, over_limit.text)
        self.enqueue_render.assert_called_once()

        status = await self.client.get("/api/jobs/" + created.json()["id"])
        self.assertEqual(status.status_code, 200)
        self.assertEqual(status.json()["capability"], "video_render")

        cancelled = await self.client.post(
            "/api/jobs/" + created.json()["id"] + "/cancel",
            headers={"X-CSRF-Token": self.csrf},
        )
        self.assertEqual(cancelled.status_code, 200)
        self.assertEqual(cancelled.json()["state"], "CANCELLED")

    async def test_durable_render_rejects_unowned_or_missing_source_assets(self):
        body = {
            "project_id": self.project_id,
            "asset_ids": [str(uuid.uuid4())],
            "idempotency_key": "render-request-002",
        }
        response = await self.client.post(
            "/api/jobs/renders", headers={"X-CSRF-Token": self.csrf}, json=body
        )
        self.assertEqual(response.status_code, 404)
        self.enqueue_render.assert_not_called()

    async def test_user_budget_and_active_job_quota_are_enforced(self):
        body = {
            **self._payload(),
            "confirm_cost": True,
            "confirmed_cost_usd": "0.3600",
            "idempotency_key": "budget-test-001",
        }
        os.environ["AI_USER_DAILY_BUDGET_USD"] = "0.10"
        over_budget = await self.client.post(
            "/api/jobs", headers={"X-CSRF-Token": self.csrf}, json=body
        )
        self.assertEqual(over_budget.status_code, 429)

        os.environ["AI_USER_DAILY_BUDGET_USD"] = "10.00"
        os.environ["MAX_ACTIVE_PROVIDER_JOBS_PER_USER"] = "1"
        first = await self.client.post(
            "/api/jobs", headers={"X-CSRF-Token": self.csrf}, json=body
        )
        self.assertEqual(first.status_code, 200, first.text)
        body["idempotency_key"] = "budget-test-002"
        second = await self.client.post(
            "/api/jobs", headers={"X-CSRF-Token": self.csrf}, json=body
        )
        self.assertEqual(second.status_code, 429)


    async def test_media_generation_reserves_storage_before_paid_submission(self):
        os.environ["MAX_USER_STORAGE_BYTES"] = "1000"
        body = {
            **self._payload(),
            "confirm_cost": True,
            "confirmed_cost_usd": "0.3600",
            "idempotency_key": "storage-reservation-001",
        }
        response = await self.client.post(
            "/api/jobs", headers={"X-CSRF-Token": self.csrf}, json=body
        )
        self.assertEqual(response.status_code, 413)
        self.enqueue.assert_not_called()

    async def test_cost_confirmation_is_mandatory_and_must_match_server_estimate(self):
        body = {
            **self._payload(),
            "confirm_cost": False,
            "confirmed_cost_usd": "0.3600",
        }
        denied = await self.client.post(
            "/api/jobs", headers={"X-CSRF-Token": self.csrf}, json=body
        )
        self.assertEqual(denied.status_code, 400)
        body["confirm_cost"] = True
        body["confirmed_cost_usd"] = "0.0100"
        mismatch = await self.client.post(
            "/api/jobs", headers={"X-CSRF-Token": self.csrf}, json=body
        )
        self.assertEqual(mismatch.status_code, 409)


if __name__ == "__main__":
    unittest.main()
