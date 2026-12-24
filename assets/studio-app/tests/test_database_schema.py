import unittest

from sqlalchemy import UniqueConstraint

from database import normalize_database_url
from models import Asset, Base, ConsentRecord, LyricsRevision, Project, ProviderJob, UsageRecord, Transcript, TranscriptionJob


class DatabaseSchemaTests(unittest.TestCase):
    def test_all_persistence_tables_are_declared(self):
        expected = {
            "users", "user_sessions", "projects", "project_revisions", "assets", "lyrics_revisions",
            "provider_jobs", "consent_records", "usage_records", "export_records", "transcripts", "transcription_jobs",
        }
        self.assertEqual(set(Base.metadata.tables), expected)
        self.assertIn("owner_id", Transcript.__table__.c)
        self.assertIn("words_json", Transcript.__table__.c)
        self.assertIn("idempotency_key", TranscriptionJob.__table__.c)

    def test_project_revisions_are_immutable_and_versioned(self):
        from models import Project, ProjectRevision
        self.assertIn("version", Project.__table__.c)
        self.assertIn("manifest", ProjectRevision.__table__.c)
        self.assertIn("version", ProjectRevision.__table__.c)

    def test_user_sessions_support_expiry_and_revocation(self):
        from models import UserSession
        self.assertIn("expires_at", UserSession.__table__.c)
        self.assertIn("revoked_at", UserSession.__table__.c)
        self.assertIn("token_sha256", UserSession.__table__.c)

    def test_original_asset_reference_is_restrictive(self):
        fk = next(iter(Asset.__table__.c.original_asset_id.foreign_keys))
        self.assertEqual(fk.ondelete, "RESTRICT")

    def test_provider_jobs_have_owner_scoped_idempotency(self):
        constraints = ProviderJob.__table__.constraints
        self.assertTrue(any(
            isinstance(item, UniqueConstraint)
            and set(item.columns.keys()) == {"owner_id", "idempotency_key"}
            for item in constraints
        ))

    def test_lyrics_revisions_are_versioned_per_project(self):
        constraints = LyricsRevision.__table__.constraints
        self.assertTrue(any(
            isinstance(item, UniqueConstraint)
            and set(item.columns.keys()) == {"project_id", "revision_number"}
            for item in constraints
        ))

    def test_consent_is_provider_and_purpose_specific(self):
        self.assertIn("provider", ConsentRecord.__table__.c)
        self.assertIn("purpose", ConsentRecord.__table__.c)
        self.assertIn("revoked_at", ConsentRecord.__table__.c)

    def test_usage_tracks_estimate_and_actual_cost_separately(self):
        self.assertIn("estimated_cost", UsageRecord.__table__.c)
        self.assertIn("actual_cost", UsageRecord.__table__.c)

    def test_provider_jobs_require_a_cost_approval_timestamp(self):
        from models import ProviderJob
        self.assertIn("cost_approved_at", ProviderJob.__table__.c)

    def test_usage_records_are_unique_per_provider_job(self):
        from models import UsageRecord
        constraints = UsageRecord.__table__.constraints
        self.assertTrue(any(
            isinstance(item, UniqueConstraint)
            and set(item.columns.keys()) == {"job_id"}
            for item in constraints
        ))

    def test_postgres_urls_are_normalized(self):
        self.assertEqual(
            normalize_database_url("postgres://user:pass@db.example/app"),
            "postgresql+psycopg://user:pass@db.example/app",
        )

    def test_non_postgres_urls_are_rejected(self):
        with self.assertRaises(ValueError):
            normalize_database_url("sqlite:///tmp/test.db")


if __name__ == "__main__":
    unittest.main()
