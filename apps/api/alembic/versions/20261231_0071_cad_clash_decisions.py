"""Решения проверяющего по коллизиям АР и КР (ADR-0080)."""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0071_cad_clash_decisions"
down_revision: str | None = "0070_cad_guide_progress"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "cad_clash_decisions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("clash_fingerprint", sa.String(length=24), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("dismiss_reason", sa.Text(), nullable=True),
        sa.Column("remark_revision_id", sa.Uuid(), nullable=True),
        sa.Column("remark_key", sa.String(length=128), nullable=True),
        sa.Column("decided_by", sa.Uuid(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "state in ('draft', 'promoted', 'dismissed')",
            name=op.f("ck_cad_clash_decisions_state_known"),
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name=op.f("fk_cad_clash_decisions_project_id_projects"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["decided_by"],
            ["user_identities.id"],
            name=op.f("fk_cad_clash_decisions_decided_by_user_identities"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_cad_clash_decisions")),
        sa.UniqueConstraint(
            "project_id", "clash_fingerprint", name="uq_cad_clash_decisions_project_fingerprint"
        ),
    )
    for column in ("project_id", "created_at"):
        op.create_index(op.f(f"ix_cad_clash_decisions_{column}"), "cad_clash_decisions", [column])


def downgrade() -> None:
    op.drop_table("cad_clash_decisions")
