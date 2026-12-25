"""Состояние листа CAD: единственное определение «лист готов».

Считается по общему виду конвейера (`cad_pipeline`), который отдаёт его полем `state`; сводка
проекта (`cad_summary`) и веб-клиент правило не повторяют. Первое подходящее:

1. `running` - задание convert, конструкций, зон или трасс в очереди или идёт, в том числе более
   новое задание-обновление (`update`);
2. `failed` - последнее задание запущенного этапа не `succeeded` (в том числе отменено) или итог
   попытки - `failed`; DXF листа не выпущен - считать нечего;
3. `idle` - преобразования нет, у вида с DXF нет задания конструкций или зон (зоны, размеченные
   человеком без задания, считаются сделанными);
4. `review` - конструкции ниже порога качества, вид с DXF не одобрен человеком или построенные
   трассы не приняты;
5. `done` - всё остальное.

Трассы и 3D DXF не обязательны: не запущенные трассы готовности не мешают, 3D DXF не учитывается.
Калибровка не учитывается: без неё масштаб определяется автоматически. Отказ обновления состояние
не меняет: лист остаётся по показываемому прогону.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from app.contracts.cad_pipeline import (
    CadPipelineSheetRead,
    CadPipelineStageRead,
    CadPipelineViewRead,
    CadSheetState,
)
from app.domain import JobStatus
from app.services.cad import RESULT_NO_CAD

SheetState = CadSheetState

_ACTIVE: Final = (JobStatus.QUEUED, JobStatus.RUNNING)


def _is_failed(stage: CadPipelineStageRead) -> bool:
    return stage.status is not JobStatus.SUCCEEDED or stage.result_status == "failed"


def state_of(
    *,
    convert: CadPipelineStageRead | None,
    update: CadPipelineStageRead | None,
    views: Sequence[CadPipelineViewRead],
) -> SheetState:
    """Состояние по частям листа: для сборки ответа, где самого листа ещё нет."""
    stages = [
        stage
        for stage in (
            convert,
            *(stage for view in views for stage in (view.walls, view.zones, view.routes)),
        )
        if stage is not None
    ]
    if any(stage.status in _ACTIVE for stage in stages) or (
        update is not None and update.status in _ACTIVE
    ):
        return "running"
    if any(_is_failed(stage) for stage in stages):
        return "failed"
    if convert is None:
        return "idle"
    with_dxf = [view for view in views if view.has_dxf]
    if convert.result_status == RESULT_NO_CAD or not with_dxf:
        return "failed"
    if any(
        view.walls is None or (view.zones is None and not view.zones_count) for view in with_dxf
    ):
        return "idle"
    if (
        any(view.walls is not None and view.walls.quality_status == "review" for view in views)
        or any(not view.approved for view in with_dxf)
        or any(view.routes is not None and not view.routes_accepted for view in views)
    ):
        return "review"
    return "done"


def sheet_state(sheet: CadPipelineSheetRead) -> SheetState:
    return state_of(convert=sheet.convert, update=sheet.update, views=sheet.views)
