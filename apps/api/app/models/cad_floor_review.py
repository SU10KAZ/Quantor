"""Вердикты инженера по пробной геометрии КР. Не изменяют опубликованные маски."""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.mixins import uuid_pk


class CadFloorReview(Base):
    __tablename__ = "cad_floor_reviews"
    __table_args__ = (UniqueConstraint("job_id", "candidate_sha256", "version"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    job_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"))
    inputs_sha256: Mapped[str] = mapped_column(String(64))
    candidate_sha256: Mapped[str] = mapped_column(String(64))
    grid: Mapped[str] = mapped_column(String(64))
    floor: Mapped[int]
    version: Mapped[int]
    approved: Mapped[bool]
    comment: Mapped[str] = mapped_column(String(1000))
    decided_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("user_identities.id"))
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
