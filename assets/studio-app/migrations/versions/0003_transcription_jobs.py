"""Persist durable transcription and forced-alignment task state."""
from alembic import op
import sqlalchemy as sa

revision = "0003_transcription_jobs"
down_revision = "0002_transcripts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "transcription_jobs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("owner_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", sa.Uuid(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("asset_id", sa.Uuid(), sa.ForeignKey("assets.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("transcript_id", sa.Uuid(), sa.ForeignKey("transcripts.id", ondelete="SET NULL")),
        sa.Column("operation", sa.String(24), nullable=False),
        sa.Column("state", sa.String(24), nullable=False, server_default="QUEUED"),
        sa.Column("idempotency_key", sa.String(160), nullable=False),
        sa.Column("progress", sa.Numeric(5, 2), nullable=False, server_default="0"),
        sa.Column("result_json", sa.JSON(), nullable=False),
        sa.Column("error_code", sa.String(100)),
        sa.Column("error_message", sa.Text()),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("owner_id", "idempotency_key", name="uq_transcription_job_owner_idempotency"),
    )
    op.create_index("ix_transcription_jobs_state_created", "transcription_jobs", ["state", "created_at"])
    op.create_index("ix_transcription_jobs_owner_project_created", "transcription_jobs", ["owner_id", "project_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_transcription_jobs_owner_project_created", table_name="transcription_jobs")
    op.drop_index("ix_transcription_jobs_state_created", table_name="transcription_jobs")
    op.drop_table("transcription_jobs")
