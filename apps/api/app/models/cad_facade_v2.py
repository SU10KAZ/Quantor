"""Легенда отделки и привязки видов фасада к зданию (ADR-0082)."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.mixins import uuid_pk


class CadFacadeLegendItem(Base):
    __tablename__ = "cad_facade_legend_items"

    id: Mapped[UUID] = uuid_pk()
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    job_id: Mapped[UUID] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"))
    revision_id: Mapped[UUID]
    legend_key: Mapped[str] = mapped_column(Text)
    label: Mapped[str] = mapped_column(Text)
    system: Mapped[str] = mapped_column(String(32), default="unknown")
    material_label: Mapped[str] = mapped_column(Text)
    hatch_signature: Mapped[dict[str, object] | None] = mapped_column(JSONB(none_as_null=True))
    fill_rgb: Mapped[list[float] | None] = mapped_column(JSONB(none_as_null=True))
    finish_thickness_mm: Mapped[float | None]
    reveal_depth_mm: Mapped[float | None]
    source_kind: Mapped[str] = mapped_column(String(24), default="observed")
    status: Mapped[str] = mapped_column(String(16), default="candidate")
    decided_by: Mapped[UUID | None]
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        UniqueConstraint("job_id", "legend_key"),
        Index("ix_cad_facade_legend_items_project_revision", "project_id", "revision_id"),
        CheckConstraint(
            "system in ('nvf', 'sftk', 'brick', 'panel', 'stucco', 'metal_cassette', "
            "'stone', 'unknown')",
            name="system_known",
        ),
        CheckConstraint("finish_thickness_mm > 0", name="positive_finish_thickness"),
        CheckConstraint("reveal_depth_mm > 0", name="positive_reveal_depth"),
        CheckConstraint(
            "source_kind in ('observed', 'matched_legend', 'manual_override')",
            name="source_kind_known",
        ),
        CheckConstraint("status in ('candidate', 'accepted', 'rejected')", name="status_known"),
    )


class CadFacadeBinding(Base):
    __tablename__ = "cad_facade_bindings"

    id: Mapped[UUID] = uuid_pk()
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    facade_view_id: Mapped[UUID] = mapped_column(
        ForeignKey("cad_facade_views.id", ondelete="CASCADE"), unique=True
    )
    group_key: Mapped[str | None] = mapped_column(Text)
    binding_status: Mapped[str] = mapped_column(String(16))
    orientation_deg: Mapped[float | None]
    axis_transform: Mapped[dict[str, object] | None] = mapped_column(JSONB(none_as_null=True))
    segments: Mapped[list[dict[str, object]] | None] = mapped_column(JSONB(none_as_null=True))
    depth_planes: Mapped[list[dict[str, object]] | None] = mapped_column(JSONB(none_as_null=True))
    storey_alignment: Mapped[dict[str, object] | list[dict[str, object]] | None] = mapped_column(
        JSONB(none_as_null=True)
    )
    covered_edge_ids: Mapped[list[str] | None] = mapped_column(JSONB(none_as_null=True))
    issues: Mapped[list[dict[str, object]] | None] = mapped_column(JSONB(none_as_null=True))
    decided_by: Mapped[UUID | None]
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        Index("ix_cad_facade_bindings_project_status", "project_id", "binding_status"),
        CheckConstraint(
            "binding_status in ('linked', 'weak', 'ambiguous', 'unlinked', 'conflict', 'manual')",
            name="binding_status_known",
        ),
    )
