"""Конструкции кладки и монолита во вкладке CAD (ADR-0038): величины, параметры, высоты листа.

Маршруты закрыты флагом пространства `cad.export` на сервере; доступ — по пространству, проекту и
ревизии, чужое — 404. Адрес вида — по заданию `cad_pdf_convert` (`job_id`), страница и вид — как у
остальных маршрутов CAD. Величины считает сервер по последнему успешному `cad_walls` вида и
данным человека; в итоги обмера, таблицы MEP и calc они не входят.
"""

from __future__ import annotations

import asyncio
import dataclasses
import uuid
from collections.abc import AsyncGenerator, Callable, Collection, Mapping, Sequence
from contextlib import aclosing
from dataclasses import dataclass
from typing import Annotated, Any, Final

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status
from pydantic import ValidationError

from app.api.v1.cad import _job, _read_artifact_json
from app.api.v1.deps import (
    AuthDep,
    SessionDep,
    SettingsDep,
    StorageDep,
    require,
    require_feature,
)
from app.auth.context import TenantScope
from app.auth.permissions import Permission
from app.auth.resolver import require_authenticated
from app.contracts.cad import CadFrameRead
from app.contracts.cad_constructions import (
    CadConstructionProps,
    CadConstructionPropsBulk,
    CadConstructionPropsPut,
    CadConstructionRead,
    CadConstructionsBulkRead,
    CadConstructionsRead,
    CadConstructionsTotalsRead,
    CadLatestWallsJobRead,
    CadSheetFloorTitle,
    CadSheetLevelsRead,
    CadSheetLevelsWrite,
    CadWallsJobRead,
    CadWallsWarningRead,
    CadWindowLevelsApplyRead,
    WallsDocument,
)
from app.contracts.cad_floor3d import WallsFloorExtras
from app.core.logging import get_logger
from app.domain import JobStatus, JobType
from app.errors import DomainError, ErrorCode, not_found
from app.models import CadZone, Job
from app.services import cad as cad_service
from app.services import (
    cad_building3d,
    cad_constructions,
    cad_facade_windows,
    cad_floor3d,
    cad_lift_openings,
    cad_partitions,
    cad_slab,
    cad_views,
    cad_walls,
    cad_window_levels,
    cad_zones,
)
from app.services import cad_construction_store as store
from app.services import cad_floor3d_store as floor3d_store
from app.services import jobs as jobs_service
from app.services.cad_walls_cache import CachedWalls, walls_cache
from app.services.consistency.doc_questions import DocQuestionCode

router = APIRouter(
    prefix="/projects/{project_id}/cad/{job_id}/views/{page_index}/{view}",
    tags=["cad-constructions"],
    dependencies=[require_feature("cad.export")],
)

ConstructionKey = Annotated[str, Path(min_length=1, max_length=32)]

log = get_logger(__name__)

# Сколько прежних результатов вида просматривать при переносе осиротевших параметров.
OLDER_WALLS_LIMIT: Final = 3


@dataclass(frozen=True, slots=True)
class _Sheet:
    """Лист, на который указывает адрес: родитель, ревизия, страница и вид."""

    parent: Job
    revision_id: uuid.UUID
    page_index: int
    view: int
    project_id: uuid.UUID


@dataclass(frozen=True, slots=True)
class _Walls:
    """Последний успешный результат `cad_walls` вида."""

    job: Job
    sha256: str
    document: WallsDocument
    # Файл как прочитан: 3D-вид берёт из него поля, которых нет в `WallsDocument` (ADR-0039).
    raw: Any
    # Самое свежее задание вида (может быть новее `job`: пересчёт идёт или упал).
    latest: Job
    # Поля 3D-вида из того же файла: разбираются один раз при загрузке, не на каждом обращении.
    extras: WallsFloorExtras
    # Прежние результаты вида (от нового к старому) для переноса осиротевших параметров.
    older: store.OlderWalls
    # Плиты тех же прежних результатов: перенос решений по отверстиям.
    older_extras: floor3d_store.OlderExtras


