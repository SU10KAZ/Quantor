"""Состояние листа: единственное определение «лист готов».

`merged_state` - итог листа по CAD и маскам КР вместе, правило - в её описании.

Состояние CAD (`state_of`) считается по общему виду конвейера (`cad_pipeline`), который отдаёт его
полем `state`; сводка проекта (`cad_summary`) и веб-клиент правило не повторяют. Первое подходящее:

1. `running` - задание convert, конструкций, зон или трасс в очереди или идёт, в том числе более
   новое задание-обновление (`update`);
2. `failed` - последнее задание запущенного этапа не `succeeded` (в том числе отменено) или итог
   попытки - `failed`; DXF листа не выпущен - считать нечего. Отказ авторазметки зон не держит лист,
   если зоны разметил человек или их на чертеже не нашлось;
3. `idle` - преобразования нет, у вида с DXF нет задания конструкций или зон (зоны, размеченные
   человеком без задания, считаются сделанными);
4. `review` - конструкции ниже порога качества, вид с DXF не одобрен человеком или построенные
   трассы не приняты. На листе без зон одобрение вида без открытых замечаний закрывает и
   порог качества: решение человека важнее, причины порога остаются в ответе;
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
# Авторазметка зон не нашла; те же коды в веб-клиенте (`isZonesNotFound`).
_ZONES_NOT_FOUND: Final = frozenset({"CAD_MEP_NOT_BUILT", "CAD_INPUT_INVALID"})


def _is_failed(stage: CadPipelineStageRead) -> bool:
    return stage.status is not JobStatus.SUCCEEDED or stage.result_status == "failed"


def _zones_failed(view: CadPipelineViewRead) -> bool:
    zones = view.zones
    if zones is None or not _is_failed(zones) or view.zones_count:
        return False
    return zones.error_code not in _ZONES_NOT_FOUND


def _quality_holds(view: CadPipelineViewRead) -> bool:
    if view.walls is None or view.walls.quality_status != "review":
        return False
    return not (view.approved and view.zones_count == 0 and not view.open_remarks)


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
    zones = {id(view.zones) for view in views}
    if any(_is_failed(stage) for stage in stages if id(stage) not in zones) or any(
        _zones_failed(view) for view in views
    ):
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
        any(_quality_holds(view) for view in views)
        or any(not view.approved for view in with_dxf)
        or any(view.routes is not None and not view.routes_accepted for view in views)
    ):
        return "review"
    return "done"


def sheet_state(sheet: CadPipelineSheetRead) -> SheetState:
    return state_of(convert=sheet.convert, update=sheet.update, views=sheet.views)


def merged_state(
    *, cad: SheetState | None, mask_status: str | None, has_masks: bool, volume_running: bool
) -> SheetState:
    """Одно состояние листа по CAD и маскам КР. Первое подходящее:

    1. есть маски, `approved` - `done`: «принят» решает только человек;
    2. есть маски, любой другой статус, в том числе `ready`, - `review`;
    3. масок нет, работа CAD есть - состояние CAD;
    4. масок нет, строка КР `failed` - `failed`;
    5. масок нет, строка КР есть, задание тома КР в очереди или идёт - `running`;
    6. остальное - `idle`.

    `cad` пуст, если листа нет в конвейере CAD; `mask_status` пуст, если нет строки КР.
    """
    if has_masks:
        # `ready` - движок построил маски без замечаний, но человек их ещё не принял.
        return "done" if mask_status == "approved" else "review"
    if cad is not None and cad != "idle":
        return cad
    if mask_status == "failed":
        return "failed"
    if mask_status is not None and volume_running:
        return "running"
    return "idle"
