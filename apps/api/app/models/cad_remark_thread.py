"""Нить замечания CAD: исполнитель, отметка «Исправлено» и переписка (ADR-0066).

Ключ нити — `(revision_id, remark_key)`, а не строка `cad_remarks`: при переносе замечания на
новый прогон строка новая, а ключ прежний, поэтому история переживает прогон сама. Статуса здесь
нет: «открыто / закрыто» остаётся в `cad_remarks`, «Исправлено, сверьте» — открытое замечание с
отметкой `fixed_at`. События только добавляются.
"""

from __future__ import annotations

import uuid
from datetime import datetime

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
from sqlalchemy.dialects import postgresql as pg
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.mixins import TimestampMixin, uuid_pk

REMARK_EVENT_KINDS: tuple[str, ...] = (
    "comment",
    "assigned",
    "fixed",
    "returned",
    "closed",
    "reopened",
)

_KIND_CHECK = "kind in (" + ", ".join(f"'{value}'" for value in REMARK_EVENT_KINDS) + ")"


class CadRemarkThread(TimestampMixin, Base):
    __tablename__ = "cad_remark_threads"

    id: Mapped[uuid.UUID] = uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        pg.UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        pg.UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    revision_id: Mapped[uuid.UUID] = mapped_column(
        pg.UUID(as_uuid=True),
        ForeignKey("document_revisions.id", ondelete="CASCADE"),
        nullable=False,
    )
    remark_key: Mapped[str] = mapped_column(Text, nullable=False)

    assignee_id: Mapped[uuid.UUID | None] = mapped_column(
        pg.UUID(as_uuid=True), ForeignKey("user_identities.id", ondelete="SET NULL")
    )
    # Имя на момент назначения: список не зависит от судьбы учётной записи.
    assignee_name: Mapped[str | None] = mapped_column(String(200))
    fixed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    fixed_by_name: Mapped[str | None] = mapped_column(String(200))

    __table_args__ = (
        UniqueConstraint("revision_id", "remark_key", name="uq_cad_remark_threads_revision_key"),
        Index("ix_cad_remark_threads_project_id", "project_id"),
        Index("ix_cad_remark_threads_assignee_id", "assignee_id"),
        CheckConstraint("char_length(remark_key) between 1 and 64", name="remark_key_length"),
        CheckConstraint(
            "assignee_name is null or char_length(assignee_name) <= 200",
            name="assignee_name_length",
        ),
        CheckConstraint(
            "fixed_by_name is null or char_length(fixed_by_name) <= 200",
            name="fixed_by_name_length",
        ),
    )


class CadRemarkEvent(Base):
    __tablename__ = "cad_remark_events"

    id: Mapped[uuid.UUID] = uuid_pk()
    thread_id: Mapped[uuid.UUID] = mapped_column(
        pg.UUID(as_uuid=True),
        ForeignKey("cad_remark_threads.id", ondelete="CASCADE"),
        nullable=False,
    )
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    text: Mapped[str | None] = mapped_column(Text)
    # Без внешнего ключа: удаление пользователя не трогает историю.
    author_id: Mapped[uuid.UUID | None] = mapped_column(pg.UUID(as_uuid=True))
    author_name: Mapped[str] = mapped_column(String(200), nullable=False)
    # Время записи, а не начала транзакции: второе действие, ждавшее блокировку, не окажется
    # в истории раньше первого.
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp(), nullable=False
    )

    __table_args__ = (
        Index("ix_cad_remark_events_thread_created", "thread_id", "created_at", "id"),
        CheckConstraint(_KIND_CHECK, name="kind_known"),
        CheckConstraint("text is null or char_length(text) <= 4000", name="text_length"),
        CheckConstraint("char_length(author_name) between 1 and 200", name="author_name_length"),
    )