@dataclass(slots=True)
class ProjectTotalsCache:
    """Данные одного обхода проекта. Файлы, задания и зоны остаются у текущего листа."""

    workspace_id: uuid.UUID
    project_id: uuid.UUID
    project_slab: cad_constructions.ProjectSlab | None
    levels: Mapping[tuple[uuid.UUID, int, int], CadSheetLevelsRead]
    quantities_only: bool = False
    views: cad_facade_windows.LoadedViews | None = None
    partition_heights: tuple[cad_partitions.ScopedHeight, ...] | None = None
    lift_heights: tuple[cad_partitions.ScopedHeight, ...] | None = None
    finishes: dict[tuple[str | None, str | None], cad_constructions.ApartmentFinishing | None] = (
        dataclasses.field(default_factory=dict)
    )

    async def finishing(
        self, session: SessionDep, title: CadSheetFloorTitle | None
    ) -> cad_constructions.ApartmentFinishing | None:
        # Область ответа задают только корпус и секция, в том числе неизвестные.
        scope = (title.corps, title.section) if title else (None, None)
        if scope not in self.finishes:
            self.finishes[scope] = await cad_partitions.apartment_finishing(
                session, project_id=self.project_id, title=title
            )
        return self.finishes[scope]

    async def partition_context(
        self,
        session: SessionDep,
        storage: StorageDep,
        sheet: _Sheet,
        title: CadSheetFloorTitle | None,
        page_zones: Sequence[CadZone] | None,
    ) -> cad_constructions.PartitionContext:
        if self.partition_heights is None:
            self.partition_heights = await cad_partitions.height_answers(
                session, project_id=self.project_id, code=DocQuestionCode.APARTMENT_PARTITION_HEIGHT
            )
        if self.lift_heights is None:
            self.lift_heights = await cad_partitions.height_answers(
                session, project_id=self.project_id, code=DocQuestionCode.LIFT_DOOR_HEIGHT
            )
        zones = []
        if page_zones is None or any(z.kind in cad_partitions.ROOM_KINDS for z in page_zones):
            zones = await cad_partitions.sheet_partition_zones(
                session,
                storage,
                parent=sheet.parent,
                revision_id=sheet.revision_id,
                page_index=sheet.page_index,
                view=sheet.view,
            )
        return cad_constructions.PartitionContext(
            zones=zones,
            height=cad_partitions.height_for_view(self.partition_heights, title),
            lift_door_height=cad_partitions.height_for_view(self.lift_heights, title),
            finishing=await self.finishing(session, title),
        )


async def _sheet(
    session: SessionDep,
    context: TenantScope,
    project_id: uuid.UUID,
    job_id: uuid.UUID,
    page_index: int,
    view: int,
) -> _Sheet:
    """Родитель `cad_pdf_convert` своего пространства и проекта; вид существует в его итоге."""
    found = await jobs_service.get_job(session, workspace_id=context.tenant, job_id=job_id)
    raw_revision = None if found is None else found.payload.get("revision_id")
    try:
        revision_id = uuid.UUID(str(raw_revision))
    except ValueError as error:
        raise not_found("Задание") from error
    parent = await _job(session, context, project_id, revision_id, job_id)
    if parent.job_type is not JobType.CAD_PDF_CONVERT:
        raise not_found("Задание")
    if parent.status is not JobStatus.SUCCEEDED or not cad_service.current_result(parent):
        raise DomainError(ErrorCode.CAD_RESULT_NOT_READY)
    if cad_walls.view_has_dxf(parent, page_index, view) is None:
        raise not_found("Вид")
    return _Sheet(parent, revision_id, page_index, view, project_id)


async def _read_walls(
    storage: StorageDep, sheet: _Sheet, job: Job, *, cache_result: bool = True
) -> tuple[str, CachedWalls]:
    """walls.json успешного задания (через кеш): sha256 файла и разобранное содержимое."""
    result = cad_service.result_of(job)
    attempt = result.get("attempt")
    folder = cad_service.view_folder(sheet.page_index, sheet.view)
    name = f"{folder}/{cad_walls.WALLS_JSON}"
    artifact = cad_service.find_artifact(job, name)
    if type(attempt) is not int or artifact is None:
        raise DomainError(ErrorCode.CAD_ENGINE_FAILED, "walls.json задания не найден")
    sha256 = str(artifact["sha256"])
    # Кеш — только для файла по каноническому ключу попытки; ключ + sha256 неизменяемы.
    storage_key = cad_service.artifact_storage_key(sheet.revision_id, job.id, attempt, name)
    cache_key = (storage_key, sha256) if artifact.get("key") == storage_key else None
    cached = walls_cache.get(cache_key) if cache_key is not None else None
    if cached is None:
        raw = await _read_artifact_json(storage, job, sheet.revision_id, attempt, name)
        if raw is None:
            raise DomainError(ErrorCode.CAD_ENGINE_FAILED, "walls.json задания не найден")
        try:
            # Валидация большого файла — в потоке, не на event loop.
            document = await asyncio.to_thread(WallsDocument.model_validate, raw)
        except ValidationError as error:
            raise DomainError(ErrorCode.CAD_ENGINE_FAILED, "walls.json вне контракта") from error
        cached = CachedWalls(document, raw, int(artifact.get("size") or 0))
        # Последовательный обход проекта может читать горячие листы, но не заполняет
        # кеш процесса одноразовыми парами (исходный JSON, WallsDocument).
        if cache_result and cache_key is not None:
            walls_cache.put(cache_key, cached)
    return sha256, cached


def _older_files(
    storage: StorageDep, sheet: _Sheet, jobs: list[Job], *, cache_result: bool
) -> Callable[[], AsyncGenerator[CachedWalls]]:
    """Прежние файлы вида по одному, лениво; нечитаемый файл пропускается."""

    async def iterate() -> AsyncGenerator[CachedWalls]:
        for job in jobs:
            try:
                _sha256, cached = await _read_walls(storage, sheet, job, cache_result=cache_result)
            except (DomainError, HTTPException):
                log.warning("cad_older_walls_unreadable", walls_job_id=str(job.id))
                continue
            yield cached

    return iterate


