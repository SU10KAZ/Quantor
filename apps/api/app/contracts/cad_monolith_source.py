"""Контракт отчёта «монолит: АР и КР» (ADR-0074): сходятся ли этажи и чем они отличаются.

Отчёт только показывает. `source` - чей монолит станет главным после приёмки листа КР; объёмы, ВОР,
3D, IFC и выпуск базы его не читают. Считает отчёт задание исполнителя, API отдаёт сохранённое.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel

from app.domain import JobStatus

# matched - сошлось; diverged - разошлось; unknown - сравнить нельзя, причина названа.
CadMonolithSourceOutcome = Literal["matched", "diverged", "unknown"]
CadMonolithSource = Literal["kr", "ar", "mixed"]
# used - сравнён с этажом АР; ambiguous - лёг на этаж, но свой ли это лист, не доказано; unplaced -
# пары нет.
CadMonolithSheetState = Literal["used", "ambiguous", "unplaced"]


class CadMonolithSourceSheetRead(BaseModel):
    """Лист или вид КР: куда он лёг, а если никуда - почему."""

    key: str
    document_id: UUID
    revision_id: UUID
    filename: str
    # Номер страницы PDF с единицы.
    page: int
    title: str | None
    # Верх плит вида, мм от нуля проекта.
    levels_mm: list[int]
    # Принял ли лист человек (`approved`); монолит АР заменяет только принятый.
    accepted: bool
    state: CadMonolithSheetState
    reason: str | None


class CadMonolithSourceFloorRead(BaseModel):
    """Этаж «Здания» и монолит КР на его месте. Площади - сечения в плане, м²."""

    key: str
    group_key: str
    group_label: str
    label: str
    level_mm: int | None
    # Лист АР и его страница с единицы.
    revision_id: UUID
    page: int
    # Этаж типового листа: своего плана нет, сравнён тот же план на другой отметке.
    typical: bool
    outcome: CadMonolithSourceOutcome
    reason: str
    source: CadMonolithSource
    kr_sheets: list[str]
    kr_level_mm: int | None = None
    ar_verticals_m2: float | None = None
    kr_verticals_m2: float | None = None
    # Плиты - по наружному контуру, отверстия КР отдельно.
    ar_slab_m2: float | None = None
    kr_slab_m2: float | None = None
    kr_openings_m2: float | None = None
    # Доля сечения вертикалей не на месте: КР вне бетона АР и АР вне бетона КР.
    kr_moved_share: float | None = None
    ar_moved_share: float | None = None
    differences: list[str] = []
    warnings: list[str] = []


class CadMonolithSourceReport(BaseModel):
    """Итог сверки: его считает задание `cad_monolith_source` и он же лежит в хранилище."""

    matched: int
    diverged: int
    unknown: int
    floors: list[CadMonolithSourceFloorRead]
    sheets: list[CadMonolithSourceSheetRead]
    # Что не участвовало целиком: том без масок, документ вне расчёта.
    notes: list[str]


class CadMonolithSourceJobRead(BaseModel):
    """Задание сверки: идёт сейчас или не удалось после сохранённого отчёта."""

    job_id: UUID
    status: JobStatus
    error_message: str | None


class CadMonolithSourceRead(CadMonolithSourceReport):
    # `None` - ещё не сравнивали: этажей, листов и примечаний тогда нет.
    computed_at: datetime | None
    # После сверки менялись листы, приёмка КР или решения, от которых она зависит.
    stale: bool
    job: CadMonolithSourceJobRead | None = None
