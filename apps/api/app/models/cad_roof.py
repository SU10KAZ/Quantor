"""Кровля в пилоте CAD (ADR-0064): шаблоны состава проекта и решения человека по участкам.

Участки и их площади живут только в `walls.json`; здесь - то, что задал человек. Решение привязано
не к id участка (он меняется с прогоном), а к точке внутри него в нормализованных координатах
страницы. Количества не хранятся. В итоги обмера, calc и MEP эти таблицы не входят.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects import postgresql as pg
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.mixins import TimestampMixin, uuid_pk

NAME_MAX = 200
DECISION_MAX = 16
SOURCE_MAX = 16
KIND_MAX = 16


class CadRoofTemplate(TimestampMixin, Base):
    __tablename__ = "cad_roof_templates"

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(
        pg.UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(NAME_MAX), nullable=False)
    # Список слоёв `CadRoofLayer` (app/contracts/cad_roof.py) по порядку.
    layers: Mapped[list[dict[str, Any]]] = mapped_column(
        pg.JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(pg.UUID(as_uuid=True))

    __table_args__ = (
        UniqueConstraint("project_id", "name", name="uq_cad_roof_templates_project_name"),
        CheckConstraint("char_length(name) between 1 and 200", name="name_length"),
        CheckConstraint("jsonb_typeof(layers) = 'array'", name="layers_is_array"),
    )


class CadRoofDecision(TimestampMixin, Base):
    __tablename__ = "cad_roof_decisions"

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(
        pg.UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    revision_id: Mapped[uuid.UUID] = mapped_column(
        pg.UUID(as_uuid=True),
        ForeignKey("document_revisions.id", ondelete="CASCADE"),
        nullable=False,
    )
    page_index: Mapped[int] = mapped_column(Integer, nullable=False)
    view: Mapped[int] = mapped_column(Integer, nullable=False)
    # Точка внутри участка: [0, 1] от левого верхнего угла страницы.
    x_norm: Mapped[float] = mapped_column(Float, nullable=False)
    y_norm: Mapped[float] = mapped_column(Float, nullable=False)
    decision: Mapped[str] = mapped_column(String(DECISION_MAX), nullable=False)
    # Площадь, источник контура и вид участка на момент решения: изменились - оно не действует.
    area_mm2: Mapped[int] = mapped_column(BigInteger, nullable=False)
    source: Mapped[str] = mapped_column(String(SOURCE_MAX), nullable=False)
    area_kind: Mapped[str] = mapped_column(
        String(KIND_MAX), nullable=False, server_default=text("'roof'")
    )
    template_id: Mapped[uuid.UUID | None] = mapped_column(
        pg.UUID(as_uuid=True),
        ForeignKey("cad_roof_templates.id", ondelete="SET NULL"),
        index=True,
    )
    # Наименьшая толщина слоя по уклону на этом участке вместо заданной в составе.
    low_thickness_mm: Mapped[float | None] = mapped_column(Float)
    created_by: Mapped[uuid.UUID | None] = mapped_column(pg.UUID(as_uuid=True))

    __table_args__ = (
        Index("ix_cad_roof_decisions_sheet", "revision_id", "page_index", "view"),
        CheckConstraint("page_index >= 0", name="page_index_non_negative"),
        CheckConstraint("view >= 0", name="view_non_negative"),
        CheckConstraint("x_norm between 0 and 1", name="x_norm_range"),
        CheckConstraint("y_norm between 0 and 1", name="y_norm_range"),
        CheckConstraint("decision in ('accepted', 'excluded')", name="decision_known"),
        CheckConstraint("area_mm2 > 0", name="area_mm2_positive"),
        CheckConstraint("source in ('facets', 'lines')", name="source_known"),
        CheckConstraint("area_kind in ('roof', 'ramp')", name="area_kind_known"),
        CheckConstraint(
            "low_thickness_mm > 0 and low_thickness_mm <= 1000", name="low_thickness_range"
        ),
        CheckConstraint(
            "low_thickness_mm is null or decision = 'accepted'", name="low_thickness_accepted"
        ),
    )
