"""Контракты сводки CAD: сколько листов проекта в каком состоянии, в том числе по этажам."""

from __future__ import annotations

import uuid

from pydantic import BaseModel, Field

from app.contracts.cad_pipeline import CadSheetState
from app.services.document_sections import SectionId


class CadDocumentSummaryRead(BaseModel):
    """Сводка состояния листов CAD / монолита КР по одному документу."""

    document_id: uuid.UUID
    sheets_total: int
    sheets_done: int
    sheets_review: int = 0
    sheets_running: int
    sheets_failed: int
    sheets_idle: int


class CadProjectSummaryRead(BaseModel):
    """Листы последних открываемых ревизий проекта по состоянию конвейера CAD.

    Инвариант: `sheets_total` = `sheets_done` + `sheets_review` + `sheets_running` +
    `sheets_failed` + `sheets_idle`.
    """

    sheets_total: int
    # Конструкции и зоны готовы, виды одобрены, построенные трассы приняты (`cad_sheet_state`).
    sheets_done: int
    # Ждёт человека: порог качества конструкций, одобрение вида или принятие трасс.
    sheets_review: int = 0
    # Хоть один этап в очереди или выполняется.
    sheets_running: int
    # Активных этапов нет; этап закончился отказом или DXF листа не выпущен.
    sheets_failed: int
    # Обработка не доведена: нет преобразования, конструкций или зон.
    sheets_idle: int
    # Сколько ревизий учтено (последняя открываемая у каждого PDF-документа проекта).
    documents_total: int
    # Разбивка по документам (последним открываемым ревизиям), включая листы монолита КР.
    documents: list[CadDocumentSummaryRead] = Field(default_factory=list)


class CadSheetCountsRead(BaseModel):
    """Листы по состоянию; `sheets_total` - их сумма, лист считается один раз."""

    sheets_total: int
    sheets_done: int
    sheets_review: int
    sheets_failed: int
    sheets_running: int
    sheets_idle: int


class CadProjectCountsRead(CadSheetCountsRead):
    """Счётчики одного проекта для списка: те же числа, что в сводке проекта."""

    project_id: uuid.UUID


class CadFloorSheetRead(BaseModel):
    """Лист этажа: адрес для перехода и состояние."""

    # `null` - у страницы нет строки листа, открывать по ревизии и странице.
    sheet_id: uuid.UUID | None
    document_id: uuid.UUID
    revision_id: uuid.UUID
    # Страница PDF с 0, в том числе у листов КР.
    page_index: int
    # Раздел документа: `ar`, `kr` и другие.
    section: SectionId
    title: str | None
    state: CadSheetState


class CadFloorStateRead(CadSheetCountsRead):
    """Этаж или уровень без номера (кровля, технический этаж)."""

    # `null` - уровень без номера, его называет `label`.
    floor: int | None
    label: str
    # Лист нескольких этажей стоит на каждом из них: счётчики этажей между собой не складываются.
    sheets: list[CadFloorSheetRead]


class CadFloorGroupRead(BaseModel):
    """Корпус и секция; этажи - снизу вверх."""

    key: str
    label: str
    corps: str | None
    section: str | None
    floors: list[CadFloorStateRead]


class CadProjectFloorsRead(CadSheetCountsRead):
    """Состояние листов по этажам. Счётчики проекта - по листам без повторов, как в сводке."""

    groups: list[CadFloorGroupRead]
    # Листы, у которых этаж не определён ни заголовком плана, ни паспортом.
    unknown_floor: list[CadFloorSheetRead]
    # Первый лист на проверку: корпус, этаж снизу вверх, документ, страница; без этажа - последние.
    next_review: CadFloorSheetRead | None
