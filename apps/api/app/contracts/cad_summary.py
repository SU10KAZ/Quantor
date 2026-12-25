"""Контракт сводки распознавания CAD по проекту: сколько листов в каком состоянии."""

from __future__ import annotations

import uuid

from pydantic import BaseModel, Field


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
