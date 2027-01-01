"""Контракт черновой выгрузки тома КР по маскам в IFC: состояние задания и отчёт.

Это не выгрузка принятой модели (`cad_model_ifc`): человек файл не принимал.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.contracts.cad_model_ifc import CadModelIfcSkippedRead, CadModelIfcVerificationRead
from app.contracts.cad_slab_preview import SheetFrame
from app.domain import JobStatus


class CadMaskIfcRequest(BaseModel):
    """Том и система координат: в двух системах одного тома стоят разные виды."""

    revision_id: UUID
    frame: SheetFrame


class CadMaskIfcReport(BaseModel):
    """Отчёт выгрузки одного тома: по нему видно, насколько файл полон."""

    preliminary: Literal[True] = True
    revision_id: UUID
    masks_job_id: UUID
    filename: str
    generator_version: str
    # Система координат файла: сетка здания или свои оси тома.
    frame: SheetFrame
    # Выпуск базы, чья сетка у тома служит сеткой здания; пусто - её нет.
    grid_release_id: UUID | None = None
    views_total: int
    views_exported: int
    storeys: int
    # Записанные элементы по виду конструкции Quantor.
    elements: dict[str, int]
    skipped: list[CadModelIfcSkippedRead] = Field(default_factory=list)
    # Виды без класса IFC: записаны как IfcBuildingElementProxy.
    unmapped_kinds: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    # Объём по маскам всего тома, а не тел файла.
    slabs_m3: float
    verticals_m3: float
    beams_m3: float | None = None
    size: int
    sha256: str
    # У записей, сделанных до появления профиля, поля нет.
    view_definition: str = "CoordinationView"


class CadMaskIfcFileRead(BaseModel):
    """Готовый файл: задание, которое его записало, и отчёт."""

    job_id: UUID
    created_at: datetime
    report: CadMaskIfcReport
    verification: CadModelIfcVerificationRead | None = None


class CadMaskIfcRead(BaseModel):
    """Последняя выгрузка тома в одной системе координат и последний готовый файл этой системы."""

    job_id: UUID
    status: JobStatus
    created_at: datetime
    error_message: str | None
    file: CadMaskIfcFileRead | None
