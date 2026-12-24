"""Кровля в пилоте CAD: шаблоны состава кровли и решения человека по участкам

Revision ID: 0065_cad_roof
Revises: 0064_cad_slab_accepted_outline
Create Date: 2026-12-24

ADR-0064: таблица `cad_roof_templates` (слои состава) и `cad_roof_decisions` (точка внутри участка,
решение, состав, площадь и источник контура на момент решения; шаблон удалён - состав у решения снимается). Участки и количества не хранятся.

Откат удаляет обе таблицы вместе с данными.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision: str = "0065_cad_roof"
down_revision: str | None = "0064_cad_slab_accepted_outline"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _timestamp(name: str) -> sa.Column[Any]:
    return sa.Column(
        name, sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


def upgrade() -> None:
    op.create_table(
        "cad_roof_templates",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("layers", pg.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        _timestamp("created_at"),
        _timestamp("updated_at"),
        sa.CheckConstraint(
            "char_length(name) between 1 and 200", name=op.f("ck_cad_roof_templates_name_length")
        ),
        sa.CheckConstraint(
            "jsonb_typeof(layers) = 'array'", name=op.f("ck_cad_roof_templates_layers_is_array")
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name=op.f("fk_cad_roof_templates_project_id_projects"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_cad_roof_templates")),
        sa.UniqueConstraint("project_id", "name", name="uq_cad_roof_templates_project_name"),
    )
    op.create_index(
        op.f("ix_cad_roof_templates_created_at"), "cad_roof_templates", ["created_at"]
    )

    op.create_table(
        "cad_roof_decisions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("revision_id", sa.Uuid(), nullable=False),
        sa.Column("page_index", sa.Integer(), nullable=False),
        sa.Column("view", sa.Integer(), nullable=False),
        sa.Column("x_norm", sa.Float(), nullable=False),
        sa.Column("y_norm", sa.Float(), nullable=False),
        sa.Column("decision", sa.String(length=16), nullable=False),
        sa.Column("area_mm2", sa.BigInteger(), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("template_id", sa.Uuid(), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        _timestamp("created_at"),
        _timestamp("updated_at"),
        sa.CheckConstraint(
            "page_index >= 0", name=op.f("ck_cad_roof_decisions_page_index_non_negative")
        ),
        sa.CheckConstraint("view >= 0", name=op.f("ck_cad_roof_decisions_view_non_negative")),
        sa.CheckConstraint(
            "x_norm between 0 and 1", name=op.f("ck_cad_roof_decisions_x_norm_range")
        ),
        sa.CheckConstraint(
            "y_norm between 0 and 1", name=op.f("ck_cad_roof_decisions_y_norm_range")
        ),
        sa.CheckConstraint(
            "decision in ('accepted', 'excluded')",
            name=op.f("ck_cad_roof_decisions_decision_known"),
        ),
        sa.CheckConstraint("area_mm2 > 0", name=op.f("ck_cad_roof_decisions_area_mm2_positive")),
        sa.CheckConstraint(
            "source in ('facets', 'lines')", name=op.f("ck_cad_roof_decisions_source_known")
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name=op.f("fk_cad_roof_decisions_project_id_projects"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["revision_id"],
            ["document_revisions.id"],
            name=op.f("fk_cad_roof_decisions_revision_id_document_revisions"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["template_id"],
            ["cad_roof_templates.id"],
            name=op.f("fk_cad_roof_decisions_template_id_cad_roof_templates"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_cad_roof_decisions")),
    )
    op.create_index(
        "ix_cad_roof_decisions_sheet",
        "cad_roof_decisions",
        ["revision_id", "page_index", "view"],
    )
    for column in ("project_id", "template_id", "created_at"):
        op.create_index(op.f(f"ix_cad_roof_decisions_{column}"), "cad_roof_decisions", [column])


def downgrade() -> None:
    op.drop_table("cad_roof_decisions")
    op.drop_table("cad_roof_templates")
