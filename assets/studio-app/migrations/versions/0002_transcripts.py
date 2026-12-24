"""Persist speech transcripts and word-level alignment results."""
from alembic import op
import sqlalchemy as sa

revision = "0002_transcripts"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "transcripts",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("owner_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", sa.Uuid(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("asset_id", sa.Uuid(), sa.ForeignKey("assets.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("provider", sa.String(100), nullable=False),
        sa.Column("model", sa.String(100), nullable=False),
        sa.Column("language_code", sa.String(16)),
        sa.Column("language_probability", sa.Numeric(5, 4)),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("words_json", sa.JSON(), nullable=False),
        sa.Column("characters_json", sa.JSON(), nullable=False),
        sa.Column("alignment_loss", sa.Numeric(12, 8)),
        sa.Column("aligned_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_transcripts_owner_project_created", "transcripts", ["owner_id", "project_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_transcripts_owner_project_created", table_name="transcripts")
    op.drop_table("transcripts")
