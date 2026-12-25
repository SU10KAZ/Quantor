"""Контракты «Объёмов» на главной проекта (ADR-0067): сохранённый итог расчёта по листам.

Только количества Quantor от движка: данных ВОР Заказчика здесь нет. Складываются только
одинаковые величины одного вида. Не определено - величины нет в списке, а не 0.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from app.contracts.vor_fill import VorObjectSourceRead, VorQuantityRead
from app.domain import JobStatus

VolumeKind = Literal["concrete", "masonry", "partition", "door", "finish", "roof"]


class ProjectVolumeObjectRead(BaseModel):
    """Объект вида: группа конструкций, тип двери, слой отделки или кровли."""

    group_key: str
    title: str
    quantities: list[VorQuantityRead]
    incomplete: bool
    sources: list[VorObjectSourceRead]


class ProjectVolumeGroupRead(BaseModel):
    kind: VolumeKind
    title: str
    # Итог вида; пуст, если величины объектов складывать нельзя (слои отделки и кровли).
    quantities: list[VorQuantityRead]
    incomplete: bool
    incomplete_reason: str | None
    objects: list[ProjectVolumeObjectRead]
    # Почему вида нет; `None` - объекты есть.
    unavailable: str | None


class ProjectVolumesJobRead(BaseModel):
    """Задание расчёта объёмов: идёт сейчас или не удалось после сохранённого итога."""

    job_id: uuid.UUID
    status: JobStatus
    error_message: str | None


class ProjectVolumesRead(BaseModel):
    # `None` - ещё не считали.
    computed_at: datetime | None
    # После расчёта менялись задания CAD или решения человека.
    stale: bool
    sheets_counted: int
    groups: list[ProjectVolumeGroupRead]
    warnings: list[str]
    skipped_sheets: list[str]
    # Состояние расчёта; в сохранённый JSON не пишется.
    job: ProjectVolumesJobRead | None = None