def _older_walls(files: Callable[[], AsyncGenerator[CachedWalls]]) -> store.OlderWalls:
    async def iterate() -> AsyncGenerator[WallsDocument]:
        async with aclosing(files()) as items:
            async for cached in items:
                yield cached.document

    return iterate


def _older_extras(
    files: Callable[[], AsyncGenerator[CachedWalls]],
) -> floor3d_store.OlderExtras:
    async def iterate() -> AsyncGenerator[WallsFloorExtras]:
        async with aclosing(files()) as items:
            async for cached in items:
                try:
                    yield await asyncio.to_thread(WallsFloorExtras.model_validate, cached.raw)
                except ValidationError:
                    continue

    return iterate


async def _load_walls(
    session: SessionDep, storage: StorageDep, sheet: _Sheet, *, cache_result: bool = True
) -> _Walls:
    """walls.json последнего успешного задания вида по текущему DXF.

    Нет результата, либо последний успешный посчитан по другому DXF (вид переконвертирован) —
    404 CAD_WALLS_NOT_READY: величины по устаревшей геометрии не показываются.
    """
    jobs = await cad_walls.walls_jobs_of_view(
        session, parent=sheet.parent, page_index=sheet.page_index, view=sheet.view
    )
    dxf = cad_walls.view_has_dxf(sheet.parent, sheet.page_index, sheet.view)
    dxf_sha256 = None if dxf is None else dxf.get("sha256")
    succeeded = [job for job in jobs if job.status is JobStatus.SUCCEEDED]
    ready = next(
        (job for job in succeeded if job.payload.get("view_dxf_sha256") == dxf_sha256), None
    )
    if ready is None:
        issue: dict[str, str | int | None] | None = None
        if jobs:
            issue = {"job_status": jobs[0].status.value, "job_id": str(jobs[0].id)}
            if succeeded:
                issue["reason"] = "dxf_changed"
        raise DomainError(ErrorCode.CAD_WALLS_NOT_READY, issue=issue)
    sha256, cached = await _read_walls(storage, sheet, ready, cache_result=cache_result)
    try:
        extras = await asyncio.to_thread(WallsFloorExtras.model_validate, cached.raw)
    except ValidationError as error:
        raise DomainError(ErrorCode.CAD_ENGINE_FAILED, "walls.json вне контракта") from error
    # Источники геометрии для переноса параметров — прежние успешные задания, в том числе по
    # другому DXF; свежее `ready` с чужим DXF сюда не попадает.
    older_jobs = succeeded[succeeded.index(ready) + 1 :][:OLDER_WALLS_LIMIT]
    older = _older_files(storage, sheet, older_jobs, cache_result=cache_result)
    return _Walls(
        ready,
        sha256,
        cached.document,
        cached.raw,
        jobs[0],
        extras,
        _older_walls(older),
        _older_extras(older),
    )


async def _load_props(session: SessionDep, sheet: _Sheet, walls: _Walls) -> store.PropsLoad:
    """Параметры листа; осиротевшие после пересчёта переносятся на конструкции по геометрии."""
    loaded = await store.reconcile_orphan_props(
        session,
        revision_id=sheet.revision_id,
        page_index=sheet.page_index,
        view=sheet.view,
        current=[*walls.document.constructions, *walls.document.frame_partitions],
        slab_ids=cad_constructions.slab_ids(walls.extras.slab),
        older=walls.older,
    )
    return await _checked_slabs(session, sheet, walls, loaded)


async def _checked_slabs(
    session: SessionDep, sheet: _Sheet, walls: _Walls, loaded: store.PropsLoad
) -> store.PropsLoad:
    """«Принято» у плиты действует, пока её контур тот же, что принимал человек (ADR-0038)."""
    # Построение отпечатков повторяет разбор всех отверстий и их привязку к частям плиты.
    if not any(
        key in loaded.props and loaded.props[key][1]
        for key in cad_constructions.slab_ids(walls.extras.slab)
    ):
        return dataclasses.replace(loaded, stale_slabs=())
    current = cad_slab.slab_outlines(walls.extras)
    if not any(entry[1] for key, entry in loaded.props.items() if key in current):
        return dataclasses.replace(loaded, stale_slabs=())
    stored = await store.load_accepted_outlines(
        session, revision_id=sheet.revision_id, page_index=sheet.page_index, view=sheet.view
    )
    accepted = {
        key: None if raw is None else cad_slab.SlabOutline.model_validate(raw)
        for key, raw in stored.items()
        if key in current
    }
    props, stale = cad_slab.drop_stale_acceptance(loaded.props, accepted, current)
    return dataclasses.replace(loaded, props=props, stale_slabs=tuple(stale))


def _slab_outline_rows(walls: _Walls) -> dict[str, dict[str, object]]:
    return {
        key: outline.model_dump(mode="json")
        for key, outline in cad_slab.slab_outlines(walls.extras).items()
    }


async def hole_decisions(
    session: SessionDep, sheet: _Sheet, walls: _Walls, *, persist: bool = False
) -> tuple[dict[str, bool], int]:
    """Решения по отверстиям плиты листа с переносом после пересчёта и число записанных.

    `persist` - только у запроса, который сам делает commit; остальные переносят в памяти.
    """
    return await floor3d_store.reconcile_hole_decisions(
        session,
        revision_id=sheet.revision_id,
        page_index=sheet.page_index,
        view=sheet.view,
        current=walls.extras,
        older=walls.older_extras,
        persist=persist,
    )


