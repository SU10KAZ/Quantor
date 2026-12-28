"""Контракт экрана «Считаем листы»: ход расчёта проекта после загрузки файлов."""

from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel

from app.contracts.cad_scale_needed import CadScaleNeededItem
from app.services.document_sections import SectionId

CadFirstRunStep = Literal["files", "plans", "contours", "review", "done"]
CadFirstRunDocumentState = Literal[
    "reading",
    "file_failed",
    "excluded",
    "finding_plans",
    "plans_unknown",
    "no_plans",
    "running",
    "needs_scale",
    "needs_rerun",
    "review",
    "failed",
    "idle",
    "done",
]


class CadFirstRunCountsRead(BaseModel):
    """Листы расчёта: планы и листы, по которым уже есть работа, - те же, что в сводке CAD.

    Инвариант: `plans_total` = `plans_done` + `plans_review` + `plans_failed` + `plans_running` +
    `plans_idle`. `plans_scale_needed` и `plans_over_limit` - части этих чисел, а не ещё одни листы.
    """

    # Все страницы документов, участвующих в расчёте.
    pages_total: int
    plans_total: int
    # Контуры построены: лист ждёт проверки или уже принят.
    plans_built: int
    plans_done: int
    plans_review: int
    plans_failed: int
    plans_running: int
    plans_idle: int
    # Без масштаба от человека лист не досчитать.
    plans_scale_needed: int
    # Автозапуск не поставил: сработал предел одновременных листов. Их запускает человек.
    plans_over_limit: int


class CadFirstRunDocumentRead(CadFirstRunCountsRead):
    """PDF-документ проекта: последняя версия файла и что с её листами."""

    document_id: uuid.UUID
    revision_id: uuid.UUID
    name: str
    section: SectionId
    # Первое подходящее состояние; порядок - в `services/cad_first_run.py`.
    state: CadFirstRunDocumentState
    # То же словами: «Считается, 6 из 10», «Нужен масштаб».
    state_label: str
    # Первый лист, которому нужен масштаб или повторный запуск после калибровки.
    scale_sheet: CadScaleNeededItem | None


class CadFirstRunRead(CadFirstRunCountsRead):
    """Ход расчёта проекта. Числа верхнего уровня - по документам, участвующим в расчёте."""

    # Расчёт листов этого проекта начинается сам после загрузки файла.
    auto_start: bool
    # PDF-документы, участвующие в расчёте, и сколько из них уже прочитано.
    documents_total: int
    documents_ready: int
    # Шаг, на котором стоит проект: файлы -> планы -> контуры -> проверка человеком -> готово.
    step: CadFirstRunStep
    # Все PDF-документы проекта, в том числе не участвующие в расчёте (`excluded`).
    documents: list[CadFirstRunDocumentRead]
