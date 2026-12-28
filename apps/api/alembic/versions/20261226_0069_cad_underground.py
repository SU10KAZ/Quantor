"""Подземная гидроизоляция в пилоте CAD: части и настройки объекта

Revision ID: 0069_cad_underground
Revises: 0068_cad_waterproofing
Create Date: 2026-12-26

ADR-0073: таблица `cad_underground_parts` (вид, лист и обводка, размеры и отметки, источник,
допущение, решение, состав, калибровка на момент сохранения) и `cad_underground_settings` (отметка
нуля, заведение над землёй, верх фундаментной плиты, стыки листов - одна строка на проект). Состав
удалён - у части он снимается. Количества не хранятся, значений миграция не вносит.

Откат удаляет обе таблицы вместе с данными.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision: str = "0069_cad_underground"
down_revision: str | None = "0068_cad_waterproofing"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PARTS = "cad_underground_parts"
SETTINGS = "cad_underground_settings"

PART_CHECKS = {
    "kind_known": (
        "kind in ('slab', 'slope', 'step', 'edge', 'shelf', 'wall', 'yard_wall', 'deck_step')"
    ),
    "name_length": "char_length(name) between 1 and 200",
    "page_index_non_negative": "page_index >= 0",
    "sheet_is_whole": "(revision_id is null) = (page_index is null)",
    "drawn_has_sheet": "kind = 'slope' or revision_id is not null",
    "points_is_array": "jsonb_typeof(points) = 'array'",
    "params_is_object": "jsonb_typeof(params) = 'object'",
    "decision_known": "decision in ('accepted', 'excluded')",
}
SETTINGS_CHECKS = {
    "raise_range": "raise_mm between 0 and 1500",
    "joints_is_array": "jsonb_typeof(joints) = 'array'",
}


def _timestamp(name: str) -> sa.Column[Any]:
    return sa.Column(
        name, sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


def _checks(table: str, rules: dict[str, str]) -> list[sa.CheckConstraint]:
    return [
        sa.CheckConstraint(rule, name=op.f(f"ck_{table}_{name}")) for name, rule in rules.items()
    ]


def _json_list(name: str) -> sa.Column[Any]:
    return sa.Column(name, pg.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False)


def upgrade() -> None:
    op.create_table(
        PARTS,
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("revision_id", sa.Uuid(), nullable=True),
        sa.Column("page_index", sa.Integer(), nullable=True),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        _json_list("points"),
        sa.Column("params", pg.JSONB(), nullable=False),
        sa.Column("source_note", sa.String(length=500), nullable=False),
        sa.Column("assumption", sa.Boolean(), nullable=False),
        sa.Column("decision", sa.String(length=16), nullable=True),
        sa.Column("template_id", sa.Uuid(), nullable=True),
        sa.Column("calibration_id", sa.Uuid(), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        _timestamp("created_at"),
        _timestamp("updated_at"),
        *_checks(PARTS, PART_CHECKS),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name=op.f("fk_cad_underground_parts_project_id_projects"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["revision_id"],
            ["document_revisions.id"],
            name=op.f("fk_cad_underground_parts_revision_id_document_revisions"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["template_id"],
            ["cad_waterproofing_templates.id"],
            name="fk_cad_underground_parts_template",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["calibration_id"],
            ["scale_calibrations.id"],
            name=op.f("fk_cad_underground_parts_calibration_id_scale_calibrations"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_cad_underground_parts")),
    )
    op.create_index("ix_cad_underground_parts_project", PARTS, ["project_id", "created_at"])
    for column in ("revision_id", "template_id", "created_at"):
        op.create_index(op.f(f"ix_{PARTS}_{column}"), PARTS, [column])

    op.create_table(
        SETTINGS,
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("zero_abs_mm", sa.Float(), nullable=True),
        sa.Column("raise_mm", sa.Float(), nullable=True),
        sa.Column("slab_top_mm", sa.Float(), nullable=True),
        _json_list("joints"),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        _timestamp("created_at"),
        _timestamp("updated_at"),
        *_checks(SETTINGS, SETTINGS_CHECKS),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name=op.f("fk_cad_underground_settings_project_id_projects"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("project_id", name=op.f("pk_cad_underground_settings")),
    )
    op.create_index(op.f(f"ix_{SETTINGS}_created_at"), SETTINGS, ["created_at"])


def downgrade() -> None:
    op.drop_table(SETTINGS)
    op.drop_table(PARTS)
