import asyncio
import unittest
import uuid
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import transcription_worker
from models import Asset, Base, ConsentRecord, Project, Transcript, TranscriptionJob, User


class TranscriptionWorkerTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        self.factory = sessionmaker(bind=self.engine, expire_on_commit=False)
        with self.factory() as db:
            self.user = User(email="worker@example.com", password_hash="not-a-real-password-hash")
            db.add(self.user)
            db.flush()
            self.project = Project(owner_id=self.user.id, title="Worker test", manifest={})
            db.add(self.project)
            db.flush()
            self.asset = Asset(
                owner_id=self.user.id, project_id=self.project.id, kind="speech_audio",
                storage_key="private/test.wav", mime_type="audio/wav", size_bytes=2048,
                sha256="a" * 64, status="READY", metadata_json={"original_filename": "test.wav"},
            )
            db.add(self.asset)
            db.flush()
            self.consent = ConsentRecord(
                owner_id=self.user.id, asset_id=self.asset.id, provider="elevenlabs",
                purpose="speech_processing", consent_text_version="test-v1",
                consent_text_sha256="b" * 64, rights_confirmed=True,
            )
            db.add(self.consent)
            self.task = TranscriptionJob(
                owner_id=self.user.id, project_id=self.project.id, asset_id=self.asset.id,
                operation="transcribe", state="QUEUED", idempotency_key="worker-test-1",
                progress=0, result_json={"estimated_cost_usd": "0.10", "duration_seconds": 2.0},
            )
            db.add(self.task)
            db.commit()
            self.task_id = str(self.task.id)
            self.asset_id = self.asset.id
            self.user_id = self.user.id
            self.project_id = self.project.id
        self.factory_patch = patch.object(transcription_worker, "_factory", return_value=self.factory)
        self.factory_patch.start()
        self.storage_patch = patch.object(transcription_worker, "_read_source", return_value=b"RIFF" + b"0" * 4 + b"WAVE" + b"0" * 64)
        self.storage_patch.start()
        self.key_patch = patch.object(transcription_worker, "_api_key", return_value="test-key")
        self.key_patch.start()

    def tearDown(self):
        patch.stopall()
        Base.metadata.drop_all(self.engine)
        self.engine.dispose()

    def test_transcription_task_persists_result_and_terminal_state(self):
        async def fake_post(*args, **kwargs):
            return {
                "text": "hello world",
                "language_code": "en",
                "language_probability": 0.99,
                "words": [
                    {"text": "hello", "start": 0, "end": 0.4},
                    {"text": "world", "start": 0.5, "end": 0.9},
                ],
            }

        with patch.object(transcription_worker, "_provider_post", side_effect=fake_post):
            self.assertEqual(transcription_worker.process_transcription_job(self.task_id), "COMPLETED")
        with self.factory() as db:
            task = db.query(TranscriptionJob).filter_by(id=uuid.UUID(self.task_id)).one()
            transcript = db.query(Transcript).filter_by(id=task.transcript_id).one()
            self.assertEqual(task.state, "COMPLETED")
            self.assertEqual(task.progress, 100)
            self.assertEqual(transcript.text, "hello world")
            self.assertEqual(len(transcript.words_json), 2)

    def test_alignment_task_persists_timed_words(self):
        with self.factory() as db:
            transcript = Transcript(
                owner_id=self.user_id, project_id=self.project_id, asset_id=self.asset_id,
                provider="elevenlabs", model="scribe_v2", text="hello world",
                words_json=[], characters_json=[],
            )
            db.add(transcript)
            db.flush()
            task = TranscriptionJob(
                owner_id=self.user_id, project_id=self.project_id, asset_id=self.asset_id,
                transcript_id=transcript.id, operation="align", state="QUEUED",
                idempotency_key="alignment-test-1", progress=0, result_json={"estimated_cost_usd": "0.10", "duration_seconds": 2.0},
            )
            db.add(task)
            db.commit()
            task_id = str(task.id)
            transcript_id = transcript.id

        async def fake_post(*args, **kwargs):
            return {
                "words": [
                    {"text": "hello", "start": 0, "end": 0.4},
                    {"text": "world", "start": 0.5, "end": 0.9},
                ],
                "characters": [{"text": "h", "start": 0, "end": 0.1}],
                "loss": 0.02,
            }

        with patch.object(transcription_worker, "_provider_post", side_effect=fake_post):
            self.assertEqual(transcription_worker.process_transcription_job(task_id), "COMPLETED")
        with self.factory() as db:
            saved = db.get(Transcript, transcript_id)
            task = db.get(TranscriptionJob, uuid.UUID(task_id))
            self.assertEqual(task.state, "COMPLETED")
            self.assertEqual(len(saved.words_json), 2)
            self.assertAlmostEqual(float(saved.alignment_loss), 0.02)
            self.assertIsNotNone(saved.aligned_at)

    def test_transcription_rejects_word_timings_beyond_source_duration(self):
        async def fake_post(*args, **kwargs):
            return {
                "text": "hello",
                "language_code": "en",
                "words": [{"text": "hello", "start": 4.5, "end": 5.0}],
            }

        with patch.object(transcription_worker, "_provider_post", side_effect=fake_post):
            self.assertEqual(transcription_worker.process_transcription_job(self.task_id), "FAILED")
        with self.factory() as db:
            task = db.get(TranscriptionJob, uuid.UUID(self.task_id))
            self.assertEqual(task.state, "FAILED")
            self.assertIsNone(task.transcript_id)

    def test_character_validator_rejects_non_finite_timestamps(self):
        for start, end in ((float("nan"), 0.2), (0.1, float("inf"))):
            with self.subTest(start=start, end=end):
                with self.assertRaises(ValueError):
                    transcription_worker._validate_characters([
                        {"text": "x", "start": start, "end": end},
                    ])

    def test_character_validator_rejects_timestamps_beyond_source_duration(self):
        with self.assertRaises(ValueError):
            transcription_worker._validate_characters(
                [{"text": "x", "start": 11.9, "end": 12.1}],
                duration_limit=10,
            )

    def test_character_validator_rejects_non_monotonic_timestamps(self):
        with self.assertRaises(ValueError):
            transcription_worker._validate_characters([
                {"text": "a", "start": 1.0, "end": 1.1},
                {"text": "b", "start": 0.8, "end": 0.9},
            ], duration_limit=2)

    def test_character_validator_accepts_valid_source_bounded_timestamps(self):
        result = transcription_worker._validate_characters([
            {"text": "h", "start": 0.0, "end": 0.1},
            {"text": "i", "start": 0.1, "end": 0.2},
        ], duration_limit=1)
        self.assertEqual(len(result), 2)
        self.assertEqual(result[-1]["end"], 0.2)

    def test_missing_cost_approval_prevents_provider_request(self):
        with self.factory() as db:
            task = TranscriptionJob(
                owner_id=self.user_id, project_id=self.project_id, asset_id=self.asset_id,
                operation="transcribe", state="QUEUED", idempotency_key="no-cost-approval",
                progress=0, result_json={},
            )
            db.add(task)
            db.commit()
            task_id = str(task.id)
        with patch.object(transcription_worker, "_provider_post") as provider:
            self.assertEqual(transcription_worker.process_transcription_job(task_id), "FAILED")
            provider.assert_not_called()

    def test_revoked_consent_prevents_provider_request(self):
        with self.factory() as db:
            consent = db.query(ConsentRecord).filter_by(asset_id=self.asset_id).one()
            from datetime import datetime, timezone
            consent.revoked_at = datetime.now(timezone.utc)
            db.commit()
        with patch.object(transcription_worker, "_provider_post") as provider:
            self.assertEqual(transcription_worker.process_transcription_job(self.task_id), "FAILED")
            provider.assert_not_called()


if __name__ == "__main__":
    unittest.main()