def _require_seen_slab(
    walls: _Walls, keys: Collection[str], accepted: bool | None, seen_sha256: str | None
) -> None:
    """Плиту принимают по тому результату, который видел человек: адрес `slab` не меняется."""
    if not accepted or seen_sha256 is None or seen_sha256 == walls.sha256:
        return
    slabs = cad_constructions.slab_ids(walls.extras.slab)
    if any(key in slabs for key in keys):
        raise DomainError(ErrorCode.CAD_WALLS_CHANGED)


async def _slabs(
    session: SessionDep, sheet: _Sheet, walls: _Walls
) -> list[cad_constructions.SlabInput]:
    """Части плиты листа с отверстиями, включёнными решениями человека (как в 3D); нет — []."""
    if walls.extras.slab is None or not walls.extras.slab_holes:
        return cad_slab.slab_inputs(walls.extras, {})
    decisions, _carried = await hole_decisions(session, sheet, walls)
    return cad_slab.slab_inputs(walls.extras, decisions)


def _stored_entry(props: Mapping[str, store.PropsEntry], key: str) -> store.PropsEntry | None:
    """Запись параметров конструкции; у части плиты `slab-N` без своей записи — параметры `slab`.

    Так же расчёт листа берёт параметры дополнительной части плиты: правка частью не должна
    начинаться с пустых параметров и молча обрывать наследование. Принятие не наследуется:
    у унаследованной записи оно сброшено, каждую часть принимает человек отдельно.
    """
    entry = props.get(key)
    if entry is None and key.startswith(f"{cad_constructions.SLAB_ID}-"):
        main = props.get(cad_constructions.SLAB_ID)
        return (main[0], False) if main else None
    return entry


def _known_keys(walls: _Walls) -> set[str]:
    """Адреса конструкций листа: стены, перегородки и части плиты, если плита есть в файле."""
    known = {c.id for c in (*walls.document.constructions, *walls.document.frame_partitions)}
    known.update(cad_constructions.slab_ids(walls.extras.slab))
    return known


async def _sheet_frame(storage: StorageDep, sheet: _Sheet) -> CadFrameRead | None:
    """Кадр вида листа (мм DXF -> pt) по scale.json и cad_checks.json; нет попытки - None."""
    attempt = cad_service.current_result(sheet.parent).get("attempt")
    if type(attempt) is not int:
        return None
    folder = cad_service.view_folder(sheet.page_index, sheet.view)
    scale = cad_views.scale_from(
        await _read_artifact_json(
            storage, sheet.parent, sheet.revision_id, attempt, f"{folder}/scale.json"
        )
    )
    cad_checks = await _read_artifact_json(
        storage, sheet.parent, sheet.revision_id, attempt, f"{folder}/cad_checks.json"
    )
    return cad_views.frame_from(scale, cad_checks)


async def door_zones_mm(
    session: SessionDep,
    storage: StorageDep,
    sheet: _Sheet,
    *,
    page_zones: Sequence[CadZone] | None = None,
) -> tuple[list[cad_floor3d.DoorZoneMm], list[tuple[str, str]]]:
    """Зоны двери страницы в мм DXF по кадру вида; не удалось перевести — предупреждение."""
    if page_zones is None:
        page_zones = await cad_zones.list_zones(
            session, revision_id=sheet.revision_id, page_index=sheet.page_index
        )
    zones = [zone for zone in page_zones if zone.kind == "door" and zone.door_height_mm is not None]
    if not zones:
        return [], []
    frame = await _sheet_frame(storage, sheet)
    page = (
        await cad_zones.page_scales(
            session, revision_id=sheet.revision_id, page_indexes={sheet.page_index}
        )
    ).get(sheet.page_index)
    geometry = None if page is None else page.geometry
    origin = None if frame is None else frame.origin_pt
    factor = None if frame is None else frame.mm_per_pdf_point
    reason: str | None = None
    if frame is None or not frame.confirmed:
        reason = frame.reason if frame is not None and frame.reason else "кадр вида не установлен"
    elif geometry is None:
        reason = "нет геометрии страницы"
    if reason is not None or geometry is None or origin is None or factor is None:
        message = f"Зоны двери не сопоставлены с проёмами: {reason or 'кадр неполон'}."
        return [], [("door_zones_unmapped", message)]
    mapped = cad_floor3d.door_zones_to_mm(
        [
            cad_floor3d.DoorZoneNormalized(
                [list(point) for point in zone.points], int(zone.door_height_mm or 0)
            )
            for zone in zones
        ],
        page_width_pt=float(geometry.display_width_pt),
        page_height_pt=float(geometry.display_height_pt),
        origin_pt=origin,
        mm_per_pdf_point=factor,
    )
    return mapped, []


