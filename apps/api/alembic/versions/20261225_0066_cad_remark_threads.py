"""Замечания CAD: исполнитель, отметка «Исправлено» и переписка

Revision ID: 0066_cad_remark_threads
Revises: 0065_cad_roof
Create Date: 2026-12-25

ADR-0066: таблица `cad_remark_threads` (по одной на ключ замечания ревизии: исполнитель и отметка
«Исправлено») и `cad_remark_events` (события, только добавляются). Таблица `cad_remarks` и её
статусы не меняются.

Откат удаляет обе таблицы вместе с перепиской.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

revision: str = "0066_cad_remark_threads"
down_revision: str | None = "0065_cad_roof"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _timestamp(name: str, default: str = "now()") -> sa.Column[Any]:
    return sa.Column(
        name, sa.DateTime(timezone=True), server_default=sa.text(default), nullable=False
    )


def upgrade() -> None:
    op.create_table(
        "cad_remark_threads",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("revision_id", sa.Uuid(), nullable=False),
        sa.Column("remark_key", sa.Text(), nullable=False),
        sa.Column("assignee_id", sa.Uuid(), nullable=True),
        sa.Column("assignee_name", sa.String(length=200), nullable=True),
        sa.Column("fixed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("fixed_by_name", sa.String(length=200), nullable=True),
        _timestamp("created_at"),
        _timestamp("updated_at"),
        sa.CheckConstraint(
            "char_length(remark_key) between 1 and 64",
            name=op.f("ck_cad_remark_threads_remark_key_length"),
        ),
        sa.CheckConstraint(
            "assignee_name is null or char_length(assignee_name) <= 200",
            name=op.f("ck_cad_remark_threads_assignee_name_length"),
        ),
        sa.CheckConstraint(
            "fixed_by_name is null or char_length(fixed_by_name) <= 200",
            name=op.f("ck_cad_remark_threads_fixed_by_name_length"),
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_cad_remark_threads_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name=op.f("fk_cad_remark_threads_project_id_projects"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["revision_id"],
            ["document_revisions.id"],
            name=op.f("fk_cad_remark_threads_revision_id_document_revisions"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["assignee_id"],
            ["user_identities.id"],
            name=op.f("fk_cad_remark_threads_assignee_id_user_identities"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_cad_remark_threads")),
        sa.UniqueConstraint("revision_id", "remark_key", name="uq_cad_remark_threads_revision_key"),
    )
    for column in ("project_id", "assignee_id", "created_at"):
        op.create_index(op.f(f"ix_cad_remark_threads_{column}"), "cad_remark_threads", [column])

    op.create_table(
        "cad_remark_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("thread_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("text", sa.Text(), nullable=True),
        sa.Column("author_id", sa.Uuid(), nullable=True),
        sa.Column("author_name", sa.String(length=200), nullable=False),
        _timestamp("created_at", "clock_timestamp()"),
        sa.CheckConstraint(
            "kind in ('comment', 'assigned', 'fixed', 'returned', 'closed', 'reopened')",
            name=op.f("ck_cad_remark_events_kind_known"),
        ),
        sa.CheckConstraint(
            "text is null or char_length(text) <= 4000",
            name=op.f("ck_cad_remark_events_text_length"),
        ),
        sa.CheckConstraint(
            "char_length(author_name) between 1 and 200",
            name=op.f("ck_cad_remark_events_author_name_length"),
        ),
        sa.ForeignKeyConstraint(
            ["thread_id"],
            ["cad_remark_threads.id"],
            name=op.f("fk_cad_remark_events_thread_id_cad_remark_threads"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_cad_remark_events")),
    )
    op.create_index(
        "ix_cad_remark_events_thread_created",
        "cad_remark_events",
        ["thread_id", "created_at", "id"],
    )


def downgrade() -> None:
    op.drop_table("cad_remark_events")
    op.drop_table("cad_remark_threads")
