"""Версии ручных поправок уровня в пробной сцене. Контуры остаются в хранилище."""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.mixins import uuid_pk


class CadDraftHeight(Base):
    __tablename__ = "cad_draft_heights"
    __table_args__ = (UniqueConstraint("job_id", "inputs_sha256", "version"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    job_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"))
    inputs_sha256: Mapped[str] = mapped_column(String(64))
    level: Mapped[str] = mapped_column(String(24))
    version: Mapped[int]
    # Версия предыдущего состояния этого уровня; 0 — исходная сборка, NULL — стек пуст.
    undo_to: Mapped[int | None]
    height_mm: Mapped[int | None]
    thickness_mm: Mapped[int | None]
    parts_mm: Mapped[dict[str, int]] = mapped_column(JSONB)
    source: Mapped[str] = mapped_column(String(256))
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("user_identities.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