async def facade_window_heights(
    session: SessionDep,
    storage: StorageDep,
    sheet: _Sheet,
    walls: _Walls,
    overrides: CadSheetLevelsRead,
    project_slab: cad_constructions.ProjectSlab | None,
    *,
    shared: ProjectTotalsCache | None = None,
) -> cad_facade_windows.FacadeMatch:
    """Высоты окон листа без `opening_height_mm` (ADR-0048): общие для 3D и объёма кладки.

    Приоритет: принятый вид фасада, затем ручной ввод листа (проверен человеком), затем вид-кандидат
    фасада (только 3D, в объём не идёт), затем высоты нет. Сопоставление - общий расчёт
    `cad_facade_windows.sheet_window_heights` (его же зовёт 3D здания); здесь - чтение видов и
    кадра листа. Нет окон без высоты или нет видов - замечаний нет; кадр листа не подтверждён или
    осей нет - карта фасадов пустая и замечание.
    """
    openings = walls.document.openings
    if not any(o.kind == "window" and o.opening_height_mm is None for o in openings):
        return cad_facade_windows.FacadeMatch()
    workspace_id = sheet.parent.workspace_id
    if workspace_id is None:
        loaded = cad_facade_windows.LoadedViews([])
    elif shared is not None and shared.views is not None:
        loaded = shared.views
    else:
        loaded = await cad_facade_windows.load_views(
            session, workspace_id=workspace_id, project_id=sheet.project_id
        )
        if shared is not None:
            # Кандидаты нужны для предупреждений листа и 3D. ВОР берёт только принятые
            # высоты и ручной ввод. Без принятых видов не нужны кадр и обход контуров плиты.
            if shared.quantities_only:
                loaded = dataclasses.replace(loaded, views=[v for v in loaded.views if v.accepted])
            shared.views = loaded
    axes = await _facade_axes(storage, sheet, walls) if loaded.views else None
    levels = cad_constructions.effective_levels(walls.document.heights, overrides, project_slab)
    title = walls.document.heights.title
    slab = walls.extras.slab
    return cad_facade_windows.sheet_window_heights(
        loaded=loaded,
        openings=openings,
        extras=walls.extras.openings,
        slab_rings=None if slab is None else slab.rings,
        axes=axes,
        corps=None if title is None else title.corps,
        section=None if title is None else title.section,
        level=cad_facade_windows.SheetLevel(
            floor_z_mm=levels.opening_floor_z_mm,
            floor_height_mm=levels.floor_height.value_mm,
            elevation_known=levels.elevation_mm is not None,
        ),
        manual_sill_mm=overrides.window_sill_mm,
        manual_head_mm=overrides.window_head_mm,
    )


async def _facade_axes(
    storage: StorageDep, sheet: _Sheet, walls: _Walls
) -> cad_facade_windows.SheetAxes:
    """Оси плана листа в мм по кадру вида; кадр не подтверждён или осей нет - причина."""
    no_frame = "facade_windows_no_frame"
    try:
        frame = await _sheet_frame(storage, sheet)
    except (HTTPException, DomainError, ValueError, ValidationError, OSError) as error:
        log.warning("cad_facade_frame_unreadable", error=type(error).__name__)
        return cad_facade_windows.SheetAxes(
            issue=cad_facade_windows.MatchIssue(
                no_frame, "Окна по фасадам не сопоставлены: кадр вида листа не читается."
            )
        )
    if frame is None or not frame.confirmed:
        reason = frame.reason if frame is not None and frame.reason else "кадр вида не установлен"
        return cad_facade_windows.SheetAxes(
            issue=cad_facade_windows.MatchIssue(
                no_frame, f"Окна по фасадам не сопоставлены: {reason}"
            )
        )
    axes = cad_building3d.axes_in_mm(walls.raw, frame)
    if not axes.vertical and not axes.horizontal:
        return cad_facade_windows.SheetAxes(
            issue=cad_facade_windows.MatchIssue(
                "facade_windows_no_axes",
                "Окна по фасадам не сопоставлены: на плане нет осей "
                f"({axes.message or 'нет осей'}).",
            )
        )
    return cad_facade_windows.SheetAxes(axes.vertical, axes.horizontal)


