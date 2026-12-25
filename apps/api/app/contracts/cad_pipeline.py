"""Контракт общего состояния конвейера CAD ревизии: по листу и виду, одним ответом."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel

from app.contracts.cad_constructions import CadSheetFloorTitle
from app.domain import JobStatus

CadSheetState = Literal["done", "review", "running", "failed", "idle"]


class CadPipelineStageRead(BaseModel):
    """Последнее задание этапа: статус задания, ход и итог текущей попытки."""

    job_id: UUID
    job_type: str
    status: JobStatus
    progress: float | None
    stage: str | None
    # Итог текущей попытки (`result_status` результата); `null` - итога нет (идёт, отказ).
    result_status: str | None
    error_code: str | None
    created_at: datetime
    finished_at: datetime | None
    # Порог качества итога (только `cad_walls`): `review` - результат есть и доступен, но требует
    # проверки человеком, причины - в `quality_reasons`; `null` - итог не оценивался.
    quality_status: Literal["ok", "review"] | None = None
    quality_reasons: list[str] = []


class CadPipelineStaleRead(BaseModel):
    """Этап листа выполнен версией движка или генератора, отличной от закреплённой (pins.json)."""

    stage: Literal["convert", "walls", "zones"]
    # Вид этапа конструкций; у преобразования и зон (они по листу) - `null`.
    view: int | None
    # Версия, которой выполнен этап; `null` - версия неизвестна.
    was: str | None
    now: str


class CadPipelineViewRead(BaseModel):
    page: int
    view: int
    has_dxf: bool
    walls: CadPipelineStageRead | None
    zones: CadPipelineStageRead | None
    # Зоны хранятся по листу, а не по виду: одно и то же число у всех видов страницы.
    zones_count: int
    # Все зоны листа созданы авторазметкой и человеком не тронуты: ручной запуск разметки
    # удалит их и создаст заново.
    zones_recreatable: bool = False
    # Действующее одобрение вида (после проверки человеком).
    approved: bool
    # Открытые замечания вида: замечание можно поставить и после одобрения, поэтому «проверено»
    # - это одобрение без открытых замечаний.
    open_remarks: int = 0
    routes: CadPipelineStageRead | None
    # Действующее принятие трасс по последнему заданию трасс вида.
    routes_accepted: bool
    floor3d: CadPipelineStageRead | None


class CadPipelineSheetRead(BaseModel):
    page_index: int
    page_label: str | None
    # Название листа: штамп, а без него — название из паспорта листа, затем подпись страницы.
    title: str | None
    # Название листа содержит слово «план» или паспорт листа — план этажа (ADR-0045): такие листы
    # входят в массовый запуск.
    is_plan: bool
    # Есть действующая калибровка листа.
    calibrated: bool
    # Заголовок плана (корпус, секция, этаж) из последнего успешного `cad_walls` листа;
    # конструкций нет, заголовок не найден или задание старше cad_walls v1.5 — `null`.
    floor_title: CadSheetFloorTitle | None = None
    # Задание, чей результат показывается: самое новое готовое по листу, без него - самое новое.
    convert: CadPipelineStageRead | None
    # Более новое задание после показываемого (идёт или упало) - обновление CAD листа; `null` - нет.
    update: CadPipelineStageRead | None = None
    # Каким масштабом сделано это задание: калибровкой человека или движком по размерным цепочкам
    # (ADR-0045); `null` - задания нет.
    scale_source: Literal["calibration", "auto"] | None
    # Устаревшие этапы листа: преобразование, конструкции и авто-зоны, выполненные не той версией,
    # что закреплена сейчас. Трассы сюда не входят.
    stale: list[CadPipelineStaleRead] = []
    views: list[CadPipelineViewRead]
    # Состояние листа по этапам CAD, первое подходящее: `running` - задание этапа или обновление в
    # очереди или идёт; `failed` - этап отказал или DXF не выпущен; `idle` - нет преобразования,
    # конструкций или зон; `review` - замечания качества (кроме одобренного листа без зон), вид не
    # одобрен или трассы не приняты;
    # `done` - готово. Не запущенные трассы и 3D DXF готовности не мешают
    # (`services/cad_sheet_state.py`).
    state: CadSheetState


class CadPipelineRead(BaseModel):
    revision_id: UUID
    server_time: datetime
    sheets: list[CadPipelineSheetRead]
