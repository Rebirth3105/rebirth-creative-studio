import os
import unittest
import uuid
from urllib.parse import urlsplit
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from fastapi import FastAPI, HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from assets import (
    CONSENT_PURPOSE,
    IMAGE_CONSENT_PURPOSE,
    CONSENT_POLICIES,
    _consent_disclosure,
    create_provider_source_url,
    require_external_media_consent,
    router as assets_router,
)
from auth_routes import _memory_hits, _memory_lock, get_auth_db, router as auth_router
from models import Asset, Base, ConsentRecord, Project, ProviderJob as ProviderJobRecord, User
from worker import ExternalMediaConsentError, _submit_with_consent_lock
from providers import Capability, JobState
from jobs import JobEstimateRequest, _estimate


class ExternalMediaConsentTests(unittest.IsolatedAsyncioTestCase):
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
        self.app.include_router(assets_router)

        def override_db():
            with self.factory() as session:
                yield session

        self.app.dependency_overrides[get_auth_db] = override_db
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app),
            base_url="http://testserver",
        )
        self.env = patch.dict(os.environ, {
            "AUTH_SECRET_KEY": "c" * 48,
            "REGISTRATION_INVITE_CODE": "invite-" + "d" * 32,
            "APP_BASE_URL": "http://testserver",
            "AI_AUDIO_TO_VIDEO_PROVIDER": "runway",
            "AI_IMAGE_TO_VIDEO_PROVIDER": "runway",
        })
        self.env.start()
        csrf = (await self.client.get("/api/auth/csrf")).json()["csrf_token"]
        response = await self.client.post(
            "/api/auth/register",
            headers={"X-CSRF-Token": csrf},
            json={
                "email": "consent-owner@example.com",
                "password": self.TEST_PASSWORD,
                "invite_code": "invite-" + "d" * 32,
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        with self.factory() as db:
            self.user = db.query(User).filter_by(email="consent-owner@example.com").one()
            project = Project(owner_id=self.user.id, title="Consent test", manifest={}, version=1)
            db.add(project)
            db.flush()
            self.project_id = project.id
            self.asset_id = uuid.uuid4()
            db.add(Asset(
                id=self.asset_id,
                owner_id=self.user.id,
                project_id=project.id,
                kind="source_audio",
                storage_key=f"users/{self.user.id}/test/source.wav",
                mime_type="audio/wav",
                size_bytes=4096,
                sha256="a" * 64,
                status="READY",
            ))
            db.commit()

    async def asyncTearDown(self):
        await self.client.aclose()
        self.env.stop()
        Base.metadata.drop_all(self.engine)
        self.engine.dispose()

    async def test_consent_is_provider_asset_and_purpose_scoped_and_revocable(self):
        policy_response = await self.client.get(
            "/api/assets/consent-policies?purpose=audio_to_video"
        )
        self.assertEqual(policy_response.status_code, 200)
        policy = policy_response.json()["providers"][0]
        self.assertEqual(policy["provider"], "runway")
        self.assertEqual(policy["purpose"], CONSENT_PURPOSE)
        self.assertIn("retention", policy)
        self.assertIn("privacy_url", policy)

        with self.factory() as db:
            owner = db.query(User).filter_by(id=self.user.id).one()
            asset = db.query(Asset).filter_by(id=self.asset_id).one()
            with self.assertRaises(HTTPException) as missing:
                require_external_media_consent(db, owner, asset, "runway", CONSENT_PURPOSE)
            self.assertEqual(missing.exception.status_code, 403)

        csrf = self.client.cookies.get("rebirth_csrf")
        granted = await self.client.post(
            "/api/assets/consents",
            headers={"X-CSRF-Token": csrf},
            json={
                "asset_id": str(self.asset_id),
                "provider": "runway",
                "purpose": CONSENT_PURPOSE,
                "consent_text_version": policy["consent_text_version"],
                "rights_confirmed": True,
                "authorize_external_processing": True,
            },
        )
        self.assertEqual(granted.status_code, 200, granted.text)
        consent_id = granted.json()["id"]

        audio_job = JobEstimateRequest(
            project_id=str(self.project_id), provider="runway",
            capability="audio_to_video",
            payload={"source_asset_id": str(self.asset_id), "prompt": "cinematic scenes"},
        )
        with self.factory() as db:
            owner = db.query(User).filter_by(id=self.user.id).one()
            with self.assertRaises(HTTPException) as unavailable:
                await _estimate(audio_job, owner, db)
            self.assertEqual(unavailable.exception.status_code, 409)

        with self.factory() as db:
            owner = db.query(User).filter_by(id=self.user.id).one()
            asset = db.query(Asset).filter_by(id=self.asset_id).one()
            require_external_media_consent(db, owner, asset, "runway", CONSENT_PURPOSE)
            with self.assertRaises(HTTPException) as other_provider:
                require_external_media_consent(db, owner, asset, "openai", CONSENT_PURPOSE)
            self.assertEqual(other_provider.exception.status_code, 403)
            other_asset = Asset(
                id=uuid.uuid4(), owner_id=self.user.id, project_id=self.project_id,
                kind="source_audio", storage_key="users/other.wav", mime_type="audio/wav",
                size_bytes=100, sha256="b" * 64, status="READY",
            )
            db.add(other_asset)
            db.flush()
            with self.assertRaises(HTTPException) as wrong_asset:
                require_external_media_consent(db, owner, other_asset, "runway", CONSENT_PURPOSE)
            self.assertEqual(wrong_asset.exception.status_code, 403)

        revoked = await self.client.post(
            f"/api/assets/consents/{consent_id}/revoke",
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(revoked.status_code, 200, revoked.text)
        self.assertTrue(revoked.json()["revoked"])
        with self.factory() as db:
            owner = db.query(User).filter_by(id=self.user.id).one()
            asset = db.query(Asset).filter_by(id=self.asset_id).one()
            with self.assertRaises(HTTPException) as after_revoke:
                require_external_media_consent(db, owner, asset, "runway", CONSENT_PURPOSE)
            self.assertEqual(after_revoke.exception.status_code, 403)

    async def test_audio_to_video_job_estimate_is_blocked_without_exact_consent(self):
        body = JobEstimateRequest(
            project_id=str(self.project_id),
            provider="runway",
            capability="audio_to_video",
            payload={"source_asset_id": str(self.asset_id), "prompt": "cinematic scenes"},
        )
        with self.factory() as db:
            owner = db.query(User).filter_by(id=self.user.id).one()
            with self.assertRaises(HTTPException) as blocked:
                await _estimate(body, owner, db)
            self.assertEqual(blocked.exception.status_code, 403)

    async def test_consent_requires_both_explicit_authorization_and_rights(self):
        policy = _consent_disclosure("runway")
        csrf = self.client.cookies.get("rebirth_csrf")
        response = await self.client.post(
            "/api/assets/consents",
            headers={"X-CSRF-Token": csrf},
            json={
                "asset_id": str(self.asset_id),
                "provider": "runway",
                "purpose": CONSENT_PURPOSE,
                "consent_text_version": policy["consent_text_version"],
                "rights_confirmed": True,
                "authorize_external_processing": False,
            },
        )
        self.assertEqual(response.status_code, 400)

    async def test_worker_rechecks_consent_before_each_provider_transfer(self):
        policy = _consent_disclosure("runway")
        csrf = self.client.cookies.get("rebirth_csrf")
        granted = await self.client.post(
            "/api/assets/consents",
            headers={"X-CSRF-Token": csrf},
            json={
                "asset_id": str(self.asset_id), "provider": "runway",
                "purpose": CONSENT_PURPOSE,
                "consent_text_version": policy["consent_text_version"],
                "rights_confirmed": True, "authorize_external_processing": True,
            },
        )
        self.assertEqual(granted.status_code, 200, granted.text)
        with self.factory() as db:
            job = ProviderJobRecord(
                owner_id=self.user.id, project_id=self.project_id,
                provider="runway", capability="audio_to_video", state="RUNNING",
                idempotency_key="worker-consent-check",
                request_json={"source_asset_id": str(self.asset_id)},
                estimated_cost=Decimal("0.01"),
                cost_approved_at=datetime.now(timezone.utc),
            )
            db.add(job)
            db.commit()
            job_id = job.id

        class StubAdapter:
            def __init__(self):
                self.calls = 0

            async def submit(self, capability, payload):
                self.calls += 1
                return SimpleNamespace(provider_job_id='fake-task', state=JobState.QUEUED, progress=0, result=None)

        adapter = StubAdapter()
        submitted = await _submit_with_consent_lock(
            job_id, adapter, Capability.AUDIO_TO_VIDEO,
            {"source_asset_id": str(self.asset_id)}, self.factory,
        )
        self.assertEqual(submitted.provider_job_id, 'fake-task')
        self.assertEqual(adapter.calls, 1)

        revoked = await self.client.post(
            f"/api/assets/consents/{granted.json()['id']}/revoke",
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(revoked.status_code, 200)
        with self.assertRaises(ExternalMediaConsentError):
            await _submit_with_consent_lock(
                job_id, adapter, __import__("providers").Capability.AUDIO_TO_VIDEO,
                {"source_asset_id": str(self.asset_id)}, self.factory,
            )
        self.assertEqual(adapter.calls, 1)

    async def test_image_consent_is_separate_and_bound_to_source_image(self):
        policy_response = await self.client.get(
            "/api/assets/consent-policies?purpose=image_to_video"
        )
        self.assertEqual(policy_response.status_code, 200)
        policy = policy_response.json()["providers"][0]
        self.assertEqual(policy["purpose"], IMAGE_CONSENT_PURPOSE)
        self.assertIn("source image", policy["consent_text"].lower())

        with self.factory() as db:
            image = Asset(
                id=uuid.uuid4(), owner_id=self.user.id, project_id=self.project_id,
                kind="source_image",
                storage_key=f"users/{self.user.id}/test/source.jpg",
                mime_type="image/jpeg", size_bytes=2048,
                sha256="c" * 64, status="READY",
            )
            db.add(image); db.commit()
            image_id = image.id
            owner = db.query(User).filter_by(id=self.user.id).one()
            with self.assertRaises(HTTPException) as no_consent:
                require_external_media_consent(db, owner, image, "runway", IMAGE_CONSENT_PURPOSE)
            self.assertEqual(no_consent.exception.status_code, 403)

        csrf = self.client.cookies.get("rebirth_csrf")
        granted = await self.client.post(
            "/api/assets/consents",
            headers={"X-CSRF-Token": csrf},
            json={
                "asset_id": str(image_id), "provider": "runway",
                "purpose": IMAGE_CONSENT_PURPOSE,
                "consent_text_version": policy["consent_text_version"],
                "rights_confirmed": True, "authorize_external_processing": True,
            },
        )
        self.assertEqual(granted.status_code, 200, granted.text)
        with self.factory() as db:
            owner = db.query(User).filter_by(id=self.user.id).one()
            image = db.query(Asset).filter_by(id=image_id).one()
            require_external_media_consent(db, owner, image, "runway", IMAGE_CONSENT_PURPOSE)
            with self.assertRaises(HTTPException) as wrong_purpose:
                require_external_media_consent(db, owner, image, "runway", CONSENT_PURPOSE)
            self.assertEqual(wrong_purpose.exception.status_code, 404)
            audio = db.query(Asset).filter_by(id=self.asset_id).one()
            with self.assertRaises(HTTPException) as wrong_media:
                require_external_media_consent(db, owner, audio, "runway", IMAGE_CONSENT_PURPOSE)
            self.assertEqual(wrong_media.exception.status_code, 404)

    async def test_image_to_video_job_estimate_is_blocked_without_exact_consent(self):
        with self.factory() as db:
            image = Asset(
                owner_id=self.user.id, project_id=self.project_id,
                kind="source_image", storage_key="users/private/image.jpg",
                mime_type="image/jpeg", size_bytes=2048,
                sha256="f" * 64, status="READY",
            )
            db.add(image); db.commit(); image_id = image.id
            owner = db.query(User).filter_by(id=self.user.id).one()
            body = JobEstimateRequest(
                project_id=str(self.project_id), provider="runway",
                capability="image_to_video",
                payload={"source_asset_id": str(image_id), "promptText": "slow camera move", "duration": 5, "ratio": "1280:720"},
            )
            with self.assertRaises(HTTPException) as blocked:
                await _estimate(body, owner, db)
            self.assertEqual(blocked.exception.status_code, 403)

    async def test_worker_submits_image_proxy_only_after_exact_consent(self):
        with self.factory() as db:
            image = Asset(
                owner_id=self.user.id, project_id=self.project_id,
                kind="source_image", storage_key=f"users/{self.user.id}/image.jpg",
                mime_type="image/jpeg", size_bytes=2048,
                sha256="e" * 64, status="READY",
            )
            db.add(image); db.flush()
            policy = _consent_disclosure("runway", IMAGE_CONSENT_PURPOSE)
            consent = ConsentRecord(
                owner_id=self.user.id, asset_id=image.id, provider="runway",
                purpose=IMAGE_CONSENT_PURPOSE,
                consent_text_version=policy["consent_text_version"],
                consent_text_sha256=policy["consent_text_sha256"],
                rights_confirmed=True,
            )
            db.add(consent)
            job = ProviderJobRecord(
                owner_id=self.user.id, project_id=self.project_id,
                provider="runway", capability="image_to_video", state="RUNNING",
                idempotency_key="worker-image-consent-check",
                request_json={"source_asset_id": str(image.id)},
                estimated_cost=Decimal("0.25"),
                cost_approved_at=datetime.now(timezone.utc),
            )
            db.add(job); db.commit()
            job_id = job.id
        class StubAdapter:
            def __init__(self): self.payload = None
            async def submit(self, capability, payload):
                self.payload = dict(payload)
                return SimpleNamespace(provider_job_id="image-task", state=JobState.QUEUED, progress=0, result=None)
        adapter = StubAdapter()
        with patch.dict(os.environ, {"APP_BASE_URL": "https://studio.example"}):
            submitted = await _submit_with_consent_lock(
                job_id, adapter, Capability.IMAGE_TO_VIDEO,
                {"source_asset_id": str(image.id), "promptText": "slow camera move", "duration": 5, "ratio": "1280:720"},
                self.factory,
            )
        self.assertEqual(submitted.provider_job_id, "image-task")
        self.assertTrue(adapter.payload["_source_image_url"].startswith(
            "https://studio.example/api/assets/provider-media/"
        ))
        self.assertIn("consent_id=", adapter.payload["_source_image_url"])
        self.assertNotIn("storage_key", adapter.payload)

    async def test_provider_image_url_supports_signed_head_and_get(self):
        image_bytes = b"\xff\xd8\xff" + b"image-data"
        with self.factory() as db:
            image = Asset(
                owner_id=self.user.id, project_id=self.project_id,
                kind="source_image", storage_key=f"users/{self.user.id}/image.jpg",
                mime_type="image/jpeg", size_bytes=len(image_bytes),
                sha256="d" * 64, status="READY",
            )
            db.add(image); db.flush(); image_id = image.id
            policy = _consent_disclosure("runway", IMAGE_CONSENT_PURPOSE)
            consent = ConsentRecord(
                owner_id=self.user.id, asset_id=image.id, provider="runway",
                purpose=IMAGE_CONSENT_PURPOSE,
                consent_text_version=policy["consent_text_version"],
                consent_text_sha256=policy["consent_text_sha256"],
                rights_confirmed=True,
            )
            db.add(consent); db.commit(); consent_id = consent.id

        class FakeBody:
            def read(self, size=-1): return image_bytes[:size]
            def close(self): pass
        class FakeClient:
            def get_object(self, **kwargs): return {"Body": FakeBody()}
        class FakeStorage:
            def __init__(self):
                self.config = SimpleNamespace(bucket="private")
                self.client = FakeClient()
            def head(self, key):
                return {"size_bytes": len(image_bytes), "content_type": "image/jpeg"}

        with patch.dict(os.environ, {
            "APP_BASE_URL": "https://studio.example",
            "AUTH_SECRET_KEY": "c" * 48,
        }), patch("assets.S3MediaStorage", FakeStorage):
            signed = create_provider_source_url(image_id, consent_id)
            parsed = urlsplit(signed)
            path = parsed.path + "?" + parsed.query
            head = await self.client.head(path)
            self.assertEqual(head.status_code, 200)
            self.assertEqual(head.headers.get("content-length"), str(len(image_bytes)))
            fetched = await self.client.get(path)
            self.assertEqual(fetched.status_code, 200)
            self.assertEqual(fetched.content, image_bytes)
            denied = await self.client.get(path.replace("signature=", "signature=bad", 1))
            self.assertEqual(denied.status_code, 403)
            with self.factory() as db:
                current_consent = db.query(ConsentRecord).filter_by(id=consent_id).one()
                current_consent.revoked_at = datetime.now(timezone.utc)
                db.commit()
            revoked = await self.client.head(path)
            self.assertEqual(revoked.status_code, 403)

    async def test_disclosure_hash_covers_provider_data_and_retention_details(self):
        original = _consent_disclosure("runway")["consent_text_sha256"]
        with patch.dict(CONSENT_POLICIES["runway"], {"retention": "Changed retention terms."}):
            changed = _consent_disclosure("runway")["consent_text_sha256"]
        self.assertNotEqual(original, changed)

    async def test_policy_unavailable_when_no_audio_video_provider_configured(self):
        with patch.dict(os.environ, {"AI_AUDIO_TO_VIDEO_PROVIDER": ""}):
            response = await self.client.get("/api/assets/consent-policies")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["providers"], [])


if __name__ == "__main__":
    unittest.main()