async def _totals(
    session: SessionDep,
    storage: StorageDep,
    sheet: _Sheet,
    walls: _Walls,
    loaded: store.PropsLoad | None = None,
    excluded: frozenset[str] = frozenset(),
    slab_left: Mapping[str, float] | None = None,
    *,
    shared: ProjectTotalsCache | None = None,
    page_zones: Sequence[CadZone] | None = None,
) -> tuple[cad_constructions.SheetResult, CadSheetLevelsRead]:
    """Расчёт листа; `loaded` — сверенные параметры вызывающего (после записи читаются заново).

    `excluded` — конструкции, части плиты и проёмы общего плана этажа, посчитанные на планах его
    частей (ADR-0065); `slab_left` — доли частей плиты общего плана, оставшиеся в расчёте.
    Параметры и принятые контуры сверяются по полному файлу: иначе они выглядели бы осиротевшими.
    """
    if shared is None:
        levels = await store.load_levels(
            session, revision_id=sheet.revision_id, page_index=sheet.page_index, view=sheet.view
        )
    else:
        if (
            shared.project_id != sheet.project_id
            or shared.workspace_id != sheet.parent.workspace_id
        ):
            raise ValueError("Лист не принадлежит проекту расчёта")
        levels = shared.levels[sheet.revision_id, sheet.page_index, sheet.view]
    if loaded is None:
        loaded = await _load_props(session, sheet, walls)
    else:
        props_now = await store.load_props(
            session, revision_id=sheet.revision_id, page_index=sheet.page_index, view=sheet.view
        )
        loaded = await _checked_slabs(
            session, sheet, walls, dataclasses.replace(loaded, props=props_now)
        )
    # Толщина плиты проекта из разреза (ADR-0039) сильнее walls.json, слабее переопределения листа.
    project_slab = (
        await store.load_project_slab(session, project_id=sheet.project_id)
        if shared is None
        else shared.project_slab
    )
    slabs = await _slabs(session, sheet, walls)
    # Высота маячного ряда внутриквартирных перегородок и зоны квартир листа.
    title = walls.document.heights.title
    if shared is None:
        partition = await cad_partitions.load_partition_context(
            session,
            storage,
            title=title,
            project_id=sheet.project_id,
            parent=sheet.parent,
            revision_id=sheet.revision_id,
            page_index=sheet.page_index,
            view=sheet.view,
        )
    else:
        partition = await shared.partition_context(session, storage, sheet, title, page_zones)
    # Разрывы у лифтового холла получают высоту проёма из принятого ответа (один раз до расчёта).
    lift = cad_lift_openings.apply_lift_door_heights(walls.document, walls.extras, partition)
    # Высоты окон по видам фасадов: в объём - только с принятым видом (считает compute_sheet).
    facades = await facade_window_heights(
        session, storage, sheet, walls, levels, project_slab, shared=shared
    )
    # Высота двери из зоны человека сильнее высоты листа и ответа проекта (ADR-0038 п. 3).
    door_zones, zone_issues = await door_zones_mm(session, storage, sheet, page_zones=page_zones)
    document = cad_floor3d.apply_door_zones(lift.document, door_zones)
    if excluded:
        document = cad_constructions.without_items(document, excluded)
        slabs = [slab for slab in slabs if slab.id not in excluded]
    if slab_left:
        slabs = [dataclasses.replace(s, share=slab_left.get(s.id, 1.0)) for s in slabs]
    result = await _compute(
        document,
        loaded,
        levels,
        project_slab,
        slabs,
        partition,
        facades.heights,
    )
    extra = [*lift.warnings, *zone_issues, *cad_facade_windows.grouped_warnings(facades.issues)]
    if extra:
        result = dataclasses.replace(
            result, partition_warnings=[*result.partition_warnings, *extra]
        )
    return result, levels


async def _compute(
    document: WallsDocument,
    loaded: store.PropsLoad,
    levels: CadSheetLevelsRead,
    project_slab: cad_constructions.ProjectSlab | None,
    slabs: Sequence[cad_constructions.SlabInput],
    partition: cad_constructions.PartitionContext | None,
    window_heights: Mapping[str, cad_facade_windows.FacadeWindowHeight] | None = None,
) -> cad_constructions.SheetResult:
    # Аргументы — pydantic-модели и dataclass, не ORM: расчёт идёт в потоке, не на event loop.
    result = await asyncio.to_thread(
        cad_constructions.compute_sheet,
        document,
        loaded.props,
        levels,
        project_slab,
        slabs,
        partition,
        window_heights,
    )
    summary = result.summary.model_copy(
        update={"orphaned_props": loaded.orphaned, "props_carried_over": loaded.carried_over}
    )
    return dataclasses.replace(result, summary=summary)


def _totals_read(
    result: cad_constructions.SheetResult, levels: CadSheetLevelsRead
) -> CadConstructionsTotalsRead:
    return CadConstructionsTotalsRead(
        heights=result.heights,
        sheet_levels=levels,
        totals=result.totals,
        summary=result.summary,
    )


