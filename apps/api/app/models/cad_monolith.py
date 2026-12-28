"""Полистовой статус конструктива КР и ключи масок монолита (ADR-0002).

В БД хранятся только агрегированные счётчики, статус проверки и ключ JSON-файла
с полигонами масок в объектном хранилище (`polygons_storage_key`).
"""

from __future__ import annotations

import uuid

from sqlalchemy import (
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


class CadMonolithSheet(TimestampMixin, Base):
    """Статус конструктива и маскирования монолита КР по одному листу ревизии PDF."""

    __tablename__ = "cad_monolith_sheets"

    id: Mapped[uuid.UUID] = uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        pg.UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        pg.UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
    )
    revision_id: Mapped[uuid.UUID] = mapped_column(
        pg.UUID(as_uuid=True),
        ForeignKey("document_revisions.id", ondelete="CASCADE"),
        nullable=False,
    )
    page_index: Mapped[int] = mapped_column(Integer, nullable=False)
    sheet_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    extraction_mode: Mapped[str] = mapped_column(String(32), nullable=False)
    mask_status: Mapped[str] = mapped_column(
        String(32), nullable=False, server_default=text("'ready'"), default="ready"
    )
    building_keys: Mapped[list[str]] = mapped_column(
        pg.JSONB, nullable=False, server_default=text("'[]'::jsonb"), default=list
    )
    title: Mapped[str | None] = mapped_column(String(500), nullable=True)
    elevation_m: Mapped[float | None] = mapped_column(Float, nullable=True)
    counts: Mapped[dict[str, int]] = mapped_column(
        pg.JSONB, nullable=False, server_default=text("'{}'::jsonb"), default=dict
    )
    areas_m2: Mapped[dict[str, float]] = mapped_column(
        pg.JSONB, nullable=False, server_default=text("'{}'::jsonb"), default=dict
    )
    polygons_storage_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    qa_notes: Mapped[list[str]] = mapped_column(
        pg.JSONB, nullable=False, server_default=text("'[]'::jsonb"), default=list
    )
    review_frames: Mapped[list[dict[str, object]]] = mapped_column(
        pg.JSONB, nullable=False, server_default=text("'[]'::jsonb"), default=list
    )

    guide_progress: Mapped[dict[str, object] | None] = mapped_column(pg.JSONB, nullable=True)

    __table_args__ = (
        UniqueConstraint(
            "revision_id",
            "page_index",
            name="uq_cad_monolith_sheets_revision_page",
        ),
        Index("ix_cad_monolith_sheets_revision_page", "revision_id", "page_index"),
        CheckConstraint("page_index >= 1", name="page_index_positive"),
        CheckConstraint(
            "sheet_kind in ('vertical', 'horizontal', 'foundation', 'combined', 'unknown')",
            name="sheet_kind_known",
        ),
        CheckConstraint(
            "extraction_mode in "
            "('vector_hatch', 'vector_legend', 'vector_fill', 'revit_raster_tiles', "
            "'single_raster', 'mixed')",
            name="extraction_mode_known",
        ),
        CheckConstraint(
            "mask_status in ('pending', 'ready', 'needs_review', 'approved', 'failed')",
            name="mask_status_known",
        ),
        CheckConstraint(
            "jsonb_typeof(building_keys) = 'array'",
            name="building_keys_is_array",
        ),
        CheckConstraint("jsonb_typeof(counts) = 'object'", name="counts_is_object"),
        CheckConstraint("jsonb_typeof(areas_m2) = 'object'", name="areas_m2_is_object"),
        CheckConstraint("jsonb_typeof(qa_notes) = 'array'", name="qa_notes_is_array"),
        CheckConstraint("jsonb_typeof(review_frames) = 'array'", name="review_frames_is_array"),
    )
