"""Обратимые поправки высот пробных сборок КР."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0061_cad_draft_heights"
down_revision = "0060_cad_floor_reviews"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "cad_draft_heights",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column(
            "workspace_id",
            sa.UUID(),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "project_id",
            sa.UUID(),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "job_id", sa.UUID(), sa.ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("inputs_sha256", sa.String(64), nullable=False),
        sa.Column("level", sa.String(24), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("undo_to", sa.Integer()),
        sa.Column("height_mm", sa.Integer()),
        sa.Column("thickness_mm", sa.Integer()),
        sa.Column("parts_mm", postgresql.JSONB(), nullable=False),
        sa.Column("source", sa.String(256), nullable=False),
        sa.Column("created_by", sa.UUID(), sa.ForeignKey("user_identities.id"), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("job_id", "inputs_sha256", "version"),
    )


def downgrade() -> None:
    op.drop_table("cad_draft_heights")