@router.get(
    "/constructions",
    response_model=CadConstructionsRead,
    summary="Конструкции вида: геометрия, вычисленные величины, параметры и итоги",
    dependencies=[require(Permission.DOCUMENT_READ)],
)
async def read_cad_constructions(
    project_id: uuid.UUID,
    job_id: uuid.UUID,
    page_index: int,
    view: int,
    session: SessionDep,
    context: AuthDep,
    storage: StorageDep,
) -> CadConstructionsRead:
    sheet = await _sheet(session, context, project_id, job_id, page_index, view)
    walls = await _load_walls(session, storage, sheet)
    # Порядок записи един у всех запросов: сначала параметры, потом отверстия (взаимоблокировка).
    loaded = await _load_props(session, sheet, walls)
    decisions, holes_carried = await hole_decisions(session, sheet, walls, persist=True)
    result, levels = await _totals(session, storage, sheet, walls, loaded)
    if result.summary.props_carried_over or holes_carried:
        # Перенос параметров и решений на новые адреса — запись в базу при чтении.
        await session.commit()
    document = walls.document
    warnings = [
        CadWallsWarningRead(code=w.code, message=w.message) for w in document.checks.warnings
    ]
    warnings.extend(
        CadWallsWarningRead(code=code, message=message)
        for code, message in result.partition_warnings
    )
    if loaded.stale_slabs:
        warnings.append(
            CadWallsWarningRead(
                code="slab_acceptance_stale",
                message=(
                    "Плита изменилась после принятия или её контур не был сохранён, отметка "
                    "«Принято» снята: проверьте плиту и примите заново"
                ),
            )
        )
    unreviewed = cad_floor3d.unreviewed_holes_warning(walls.extras, decisions)
    if unreviewed is not None:
        warnings.append(CadWallsWarningRead(code=unreviewed[0], message=unreviewed[1]))
    if result.summary.orphaned_props:
        warnings.append(
            CadWallsWarningRead(
                code="props_orphaned",
                message=(
                    f"Параметры {result.summary.orphaned_props} конструкций не найдены после "
                    "пересчёта листа и не применены: задайте их заново"
                ),
            )
        )
    return CadConstructionsRead(
        **_totals_read(result, levels).model_dump(),
        job_id=sheet.parent.id,
        page_index=page_index,
        view=view,
        walls_job_id=walls.job.id,
        walls_sha256=walls.sha256,
        latest_walls_job=CadLatestWallsJobRead(
            id=walls.latest.id,
            status=walls.latest.status,
            error_code=walls.latest.error_code,
            error_message=walls.latest.error_message,
            created_at=walls.latest.created_at,
        ),
        generator=document.generator,
        params_version=document.params_version,
        params_sha256=document.params_sha256,
        dxf_sha256=document.dxf_sha256,
        constructions=result.constructions,
        openings=result.openings,
        warnings=warnings,
        hints_applied=document.hints_applied,
    )


@router.put(
    "/constructions/props:bulk",
    response_model=CadConstructionsBulkRead,
    summary="Применить параметры к нескольким конструкциям (слияние переданных полей)",
    dependencies=[require(Permission.DOCUMENT_UPLOAD)],
)
async def bulk_cad_construction_props(
    project_id: uuid.UUID,
    job_id: uuid.UUID,
    page_index: int,
    view: int,
    body: CadConstructionPropsBulk,
    session: SessionDep,
    context: AuthDep,
    storage: StorageDep,
) -> CadConstructionsBulkRead:
    sheet = await _sheet(session, context, project_id, job_id, page_index, view)
    walls = await _load_walls(session, storage, sheet)
    keys = list(dict.fromkeys(body.keys))
    known = _known_keys(walls)
    unknown = [key for key in keys if key not in known]
    if unknown:
        raise DomainError(
            ErrorCode.VALIDATION_FAILED, f"Конструкции не найдены в результате вида: {len(unknown)}"
        )
    _require_seen_slab(walls, keys, body.accepted, body.walls_sha256)
    loaded = await _load_props(session, sheet, walls)
    current = loaded.props
    updates: dict[str, store.PropsEntry] = {}
    for key in keys:
        old_props, old_accepted = _stored_entry(current, key) or (CadConstructionProps(), False)
        new_props = store.merge_props(old_props, body.props_patch)
        new_accepted = old_accepted if body.accepted is None else body.accepted
        # Ответ человека об устаревшем принятии плиты пишется, даже если значение то же.
        answered = body.accepted is not None and key in loaded.stale_slabs
        if new_props != old_props or new_accepted != old_accepted or answered:
            updates[key] = (new_props, new_accepted)
    await store.save_props(
        session,
        workspace_id=context.tenant,
        revision_id=sheet.revision_id,
        page_index=page_index,
        view=view,
        entries=updates,
        slab_outlines=_slab_outline_rows(walls),
        user_id=context.principal.user_id,
    )
    result, levels = await _totals(session, storage, sheet, walls, loaded)
    response = CadConstructionsBulkRead(
        **_totals_read(result, levels).model_dump(), changed=len(updates)
    )
    await session.commit()
    return response


@router.put(
    "/constructions/{construction_key}/props",
    response_model=CadConstructionRead,
    summary="Заменить параметры конструкции; ответ — конструкция с пересчётом",
    dependencies=[require(Permission.DOCUMENT_UPLOAD)],
)
async def put_cad_construction_props(
    project_id: uuid.UUID,
    job_id: uuid.UUID,
    page_index: int,
    view: int,
    construction_key: ConstructionKey,
    body: CadConstructionPropsPut,
    session: SessionDep,
    context: AuthDep,
    storage: StorageDep,
) -> CadConstructionRead:
    sheet = await _sheet(session, context, project_id, job_id, page_index, view)
    walls = await _load_walls(session, storage, sheet)
    if construction_key not in _known_keys(walls):
        raise not_found("Конструкция")
    _require_seen_slab(walls, [construction_key], body.accepted, body.walls_sha256)
    loaded = await _load_props(session, sheet, walls)
    existing = _stored_entry(loaded.props, construction_key)
    accepted = body.accepted if body.accepted is not None else (existing[1] if existing else False)
    await store.save_props(
        session,
        workspace_id=context.tenant,
        revision_id=sheet.revision_id,
        page_index=page_index,
        view=view,
        entries={construction_key: (body.props, accepted)},
        slab_outlines=_slab_outline_rows(walls),
        user_id=context.principal.user_id,
    )
    result, _levels = await _totals(session, storage, sheet, walls, loaded)
    updated = next(c for c in result.constructions if c.id == construction_key)
    await session.commit()
    return updated


