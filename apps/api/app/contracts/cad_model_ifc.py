"""Контракт выгрузки модели «Здания» в IFC (ADR-0071): состояние задания и отчёт."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field

from app.domain import JobStatus


class CadModelIfcSkippedRead(BaseModel):
    """Что не вошло в файл: этаж целиком или часть его конструкций, с причиной."""

    building: str
    floor: str
    reason: str
    count: int = 1


class CadModelIfcReport(BaseModel):
    """Отчёт выгрузки: по нему видно, насколько файл полон."""

    floors_total: int
    floors_exported: int
    # Записанные элементы по виду конструкции Quantor.
    elements: dict[str, int]
    skipped: list[CadModelIfcSkippedRead] = Field(default_factory=list)
    # Виды без класса IFC: записаны как IfcBuildingElementProxy.
    unmapped_kinds: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    size: int
    sha256: str


class CadModelIfcFileRead(BaseModel):
    """Готовый файл: задание, которое его записало, и отчёт."""

    job_id: UUID
    created_at: datetime
    report: CadModelIfcReport


class CadModelIfcRead(BaseModel):
    """Последняя выгрузка проекта и последний готовый файл (он может быть от прежней выгрузки)."""

    job_id: UUID
    status: JobStatus
    created_at: datetime
    error_message: str | None
    file: CadModelIfcFileRead | None
