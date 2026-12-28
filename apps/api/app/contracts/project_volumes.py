"""Контракты «Объёмов» на главной проекта (ADR-0067): сохранённый итог расчёта по листам.

Только количества Quantor от движка: данных ВОР Заказчика здесь нет. Складываются только
одинаковые величины одного вида. Не определено - величины нет в списке, а не 0.

Разбивка «принято / на проверке» в итоге не хранится: приёмка листа меняется без пересчёта, поэтому
хранится вклад каждого листа, а делится он при чтении по текущему состоянию листов.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from app.contracts.vor_fill import ProjectVolumeSplitRead, VorObjectSourceRead, VorQuantityRead
from app.domain import JobStatus

VolumeKind = Literal[
    "concrete",
    "masonry",
    "partition",
    "door",
    "finish",
    "roof",
    "waterproofing",
    "underground",
]


class ProjectVolumeSourceRead(VorObjectSourceRead):
    """Лист строки и его вклад."""

    # Вклад листа с учётом всех его этажей; `None` - итог сохранён раньше, чем вклад стал храниться.
    quantities: list[VorQuantityRead] | None = None
    incomplete: bool = False


class ProjectVolumeGapRead(BaseModel):
    """Лист, часть конструкций которого в количества вида не вошла."""

    label: str
    revision_id: uuid.UUID
    page_index: int
    view: int
    job_id: uuid.UUID | None = None
    reasons: list[str]


class ProjectVolumeObjectRead(BaseModel):
    """Объект вида: группа конструкций, тип двери, слой отделки или кровли, гидроизоляция."""

    group_key: str
    title: str
    quantities: list[VorQuantityRead]
    incomplete: bool
    sources: list[ProjectVolumeSourceRead]
    # В итогах, сохранённых раньше, пояснения нет.
    note: str | None = None
    # `None` - разбить нечем: итог сохранён раньше, нужен пересчёт.
    split: ProjectVolumeSplitRead | None = None


class ProjectVolumeGroupRead(BaseModel):
    kind: VolumeKind
    title: str
    # Итог вида; пуст, если величины объектов складывать нельзя (слои отделки и кровли,
    # разные основания гидроизоляции).
    quantities: list[VorQuantityRead]
    incomplete: bool
    incomplete_reason: str | None
    objects: list[ProjectVolumeObjectRead]
    # Почему вида нет; `None` - объекты есть.
    unavailable: str | None
    # Складывается по тем же правилам, что `quantities`; `None` - как у объекта либо вида нет.
    split: ProjectVolumeSplitRead | None = None
    gaps: list[ProjectVolumeGapRead] = []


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
