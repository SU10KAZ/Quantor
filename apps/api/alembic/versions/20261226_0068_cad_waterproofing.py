"""Гидроизоляция мокрых помещений в пилоте CAD: составы проекта и решения человека

Revision ID: 0068_cad_waterproofing
Revises: 0067_cad_roof_low_thickness
Create Date: 2026-12-26

ADR-0072: таблица `cad_waterproofing_templates` (одна мембрана: работа, материал, число слоёв,
завод, основание, классы помещений и владельцы) и `cad_wet_room_decisions` (точка, решение,
класс, владелец, состав, площадь, длина завода, замечания и контур движка на момент решения; у
ручного помещения - контур, отмеченные рёбра и закрытая им марка; у снятой марки без контура
величин нет, у снятой строки экспликации без подписи на плане нет и точки; состав удалён - у решения он снимается). Значений состава миграция не вносит,
количества не хранятся.

Откат удаляет обе таблицы вместе с данными.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision: str = "0068_cad_waterproofing"
down_revision: str | None = "0067_cad_roof_low_thickness"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TEMPLATES = "cad_waterproofing_templates"
DECISIONS = "cad_wet_room_decisions"
ROOM_CLASSES = (
    "('bathroom', 'laundry', 'cleaning', 'washing', 'kitchen', 'disputed', 'other', 'unknown')"
)
OWNERS = "('apartment', 'tenant', 'mop')"

TEMPLATE_CHECKS = {
    "scope_known": "scope in ('rooms', 'underground')",
    "name_length": "char_length(name) between 1 and 200",
    "coats_range": "coats between 1 and 5",
    "thickness_positive": "thickness_mm > 0",
    "upstand_range": "upstand_mm between 0 and 1500",
    "rooms_upstand": "scope <> 'rooms' or upstand_mm is not null",
    "basis_known": "basis in ('requirement', 'assumption', 'owner')",
    "room_classes_is_array": "jsonb_typeof(room_classes) = 'array'",
    "owners_is_array": "jsonb_typeof(owners) = 'array'",
}
DECISION_CHECKS = {
    "page_index_non_negative": "page_index >= 0",
    "view_non_negative": "view >= 0",
    "x_norm_range": "x_norm between 0 and 1",
    "y_norm_range": "y_norm between 0 and 1",
    "explication_has_no_point": (
        "(source = 'explication') = (x_norm is null) and (source = 'explication') = (y_norm is null)"
    ),
    "source_known": "source in ('engine', 'manual', 'mark', 'explication')",
    "room_kind_known": "room_kind in ('room', 'kitchen_zone', 'manual', 'mark', 'explication')",
    "source_matches_kind": (
        "(source = 'manual') = (room_kind = 'manual') and (source = 'mark') = (room_kind = 'mark')"
        " and (source = 'explication') = (room_kind = 'explication')"
    ),
    "decision_known": "decision in ('accepted', 'excluded')",
    "manual_is_accepted": "source <> 'manual' or decision = 'accepted'",
    "mark_is_excluded": "source not in ('mark', 'explication') or decision = 'excluded'",
    "room_class_known": f"room_class in {ROOM_CLASSES}",
    "auto_class_known": f"auto_class in {ROOM_CLASSES}",
    "owner_known": f"owner in {OWNERS}",
    "auto_owner_known": f"auto_owner in {OWNERS}",
    "area_mm2_positive": "area_mm2 > 0",
    "mark_has_no_area": "(source in ('mark', 'explication')) = (area_mm2 is null)",
    "expl_area_is_explication": "expl_area_m2 is null or source = 'explication'",
    "upstand_length_non_negative": "upstand_length_mm >= 0",
    "accepted_is_defined": (
        "decision = 'excluded' or"
        " (upstand_length_mm is not null and owner is not null"
        " and room_class not in ('other', 'unknown'))"
    ),
    "manual_has_contour": "(source = 'manual') = (contour is not null and edges is not null)",
    "contour_is_array": "jsonb_typeof(contour) = 'array'",
    "edges_is_array": "jsonb_typeof(edges) = 'array'",
    "reasons_is_array": "jsonb_typeof(reasons) = 'array'",
    "engine_has_outline": "(source = 'engine') = (outline is not null)",
    "outline_is_array": "jsonb_typeof(outline) = 'array'",
    "linked_x_norm_range": "linked_x_norm between 0 and 1",
    "linked_y_norm_range": "linked_y_norm between 0 and 1",
    "linked_is_manual": (
        "(linked_x_norm is null) = (linked_y_norm is null)"
        " and (linked_x_norm is null or source = 'manual')"
    ),
}


def _timestamp(name: str) -> sa.Column[Any]:
    return sa.Column(
        name, sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


def _checks(table: str, rules: dict[str, str]) -> list[sa.CheckConstraint]:
    return [
        sa.CheckConstraint(rule, name=op.f(f"ck_{table}_{name}")) for name, rule in rules.items()
    ]


def _code(name: str, *, nullable: bool = False) -> sa.Column[Any]:
    return sa.Column(name, sa.String(length=16), nullable=nullable)


def _text(name: str) -> sa.Column[Any]:
    return sa.Column(name, sa.String(length=200), nullable=False)


def _json_list(name: str) -> sa.Column[Any]:
    return sa.Column(name, pg.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False)


def upgrade() -> None:
    op.create_table(
        TEMPLATES,
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        _code("scope"),
        _text("name"),
        _text("work"),
        _text("material"),
        sa.Column("coats", sa.Integer(), nullable=False),
        sa.Column("thickness_mm", sa.Float(), nullable=True),
        sa.Column("upstand_mm", sa.Float(), nullable=True),
        _code("basis"),
        _json_list("room_classes"),
        _json_list("owners"),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        _timestamp("created_at"),
        _timestamp("updated_at"),
        *_checks(TEMPLATES, TEMPLATE_CHECKS),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name=op.f("fk_cad_waterproofing_templates_project_id_projects"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_cad_waterproofing_templates")),
        sa.UniqueConstraint(
            "project_id", "name", name="uq_cad_waterproofing_templates_project_name"
        ),
    )
    op.create_index(op.f(f"ix_{TEMPLATES}_created_at"), TEMPLATES, ["created_at"])

    op.create_table(
        DECISIONS,
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("revision_id", sa.Uuid(), nullable=False),
        sa.Column("page_index", sa.Integer(), nullable=False),
        sa.Column("view", sa.Integer(), nullable=False),
        sa.Column("x_norm", sa.Float(), nullable=True),
        sa.Column("y_norm", sa.Float(), nullable=True),
        _code("source"),
        _code("room_kind"),
        _code("decision"),
        _text("mark"),
        _text("name"),
        _code("room_class"),
        _code("owner", nullable=True),
        _code("auto_class"),
        _code("auto_owner", nullable=True),
        sa.Column("area_mm2", sa.BigInteger(), nullable=True),
        sa.Column("upstand_length_mm", sa.BigInteger(), nullable=True),
        _json_list("reasons"),
        sa.Column("expl_area_m2", sa.Float(), nullable=True),
        sa.Column("template_id", sa.Uuid(), nullable=True),
        sa.Column("contour", pg.JSONB(), nullable=True),
        sa.Column("edges", pg.JSONB(), nullable=True),
        sa.Column("linked_x_norm", sa.Float(), nullable=True),
        sa.Column("linked_y_norm", sa.Float(), nullable=True),
        sa.Column("outline", pg.JSONB(), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        _timestamp("created_at"),
        _timestamp("updated_at"),
        *_checks(DECISIONS, DECISION_CHECKS),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name=op.f("fk_cad_wet_room_decisions_project_id_projects"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["revision_id"],
            ["document_revisions.id"],
            name=op.f("fk_cad_wet_room_decisions_revision_id_document_revisions"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["template_id"],
            [f"{TEMPLATES}.id"],
            name="fk_cad_wet_room_decisions_template",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_cad_wet_room_decisions")),
    )
    op.create_index(
        "ix_cad_wet_room_decisions_sheet", DECISIONS, ["revision_id", "page_index", "view"]
    )
    for column in ("project_id", "template_id", "created_at"):
        op.create_index(op.f(f"ix_{DECISIONS}_{column}"), DECISIONS, [column])


def downgrade() -> None:
    op.drop_table(DECISIONS)
    op.drop_table(TEMPLATES)
