"""Worker-side render authorization tests.

These tests bypass HTTP routes deliberately: a queued job must re-check ownership
and project association even if its request payload or database rows are tampered
with after submission.
"""
import unittest
import uuid
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from models import Asset, Base, Project, ProviderJob, User
from worker import process_render_job


class RenderWorkerOwnershipTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)
        self.factory = sessionmaker(bind=self.engine, expire_on_commit=False)
        self.owner_id = uuid.uuid4()
        self.foreign_owner_id = uuid.uuid4()
        self.project_id = uuid.uuid4()
        self.foreign_project_id = uuid.uuid4()
        self.job_id = uuid.uuid4()
        self.foreign_asset_id = uuid.uuid4()
        with self.factory() as db:
            db.add_all([
                User(id=self.owner_id, email="render-owner@example.com", password_hash="x"),
                User(id=self.foreign_owner_id, email="render-other@example.com", password_hash="x"),
            ])
            db.add_all([
                Project(id=self.project_id, owner_id=self.owner_id, title="Owner project", manifest={}),
                Project(id=self.foreign_project_id, owner_id=self.foreign_owner_id, title="Other project", manifest={}),
            ])
            db.add(Asset(
                id=self.foreign_asset_id,
                owner_id=self.foreign_owner_id,
                project_id=self.foreign_project_id,
                kind="source_video",
                storage_key=(
                    f"users/{self.foreign_owner_id}/projects/{self.foreign_project_id}/"
                    f"source_video/{uuid.uuid4().hex}.mp4"
                ),
                mime_type="video/mp4",
                size_bytes=1024,
                sha256="a" * 64,
                status="READY",
                metadata_json={},
            ))
            db.add(ProviderJob(
                id=self.job_id,
                owner_id=self.owner_id,
                project_id=self.project_id,
                provider="ffmpeg",
                capability="video_render",
                state="QUEUED",
                idempotency_key="cross-account-worker-test",
                request_json={"asset_ids": [str(self.foreign_asset_id)]},
                result_json={},
            ))
            db.commit()

    def tearDown(self):
        Base.metadata.drop_all(self.engine)
        self.engine.dispose()

    def test_worker_rejects_foreign_owner_asset_before_storage_access(self):
        with patch("worker._get_worker_engine", return_value=self.engine), \
             patch("worker.S3MediaStorage") as storage:
            result = process_render_job(str(self.job_id))

        self.assertEqual(result, "FAILED")
        storage.assert_not_called()
        with self.factory() as db:
            job = db.get(ProviderJob, self.job_id)
            self.assertEqual(job.state, "FAILED")
            self.assertEqual(job.error_code, "render_source_unavailable")
            self.assertIsNone(job.result_asset_id)

    def test_worker_rejects_asset_from_different_project_even_for_same_owner(self):
        same_owner_other_project_asset_id = uuid.uuid4()
        same_owner_other_project_id = uuid.uuid4()
        with self.factory() as db:
            db.add(Project(
                id=same_owner_other_project_id,
                owner_id=self.owner_id,
                title="Second owner project",
                manifest={},
            ))
            db.add(Asset(
                id=same_owner_other_project_asset_id,
                owner_id=self.owner_id,
                project_id=same_owner_other_project_id,
                kind="source_video",
                storage_key=(
                    f"users/{self.owner_id}/projects/{same_owner_other_project_id}/"
                    f"source_video/{uuid.uuid4().hex}.mp4"
                ),
                mime_type="video/mp4",
                size_bytes=1024,
                sha256="b" * 64,
                status="READY",
                metadata_json={},
            ))
            job = db.get(ProviderJob, self.job_id)
            job.request_json = {"asset_ids": [str(same_owner_other_project_asset_id)]}
            db.commit()

        with patch("worker._get_worker_engine", return_value=self.engine), \
             patch("worker.S3MediaStorage") as storage:
            result = process_render_job(str(self.job_id))

        self.assertEqual(result, "FAILED")
        storage.assert_not_called()
        with self.factory() as db:
            job = db.get(ProviderJob, self.job_id)
            self.assertEqual(job.error_code, "render_source_unavailable")


if __name__ == "__main__":
    unittest.main()
