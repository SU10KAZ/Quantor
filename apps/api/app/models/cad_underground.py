"""Подземная гидроизоляция в пилоте CAD (ADR-0073): части и настройки объекта.

Всё, что здесь лежит, ввёл человек: обводка в нормализованных координатах листа, размеры, отметки,
источник и решение. Количества не хранятся. В итоги обмера, calc и MEP эти таблицы не входят.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import Boolean, CheckConstraint, Float, ForeignKey, Index, Integer, String, text
from sqlalchemy.dialects import postgresql as pg
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.mixins import TimestampMixin, uuid_pk

NAME_MAX = 200
SOURCE_MAX = 500
CODE_MAX = 16

KINDS_SQL = "('slab', 'slope', 'step', 'edge', 'shelf', 'wall', 'yard_wall', 'deck_step')"


class CadUndergroundPart(TimestampMixin, Base):
    __tablename__ = "cad_underground_parts"

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(
        pg.UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    # Лист обводки; скосы заданы размерами, у них лист - только ссылка на источник.
    revision_id: Mapped[uuid.UUID | None] = mapped_column(
        pg.UUID(as_uuid=True), ForeignKey("document_revisions.id", ondelete="CASCADE"), index=True
    )
    page_index: Mapped[int | None] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(CODE_MAX), nullable=False)
    name: Mapped[str] = mapped_column(String(NAME_MAX), nullable=False)
    # Контур плиты или ломаная участка: [0, 1] от левого верхнего угла страницы.
    points: Mapped[list[list[float]]] = mapped_column(
        pg.JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    # Размеры и отметки вида `kind` (`PartParams`, app/contracts/cad_underground.py).
    params: Mapped[dict[str, Any]] = mapped_column(pg.JSONB, nullable=False)
    source_note: Mapped[str] = mapped_column(String(SOURCE_MAX), nullable=False)
    assumption: Mapped[bool] = mapped_column(Boolean, nullable=False)
    decision: Mapped[str | None] = mapped_column(String(CODE_MAX))
    template_id: Mapped[uuid.UUID | None] = mapped_column(
        pg.UUID(as_uuid=True),
        # Имя задано: по соглашению вышло бы длиннее 63 знаков.
        ForeignKey(
            "cad_waterproofing_templates.id",
            name="fk_cad_underground_parts_template",
            ondelete="SET NULL",
        ),
        index=True,
    )
    # Калибровка листа, при которой часть сохранили: сменилась - решение подтверждают заново.
    calibration_id: Mapped[uuid.UUID | None] = mapped_column(
        pg.UUID(as_uuid=True), ForeignKey("scale_calibrations.id", ondelete="SET NULL")
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(pg.UUID(as_uuid=True))

    __table_args__ = (
        Index("ix_cad_underground_parts_project", "project_id", "created_at"),
        CheckConstraint(f"kind in {KINDS_SQL}", name="kind_known"),
        CheckConstraint("char_length(name) between 1 and 200", name="name_length"),
        CheckConstraint("page_index >= 0", name="page_index_non_negative"),
        CheckConstraint("(revision_id is null) = (page_index is null)", name="sheet_is_whole"),
        CheckConstraint("kind = 'slope' or revision_id is not null", name="drawn_has_sheet"),
        CheckConstraint("jsonb_typeof(points) = 'array'", name="points_is_array"),
        CheckConstraint("jsonb_typeof(params) = 'object'", name="params_is_object"),
        CheckConstraint("decision in ('accepted', 'excluded')", name="decision_known"),
    )


class CadUndergroundObject(TimestampMixin, Base):
    """Настройки подземной части - одна строка на проект."""

    __tablename__ = "cad_underground_settings"

    project_id: Mapped[uuid.UUID] = mapped_column(
        pg.UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True
    )
    zero_abs_mm: Mapped[float | None] = mapped_column(Float)
    raise_mm: Mapped[float | None] = mapped_column(Float)
    slab_top_mm: Mapped[float | None] = mapped_column(Float)
    # Стыки листов (`CadUndergroundJoint`): лист в них - идентификатор ревизии, без внешнего ключа.
    joints: Mapped[list[dict[str, Any]]] = mapped_column(
        pg.JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    updated_by: Mapped[uuid.UUID | None] = mapped_column(pg.UUID(as_uuid=True))

    __table_args__ = (
        CheckConstraint("raise_mm between 0 and 1500", name="raise_range"),
        CheckConstraint("jsonb_typeof(joints) = 'array'", name="joints_is_array"),
    )
