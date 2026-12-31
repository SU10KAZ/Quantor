"""Решение человека по устойчивому отпечатку коллизии в проекте (ADR-0080)."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.dialects import postgresql as pg
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.mixins import TimestampMixin, uuid_pk


class CadClashDecision(TimestampMixin, Base):
    __tablename__ = "cad_clash_decisions"

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(
        pg.UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    clash_fingerprint: Mapped[str] = mapped_column(String(24))
    state: Mapped[str] = mapped_column(String(16))
    dismiss_reason: Mapped[str | None] = mapped_column(Text)
    # Адрес нити сохраняется и после удаления замечания.
    remark_revision_id: Mapped[uuid.UUID | None] = mapped_column(pg.UUID(as_uuid=True))
    remark_key: Mapped[str | None] = mapped_column(String(128))
    decided_by: Mapped[uuid.UUID | None] = mapped_column(
        pg.UUID(as_uuid=True), ForeignKey("user_identities.id", ondelete="SET NULL")
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint(
            "project_id", "clash_fingerprint", name="uq_cad_clash_decisions_project_fingerprint"
        ),
        CheckConstraint("state in ('draft', 'promoted', 'dismissed')", name="state_known"),
    )
