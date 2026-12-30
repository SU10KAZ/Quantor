"""Контракт выгрузки модели «Здания» в IFC (ADR-0071): состояние задания и отчёт."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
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
    view_definition: str = "CoordinationView"


class CadModelIfcVerificationRead(BaseModel):
    """Проверка готового файла. Успех задания допускает замечания к файлу."""

    job_id: UUID
    status: JobStatus
    created_at: datetime
    finished_at: datetime | None = None
    error_message: str | None = None
    moscow_content_verified: bool | None = None
    moscow_reference_view_ok: bool | None = None
    moscow_entities_ok: bool | None = None
    moscow_schema_ok: bool | None = None
    submission_ready: Literal[False] = False
    issues: list[str] = Field(default_factory=list)
    disallowed_entities: list[str] = Field(default_factory=list)
    schema_issues: list[str] = Field(default_factory=list)
    report_ready: bool = False


class CadModelIfcFileRead(BaseModel):
    """Готовый файл: задание, которое его записало, и отчёт."""

    job_id: UUID
    created_at: datetime
    report: CadModelIfcReport
    verification: CadModelIfcVerificationRead | None = None


class CadModelIfcRead(BaseModel):
    """Последняя выгрузка проекта и последний готовый файл (он может быть от прежней выгрузки)."""

    job_id: UUID
    status: JobStatus
    created_at: datetime
    error_message: str | None
    file: CadModelIfcFileRead | None