@router.put(
    "/levels",
    response_model=CadConstructionsTotalsRead,
    summary="Задать высоты листа (этаж, плита, дверь); пустое поле — значение из walls.json",
    dependencies=[require(Permission.DOCUMENT_UPLOAD)],
)
async def put_cad_sheet_levels(
    project_id: uuid.UUID,
    job_id: uuid.UUID,
    page_index: int,
    view: int,
    body: CadSheetLevelsWrite,
    session: SessionDep,
    context: AuthDep,
    storage: StorageDep,
) -> CadConstructionsTotalsRead:
    sheet = await _sheet(session, context, project_id, job_id, page_index, view)
    walls = await _load_walls(session, storage, sheet)
    await store.save_levels(
        session,
        workspace_id=context.tenant,
        revision_id=sheet.revision_id,
        page_index=page_index,
        view=view,
        levels=body,
        user_id=context.principal.user_id,
    )
    result, levels = await _totals(session, storage, sheet, walls)
    response = _totals_read(result, levels)
    await session.commit()
    return response


@router.post(
    "/window-levels/apply-to-section",
    response_model=CadWindowLevelsApplyRead,
    summary="Применить подоконник и высоту окна листа ко всем листам его корпуса и секции",
    dependencies=[require(Permission.DOCUMENT_UPLOAD)],
)
async def apply_cad_window_levels_to_section(
    project_id: uuid.UUID,
    job_id: uuid.UUID,
    page_index: int,
    view: int,
    session: SessionDep,
    context: AuthDep,
    storage: StorageDep,
    dry_run: Annotated[
        bool, Query(description="Только посчитать листы секции, ничего не записывая")
    ] = False,
) -> CadWindowLevelsApplyRead:
    sheet = await _sheet(session, context, project_id, job_id, page_index, view)
    walls = await _load_walls(session, storage, sheet)
    levels = await store.load_levels(
        session, revision_id=sheet.revision_id, page_index=page_index, view=view
    )
    if levels.window_sill_mm is None or levels.window_head_mm is None:
        raise DomainError(
            ErrorCode.VALIDATION_FAILED,
            "На листе не заданы подоконник и высота окна: сохраните их и повторите",
        )
    source = cad_window_levels.SectionSheet(
        revision_id=sheet.revision_id,
        page_index=page_index,
        view=view,
        label=f"Лист {page_index + 1}",
        title=walls.document.heights.title,
    )
    response = await cad_window_levels.apply_to_section(
        session,
        storage,
        workspace_id=context.tenant,
        project_id=project_id,
        source=source,
        sill_mm=levels.window_sill_mm,
        head_mm=levels.window_head_mm,
        user_id=context.principal.user_id,
        dry_run=dry_run,
    )
    await session.commit()
    return response


@router.post(
    "/walls",
    response_model=CadWallsJobRead,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Пересчитать конструкции вида: поставить задание cad_walls",
    dependencies=[require(Permission.DOCUMENT_UPLOAD)],
)
async def recompute_cad_walls(
    project_id: uuid.UUID,
    job_id: uuid.UUID,
    page_index: int,
    view: int,
    session: SessionDep,
    context: AuthDep,
    settings: SettingsDep,
    storage: StorageDep,
) -> CadWallsJobRead:
    sheet = await _sheet(session, context, project_id, job_id, page_index, view)
    job = await cad_walls.schedule_recompute(
        session, storage, parent=sheet.parent, page_index=page_index, view=view, settings=settings
    )
    response = CadWallsJobRead(
        job_id=job.id,
        parent_job_id=sheet.parent.id,
        page_index=page_index,
        view=view,
        status=job.status,
        attempt=job.attempt,
        created_at=job.created_at,
    )
    await session.commit()
    return response


@router.post(
    "/walls/rebuild-by-remarks",
    response_model=CadWallsJobRead,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Перестроить конструкции вида по открытым замечаниям: поставить задание cad_walls",
    dependencies=[require(Permission.DOCUMENT_UPLOAD)],
)
async def rebuild_cad_walls_by_remarks(
    project_id: uuid.UUID,
    job_id: uuid.UUID,
    page_index: int,
    view: int,
    session: SessionDep,
    context: AuthDep,
    settings: SettingsDep,
    storage: StorageDep,
) -> CadWallsJobRead:
    sheet = await _sheet(session, context, project_id, job_id, page_index, view)
    walls = await _load_walls(session, storage, sheet)
    job = await cad_walls.schedule_rebuild_by_remarks(
        session, storage, walls_job=walls.job, settings=settings
    )
    response = CadWallsJobRead(
        job_id=job.id,
        parent_job_id=sheet.parent.id,
        page_index=page_index,
        view=view,
        status=job.status,
        attempt=job.attempt,
        created_at=job.created_at,
    )
    await session.commit()
    return response


# Отдельная группа под общим требованием опознания; флаг пространства - на самом `router`.
qa_router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_authenticated)])
qa_router.include_router(router)
