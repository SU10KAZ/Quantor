"""Гидроизоляция в пилоте CAD (ADR-0072): составы проекта и решения человека по помещениям.

Грани помещений движка живут только в `walls.json`; здесь - то, что задал человек, в том числе
контур помещения без грани. Решение привязано к точке внутри помещения в нормализованных
координатах страницы, а не к id (он меняется с прогоном). Количества не хранятся. В итоги обмера,
calc и MEP эти таблицы не входят.
"""

from __future__ import annotations

import uuid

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

TEXT_MAX = 200
CODE_MAX = 16

ROOM_CLASSES_SQL = (
    "('bathroom', 'laundry', 'cleaning', 'washing', 'kitchen', 'disputed', 'other', 'unknown')"
)
OWNERS_SQL = "('apartment', 'tenant', 'mop')"


class CadWaterproofingTemplate(TimestampMixin, Base):
    __tablename__ = "cad_waterproofing_templates"

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(
        pg.UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    scope: Mapped[str] = mapped_column(String(CODE_MAX), nullable=False)
    name: Mapped[str] = mapped_column(String(TEXT_MAX), nullable=False)
    work: Mapped[str] = mapped_column(String(TEXT_MAX), nullable=False)
    material: Mapped[str] = mapped_column(String(TEXT_MAX), nullable=False)
    coats: Mapped[int] = mapped_column(Integer, nullable=False)
    thickness_mm: Mapped[float | None] = mapped_column(Float)
    upstand_mm: Mapped[float | None] = mapped_column(Float)
    basis: Mapped[str] = mapped_column(String(CODE_MAX), nullable=False)
    # Классы помещений и владельцы, которым состав подходит (app/contracts/cad_waterproofing.py).
    room_classes: Mapped[list[str]] = mapped_column(
        pg.JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    owners: Mapped[list[str]] = mapped_column(
        pg.JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(pg.UUID(as_uuid=True))

    __table_args__ = (
        UniqueConstraint("project_id", "name", name="uq_cad_waterproofing_templates_project_name"),
        CheckConstraint("scope in ('rooms', 'underground')", name="scope_known"),
        CheckConstraint("char_length(name) between 1 and 200", name="name_length"),
        CheckConstraint("coats between 1 and 5", name="coats_range"),
        CheckConstraint("thickness_mm > 0", name="thickness_positive"),
        CheckConstraint("upstand_mm between 0 and 1500", name="upstand_range"),
        CheckConstraint("scope <> 'rooms' or upstand_mm is not null", name="rooms_upstand"),
        CheckConstraint("basis in ('requirement', 'assumption', 'owner')", name="basis_known"),
        CheckConstraint("jsonb_typeof(room_classes) = 'array'", name="room_classes_is_array"),
        CheckConstraint("jsonb_typeof(owners) = 'array'", name="owners_is_array"),
    )


class CadWetRoomDecision(TimestampMixin, Base):
    __tablename__ = "cad_wet_room_decisions"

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
    # Точка внутри помещения: [0, 1] от левого верхнего угла страницы. Нет её только у строки
    # экспликации, не подписанной на плане.
    x_norm: Mapped[float | None] = mapped_column(Float)
    y_norm: Mapped[float | None] = mapped_column(Float)
    source: Mapped[str] = mapped_column(String(CODE_MAX), nullable=False)
    # Кухонная зона лежит внутри комнаты: решение ищет помещение только своего вида. `mark` - марка
    # без контура, `explication` - строка экспликации без подписи на плане; обе сняты человеком,
    # величин у них нет.
    room_kind: Mapped[str] = mapped_column(String(CODE_MAX), nullable=False)
    decision: Mapped[str] = mapped_column(String(CODE_MAX), nullable=False)
    mark: Mapped[str] = mapped_column(String(TEXT_MAX), nullable=False)
    name: Mapped[str] = mapped_column(String(TEXT_MAX), nullable=False)
    # Действующие класс и владелец; `auto_*` - выведенные на момент решения: по ним видно, что
    # помещение переименовали, даже если класс исправил человек.
    room_class: Mapped[str] = mapped_column(String(CODE_MAX), nullable=False)
    owner: Mapped[str | None] = mapped_column(String(CODE_MAX))
    auto_class: Mapped[str] = mapped_column(String(CODE_MAX), nullable=False)
    auto_owner: Mapped[str | None] = mapped_column(String(CODE_MAX))
    # Пол, длина завода и замечания движка на момент решения: изменились или появилось новое
    # замечание - оно не действует.
    area_mm2: Mapped[int | None] = mapped_column(BigInteger)
    upstand_length_mm: Mapped[int | None] = mapped_column(BigInteger)
    reasons: Mapped[list[str]] = mapped_column(
        pg.JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    # Только у строки экспликации: по площади различаются строки с одним номером и названием.
    # Величина не измерена и в расчёт не идёт.
    expl_area_m2: Mapped[float | None] = mapped_column(Float)
    template_id: Mapped[uuid.UUID | None] = mapped_column(
        pg.UUID(as_uuid=True),
        # Имя задано: по соглашению вышло бы длиннее 63 знаков.
        ForeignKey(
            "cad_waterproofing_templates.id",
            name="fk_cad_wet_room_decisions_template",
            ondelete="SET NULL",
        ),
        index=True,
    )
    # Только у ручного помещения: нормализованные точки и отмеченные рёбра {index, kind}.
    contour: Mapped[list[list[float]] | None] = mapped_column(pg.JSONB(none_as_null=True))
    edges: Mapped[list[dict[str, int | str]] | None] = mapped_column(pg.JSONB(none_as_null=True))
    # Марка, которую закрывает ручной контур: кухонная зона её точку накрывать не обязана.
    linked_x_norm: Mapped[float | None] = mapped_column(Float)
    linked_y_norm: Mapped[float | None] = mapped_column(Float)
    # Только у грани движка: кольца, какими их видели, в нормализованных координатах. По ним виден
    # двойной счёт с другим видом той же страницы; в величины не идут.
    outline: Mapped[list[list[list[float]]] | None] = mapped_column(pg.JSONB(none_as_null=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(pg.UUID(as_uuid=True))

    __table_args__ = (
        Index("ix_cad_wet_room_decisions_sheet", "revision_id", "page_index", "view"),
        CheckConstraint("page_index >= 0", name="page_index_non_negative"),
        CheckConstraint("view >= 0", name="view_non_negative"),
        CheckConstraint("x_norm between 0 and 1", name="x_norm_range"),
        CheckConstraint("y_norm between 0 and 1", name="y_norm_range"),
        CheckConstraint(
            "(source = 'explication') = (x_norm is null)"
            " and (source = 'explication') = (y_norm is null)",
            name="explication_has_no_point",
        ),
        CheckConstraint(
            "source in ('engine', 'manual', 'mark', 'explication')", name="source_known"
        ),
        CheckConstraint(
            "room_kind in ('room', 'kitchen_zone', 'manual', 'mark', 'explication')",
            name="room_kind_known",
        ),
        CheckConstraint(
            "(source = 'manual') = (room_kind = 'manual')"
            " and (source = 'mark') = (room_kind = 'mark')"
            " and (source = 'explication') = (room_kind = 'explication')",
            name="source_matches_kind",
        ),
        CheckConstraint("decision in ('accepted', 'excluded')", name="decision_known"),
        CheckConstraint("source <> 'manual' or decision = 'accepted'", name="manual_is_accepted"),
        CheckConstraint(
            "source not in ('mark', 'explication') or decision = 'excluded'",
            name="mark_is_excluded",
        ),
        CheckConstraint(f"room_class in {ROOM_CLASSES_SQL}", name="room_class_known"),
        CheckConstraint(f"auto_class in {ROOM_CLASSES_SQL}", name="auto_class_known"),
        CheckConstraint(f"owner in {OWNERS_SQL}", name="owner_known"),
        CheckConstraint(f"auto_owner in {OWNERS_SQL}", name="auto_owner_known"),
        CheckConstraint("area_mm2 > 0", name="area_mm2_positive"),
        CheckConstraint(
            "(source in ('mark', 'explication')) = (area_mm2 is null)", name="mark_has_no_area"
        ),
        CheckConstraint(
            "expl_area_m2 is null or source = 'explication'", name="expl_area_is_explication"
        ),
        CheckConstraint("upstand_length_mm >= 0", name="upstand_length_non_negative"),
        CheckConstraint(
            "decision = 'excluded' or"
            " (upstand_length_mm is not null and owner is not null"
            " and room_class not in ('other', 'unknown'))",
            name="accepted_is_defined",
        ),
        CheckConstraint(
            "(source = 'manual') = (contour is not null and edges is not null)",
            name="manual_has_contour",
        ),
        CheckConstraint("jsonb_typeof(contour) = 'array'", name="contour_is_array"),
        CheckConstraint("jsonb_typeof(edges) = 'array'", name="edges_is_array"),
        CheckConstraint("jsonb_typeof(reasons) = 'array'", name="reasons_is_array"),
        CheckConstraint("(source = 'engine') = (outline is not null)", name="engine_has_outline"),
        CheckConstraint("jsonb_typeof(outline) = 'array'", name="outline_is_array"),
        CheckConstraint("linked_x_norm between 0 and 1", name="linked_x_norm_range"),
        CheckConstraint("linked_y_norm between 0 and 1", name="linked_y_norm_range"),
        CheckConstraint(
            "(linked_x_norm is null) = (linked_y_norm is null)"
            " and (linked_x_norm is null or source = 'manual')",
            name="linked_is_manual",
        ),
    )
