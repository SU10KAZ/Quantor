"""Ведомость отделки помещений листа CAD (ADR-0042): количества по слоям шаблонов.

Количества считаются при чтении и нигде не хранятся: площади зон приходят от `cad_zones`
(геометрия страницы и калибровка листа), высота стен - из шаблона либо из уровней листа
(`cad_constructions.effective_levels`). Модель нигде не участвует. Ведомость - рабочая таблица
пилота, не ВОР Quantor и не смета; стоимости нет. Неопределённое - `None`, а не 0.

Шаг 2 ADR-0042 (п. 6): рёбра зоны привязываются к конструкциям листа (`cad_finish_edges`) -
стены считаются по основаниям (монолит, кладка, ГКЛ), двери вычитаются, считаются откосы. Нет
результата конструкций, кадра листа или контур зоны непригоден - поведение шага 1 (периметр x
высота) и предупреждение `edges_unlinked`. Окон в результате конструкций нет: при привязке
ведомость всегда несёт `windows_not_detected`.
"""

from __future__ import annotations

import math
import uuid
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final, Literal

from pydantic import ValidationError
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_constructions import CadConstructionProps, WallsDocument
from app.contracts.cad_finishes import (
    CadFinishAreaByBaseRead,
    CadFinishLayer,
    CadFinishLayerRead,
    CadFinishRoomTypeRead,
    CadFinishSheetRead,
    CadFinishTemplateRead,
    CadFinishTotalRead,
    CadFinishWallsBreakdownRead,
    CadFinishWarningRead,
    CadFinishZoneRead,
    FinishSurface,
    FinishTemplateSource,
    FinishWallHeightSource,
    FinishWarningCode,
)
from app.contracts.cad_floor3d import WallsFloorExtras
from app.contracts.cad_room_types import ROOM_TYPE_VALUES, CadRoomType
from app.contracts.cad_zones import CadZoneRead
from app.domain import JobStatus, JobType
from app.models import Job
from app.services import cad as cad_service
from app.services import (
    cad_construction_store,
    cad_constructions,
    cad_floor3d,
    cad_lift_openings,
    cad_partitions,
    cad_views,
    cad_walls,
    cad_zones,
)
from app.services.cad_constructions import (
    APARTMENT_ROOM_KIND,
    effective_levels,
    effective_material,
)
from app.services.cad_finish_edges import (
    BASES,
    Base,
    EdgeConstruction,
    EdgeIndex,
    EdgeOpening,
    Point,
    ZoneEdges,
    construction_base,
)
from app.services.cad_walls_version import walls_outdated
from app.services.cad_zones import ROOM_KINDS
from app.storage.base import ObjectNotFoundError, ObjectStorage, StorageUnavailableError

MM_PER_M: Final = 1000.0
SURFACES: Final[tuple[FinishSurface, ...]] = ("floor", "walls", "ceiling")


# --------------------------------------------------------------------------- уровни листа


def _sole_view(parent: Job, page_index: int) -> int | None:
    """Зоны относятся к странице. Считаем все записи до отбора по DXF и готовности стен."""
    params = parent.payload.get("params")
    requested = params.get("pages") if isinstance(params, dict) else None
    if not isinstance(requested, list) or requested.count(page_index) != 1:
        return None
    pages = cad_service.current_result(parent).get("pages")
    if not isinstance(pages, list) or any(
        not isinstance(page, dict) or type(page.get("index")) is not int for page in pages
    ):
        return None
    matches = [page for page in pages if page["index"] == page_index]
    if len(matches) != 1:
        return None
    views = matches[0].get("views")
    if not isinstance(views, list) or len(views) != 1 or not isinstance(views[0], dict):
        return None
    view = views[0].get("view")
    if type(view) is not int or not views[0].get("dxf"):
        return None
    return view


@dataclass(frozen=True, slots=True)
class _SheetWalls:
    document: WallsDocument
    # `None` - дополнение 3D-вида не читается по контракту: привязки рёбер нет.
    extras: WallsFloorExtras | None


async def _read_walls(
    storage: ObjectStorage, job: Job, revision_id: uuid.UUID, page_index: int, view: int
) -> _SheetWalls | None:
    """walls.json успешного задания вида; не читается или вне контракта - `None`."""
    attempt = cad_service.current_result(job).get("attempt")
    name = f"{cad_service.view_folder(page_index, view)}/{cad_walls.WALLS_JSON}"
    artifact = cad_service.find_artifact(job, name)
    if type(attempt) is not int or artifact is None:
        return None
    key = cad_service.artifact_storage_key(revision_id, job.id, attempt, name)
    if artifact.get("key") != key:
        return None
    try:
        raw = await cad_views.read_json(storage, key)
        document = WallsDocument.model_validate(raw)
    except (
        ObjectNotFoundError,
        StorageUnavailableError,
        cad_views.ArtifactTooLargeError,
        ValidationError,
        ValueError,
    ):
        return None
    try:
        extras: WallsFloorExtras | None = WallsFloorExtras.model_validate(raw)
    except ValidationError:
        extras = None
    return _SheetWalls(document, extras)


async def _artifact_json(
    storage: ObjectStorage, parent: Job, revision_id: uuid.UUID, attempt: int, name: str
) -> Any:
    """JSON-артефакт попытки родителя; нет или не читается - `None`."""
    artifact = cad_service.find_artifact(parent, name, attempt)
    if artifact is None:
        return None
    key = cad_service.artifact_storage_key(revision_id, parent.id, attempt, name)
    if artifact.get("key") != key:
        return None
    try:
        return await cad_views.read_json(storage, key)
    except (
        ObjectNotFoundError,
        StorageUnavailableError,
        cad_views.ArtifactTooLargeError,
        ValueError,
    ):
        return None


@dataclass(frozen=True, slots=True)
class FinishFrame:
    """Кадр листа: перевод нормализованных точек зоны в мм DXF (как в 3D-виде этажа)."""

    page_width_pt: float
    page_height_pt: float
    origin_pt: Point
    mm_per_pdf_point: float


@dataclass(frozen=True, slots=True)
class FinishWallsInput:
    """Результат конструкций листа для привязки рёбер зон."""

    constructions: Sequence[EdgeConstruction]
    openings: Sequence[EdgeOpening]
    frame: FinishFrame
    # Действующая высота двери листа (уровни); `None` - не определена.
    door_height_mm: int | None


@dataclass(frozen=True, slots=True)
class FinishSheetContext:
    """Что нужно ведомости от листа: высота стен из уровней и привязка рёбер (если возможна)."""

    wall_height_mm: int | None
    walls: FinishWallsInput | None
    finishing: cad_constructions.ApartmentFinishing | None


async def _sheet_frame(
    session: AsyncSession,
    storage: ObjectStorage,
    *,
    parent: Job,
    revision_id: uuid.UUID,
    page_index: int,
    view: int,
) -> FinishFrame | None:
    """Кадр вида; не подтверждён или нет геометрии страницы - `None`."""
    attempt = cad_service.current_result(parent).get("attempt")
    if type(attempt) is not int:
        return None
    folder = cad_service.view_folder(page_index, view)
    scale = cad_views.scale_from(
        await _artifact_json(storage, parent, revision_id, attempt, f"{folder}/scale.json")
    )
    checks = await _artifact_json(
        storage, parent, revision_id, attempt, f"{folder}/cad_checks.json"
    )
    frame = cad_views.frame_from(scale, checks)
    page = (
        await cad_zones.page_scales(session, revision_id=revision_id, page_indexes={page_index})
    ).get(page_index)
    geometry = None if page is None else page.geometry
    if (
        not frame.confirmed
        or geometry is None
        or frame.origin_pt is None
        or frame.mm_per_pdf_point is None
    ):
        return None
    return FinishFrame(
        float(geometry.display_width_pt),
        float(geometry.display_height_pt),
        frame.origin_pt,
        frame.mm_per_pdf_point,
    )


def _points(ring: Sequence[Sequence[float]]) -> list[Point]:
    return [(float(point[0]), float(point[1])) for point in ring]


def _edge_input(
    sheet: _SheetWalls,
    props: Mapping[str, tuple[CadConstructionProps, bool]],
    current_generator: str | None,
    *,
    review: cad_constructions.OpeningReview | None = None,
) -> tuple[list[EdgeConstruction], list[EdgeOpening]] | None:
    """Стены с основаниями и проёмы с перемычками; `None` - файл устарел (нет плиты и перемычек
    либо построен генератором старше закреплённого)."""
    extras = sheet.extras
    if extras is None or walls_outdated(
        sheet.document.generator, extras.has_slab_key, current_generator
    ):
        return None
    constructions: list[EdgeConstruction] = []
    base_by_id: dict[str, Base] = {}
    for item in [*sheet.document.constructions, *sheet.document.frame_partitions]:
        material = effective_material(item, props.get(item.id, (CadConstructionProps(), False))[0])
        base = construction_base(item.kind, material.value)
        if base is None:
            continue
        base_by_id[item.id] = base
        constructions.append(
            EdgeConstruction(
                item.id,
                base,
                [_points(item.polygon.shell), *(_points(hole) for hole in item.polygon.holes)],
            )
        )
    openings: list[EdgeOpening] = []
    ids = Counter(o.id for o in sheet.document.openings)
    for opening in sheet.document.openings:
        # ID может повторяться: геометрия принадлежит записи, не последнему ID в extras.
        lintel = opening.lintel
        if lintel is None or len(lintel) < 3:
            continue
        # У двери/окна без разрыва стена сплошная даже при старом контуре перемычки.
        # У gap статус no_data не отменяет самого разрыва.
        if opening.kind in ("door", "window") and opening.status == "no_data":
            continue
        # До объединения с 05e защищаем только перенос решения по ключу:
        # принадлежность маячному ряду не доказывается для двух записей одним ID.
        marker_id = review is not None and opening.id in review.marker_gaps
        pending = review is not None and opening.id in review.pending
        uncertain_marker = marker_id and ids[opening.id] != 1
        marker = marker_id and not pending and not uncertain_marker
        edge_kind: Literal["door", "gap"] = (
            "door" if opening.kind == "door" and not marker else "gap"
        )
        host = base_by_id.get(opening.host_id) if opening.host_id is not None else None
        openings.append(
            EdgeOpening(
                opening.id,
                edge_kind,
                _points(lintel),
                opening.width_mm,
                opening.thickness_mm,
                host,
                pending=pending or uncertain_marker,
                mixed_kind=uncertain_marker and edge_kind == "door",
                ambiguous_bases=frozenset({host}) if uncertain_marker else frozenset(),
                gap_height_known=cad_constructions.has_opening_height(opening),
                gap_source="marker" if marker else "window" if opening.kind == "window" else "gap",
                host_id=opening.host_id,
                adjacent_ids=frozenset(opening.adjacent_ids),
                opening_height_mm=opening.opening_height_mm,
            )
        )
    return constructions, openings


def _reviewed_edges(
    sheet: _SheetWalls,
    props: Mapping[str, tuple[CadConstructionProps, bool]],
    current_generator: str | None,
    levels: cad_constructions.EffectiveLevels,
    partition: cad_constructions.PartitionContext,
) -> tuple[list[EdgeConstruction], list[EdgeOpening]] | None:
    """Те же ответы и проверка обоих откосов, что у конструкций и 3D этажа."""
    if sheet.extras is None:
        return None
    lift = cad_lift_openings.apply_lift_door_heights(sheet.document, sheet.extras, partition)
    classes = cad_constructions.classify_partitions(
        lift.document.constructions, props, partition.zones
    )
    heights = cad_constructions.partition_heights_by_id(classes, partition)
    review = cad_constructions.review_openings(lift.document, heights, props, levels)
    return _edge_input(
        _SheetWalls(lift.document, sheet.extras), props, current_generator, review=review
    )


async def _page_walls(
    session: AsyncSession,
    storage: ObjectStorage,
    *,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    revision_id: uuid.UUID,
    page_index: int,
) -> tuple[Job, int, _SheetWalls] | None:
    """Последнее успешное преобразование страницы, без отката к прежнему составу видов."""
    parents = await session.scalars(
        select(Job)
        .where(
            Job.workspace_id == workspace_id,
            Job.project_id == project_id,
            Job.job_type == JobType.CAD_PDF_CONVERT,
            Job.status == JobStatus.SUCCEEDED,
            Job.payload["revision_id"].astext == str(revision_id),
            or_(
                Job.payload["params"]["pages"].contains([page_index]),
                Job.payload["cad_result"]["pages"].contains([{"index": page_index}]),
            ),
        )
        .order_by(Job.created_at.desc())
        .limit(2)
    )
    latest = parents.all()
    if not latest or (len(latest) > 1 and latest[0].created_at == latest[1].created_at):
        return None
    parent = latest[0]
    view = _sole_view(parent, page_index)
    if view is None:
        return None
    dxf = cad_walls.view_has_dxf(parent, page_index, view)
    if not dxf or not dxf.get("sha256"):
        return None
    jobs = await cad_walls.walls_jobs_of_view(
        session, parent=parent, page_index=page_index, view=view
    )
    ready = next(
        (
            job
            for job in jobs
            if job.status is JobStatus.SUCCEEDED
            and job.project_id == project_id
            and job.payload.get("revision_id") == str(revision_id)
            and job.payload.get("parent_attempt") == parent.attempt
            and job.payload.get("view_dxf_sha256") == dxf["sha256"]
        ),
        None,
    )
    if ready is None:
        return None
    sheet = await _read_walls(storage, ready, revision_id, page_index, view)
    if sheet is None or sheet.document.dxf_sha256 != dxf["sha256"]:
        return None
    return parent, view, sheet


async def load_finish_context(
    session: AsyncSession,
    storage: ObjectStorage,
    *,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    revision_id: uuid.UUID,
    page_index: int,
    current_generator: str | None = None,
) -> FinishSheetContext:
    """Без доказанного единственного вида нет ни его высот, ни геометрии, ни области."""
    selected = await _page_walls(
        session,
        storage,
        workspace_id=workspace_id,
        project_id=project_id,
        revision_id=revision_id,
        page_index=page_index,
    )
    if selected is None:
        finishing = await cad_partitions.apartment_finishing(session, project_id=project_id)
        return FinishSheetContext(None, None, finishing)
    parent, view, sheet = selected
    overrides = await cad_construction_store.load_levels(
        session, revision_id=revision_id, page_index=page_index, view=view
    )
    project_slab = await cad_construction_store.load_project_slab(session, project_id=project_id)
    levels = effective_levels(sheet.document.heights, overrides, project_slab)
    frame = await _sheet_frame(
        session, storage, parent=parent, revision_id=revision_id, page_index=page_index, view=view
    )
    title = sheet.document.heights.title
    if frame is None:
        finishing = await cad_partitions.apartment_finishing(
            session, project_id=project_id, title=title
        )
        return FinishSheetContext(levels.wall_height_mm, None, finishing)
    props = await cad_construction_store.load_props(
        session, revision_id=revision_id, page_index=page_index, view=view
    )
    partition = await cad_partitions.load_partition_context(
        session,
        storage,
        project_id=project_id,
        parent=parent,
        revision_id=revision_id,
        page_index=page_index,
        view=view,
        title=title,
    )
    linked = _reviewed_edges(sheet, props, current_generator, levels, partition)
    walls = None
    if linked is not None:
        walls = FinishWallsInput(linked[0], linked[1], frame, levels.door_height.value_mm)
    return FinishSheetContext(levels.wall_height_mm, walls, partition.finishing)


# --------------------------------------------------------------------------- расчёт


def _wall_height(
    template: CadFinishTemplateRead | None, levels_height_mm: int | None
) -> tuple[float | None, FinishWallHeightSource | None]:
    """Высота стен под отделку: из шаблона, иначе уровни минус толщина слоёв пола шаблона."""
    if template is not None and template.wall_height_mm is not None:
        return float(template.wall_height_mm), "template"
    if levels_height_mm is None:
        return None, None
    floor_mm = (
        sum(layer.thickness_mm or 0.0 for layer in template.floor_layers)
        if template is not None
        else 0.0
    )
    height = levels_height_mm - floor_mm
    if height <= 0:
        return None, None
    return height, "levels"


def _material_qty(area_m2: float | None, layer: CadFinishLayer) -> float | None:
    """Площадь x расход (x толщина, если расход на мм) x число слоёв; без расхода - `None`."""
    if area_m2 is None or layer.consumption is None:
        return None
    quantity = area_m2 * layer.consumption
    if layer.consumption_per_mm and layer.thickness_mm is not None:
        quantity *= layer.thickness_mm
    return quantity * layer.coats


def _sum_known(values: Sequence[float | None]) -> float | None:
    known = [value for value in values if value is not None]
    return sum(known) if known else None


def _room_type_row(code: CadRoomType, group: Sequence[CadFinishZoneRead]) -> CadFinishRoomTypeRead:
    """Итог по типу помещения; зона с любой неопределённой площадью в сумму не вошла."""
    unknown = sum(
        1
        for row in group
        if row.floor_area_m2 is None or row.wall_area_m2 is None or row.ceiling_area_m2 is None
    )
    return CadFinishRoomTypeRead(
        room_type=code,
        zone_count=len(group),
        floor_area_m2=_sum_known([row.floor_area_m2 for row in group]),
        wall_area_m2=_sum_known([row.wall_area_m2 for row in group]),
        ceiling_area_m2=_sum_known([row.ceiling_area_m2 for row in group]),
        unknown_zone_count=unknown,
        incomplete=unknown > 0,
    )


@dataclass(slots=True)
class _Total:
    areas: list[float | None] = field(default_factory=list)
    quantities: list[float | None] = field(default_factory=list)
    zone_ids: set[uuid.UUID] = field(default_factory=set)
    # Зоны, у которых площадь или количество не определены: в сумму они не вошли.
    unknown_zone_ids: set[uuid.UUID] = field(default_factory=set)


def _template_for(
    zone: CadZoneRead,
    by_id: dict[uuid.UUID, CadFinishTemplateRead],
    by_type: dict[str, CadFinishTemplateRead],
) -> tuple[CadFinishTemplateRead | None, FinishTemplateSource | None]:
    if zone.finish_template_id is not None and zone.finish_template_id in by_id:
        return by_id[zone.finish_template_id], "explicit"
    if zone.room_type is not None and zone.room_type in by_type:
        return by_type[zone.room_type], "by_type"
    return None, None


@dataclass(slots=True)
class _WallsCalc:
    """Стены зоны по привязке рёбер: длины (м) и площади (м2), раздельно по основаниям."""

    base_m: dict[Base, float]
    door_m: float | None
    gap_m: float | None
    open_m: float
    has_gap: bool
    gap_unknown_height: bool
    door_height_missing: bool
    # Площади известны только при известной высоте стен.
    base_area: dict[Base, float] | None
    # Надпроёмные части и откосы - по основанию стены-хозяина проёма (`None` - хозяин не найден).
    over_by_host: dict[Base | None, float] | None
    unknown_over_hosts: set[Base | None]
    reveal_m: float | None
    reveal_by_host: dict[Base | None, float]
    # Неопределённость откосов одной стены не должна терять слои по другим основаниям.
    unknown_reveal_hosts: set[Base | None]

    @property
    def wall_area(self) -> float | None:
        if self.base_area is None or self.over_by_host is None or self.unknown_over_hosts:
            return None
        return sum(self.base_area.values()) + sum(self.over_by_host.values())


def _door_height(
    opening: EdgeOpening,
    door_zones: Sequence[cad_floor3d.DoorZoneMm],
    default_mm: int | None,
) -> int | None:
    """Высота из зоны человека; запасная высота листа допустима только для двери."""
    # Допуск и выбор ближайшей зоны - те же, что у перемычек в 3D-виде этажа.
    zone_height = cad_floor3d._zone_height_at(cad_floor3d.ring_centroid(opening.lintel), door_zones)
    return zone_height if zone_height is not None else default_mm


def _calc_walls(
    edges: ZoneEdges,
    height_mm: float | None,
    openings: Mapping[str, EdgeOpening],
    door_heights: Mapping[str, int | None],
) -> _WallsCalc:
    def contact(key: str) -> EdgeOpening:
        return edges.duplicates.get(key) or openings[key]

    mixed_span = any(contact(key).mixed_kind for key in edges.door_mm)
    base_m = {base: edges.base_mm[base] / MM_PER_M for base in BASES}
    gap_mm = sum(edges.gap_mm.values())
    has_gap = gap_mm > 0
    gap_unknown_height = any(
        contact(key).gap_source != "marker"
        and not contact(key).gap_height_known
        and door_heights.get(key) is None
        for key in edges.gap_mm
    )
    door_m = 0.0
    door_height_missing = False
    over: dict[Base | None, float] = {}
    unknown_over_hosts: set[Base | None] = set()
    reveal_m = 0.0
    reveal_area: dict[Base | None, float] = {}
    unknown_reveal_hosts: set[Base | None] = set()
    reveal_length_known = True
    for opening_id, span_mm in edges.door_mm.items():
        opening = contact(opening_id)
        door_height = door_heights.get(opening_id)
        if opening.mixed_kind:
            continue
        if door_height is None or door_height <= 0:
            # В разбивке длина остаётся в gap, но площадь над дверью не равна нулю.
            gap_mm += span_mm
            continue
        door_m += span_mm / MM_PER_M
        if height_mm is not None and not opening.pending and not opening.ambiguous_bases:
            over[opening.host_base] = over.get(opening.host_base, 0.0) + (
                span_mm / MM_PER_M * max(height_mm - door_height, 0.0) / MM_PER_M
            )
    # Короткий контакт у косяка может не содержать ни одной пробы. Для откосов
    # используем непрерывные контакты, не добавляя фиктивную длину к надпроёмной части.
    for opening_id in sorted(edges.reveal_contacts):
        opening = contact(opening_id)
        door_height = door_heights.get(opening_id)
        ambiguous = opening.ambiguous_bases
        if (
            not ambiguous
            and len({door_heights[key] for key in opening.aliases if key in door_heights}) > 1
        ):
            ambiguous = frozenset({opening.host_base})
        if ambiguous or opening.pending or door_height is None or door_height <= 0:
            # Участок двери или подтверждённая сторона влияют и на слой без откосов.
            # Одиночное касание угла без участка и без владения стороной — только на откосы.
            affected = ambiguous or frozenset({opening.host_base})
            if opening_id in edges.door_mm or opening_id in edges.full_doors:
                unknown_over_hosts.update(affected)
            unknown_reveal_hosts.update(affected)
        if ambiguous:
            reveal_length_known = False
            continue
        if door_height is None or door_height <= 0:
            door_height_missing = True
            reveal_length_known = False
            continue
        # Зона может огибать дугу открывания. Сумма контактов у косяков не равна ширине
        # верхнего откоса. Нужны оба торца и однозначный владелец стороны проёма.
        if opening_id not in edges.full_doors:
            reveal_length_known = False
            unknown_reveal_hosts.add(opening.host_base)
            continue
        length_m = (2.0 * door_height + opening.width_mm) / MM_PER_M
        reveal_m += length_m
        thickness = opening.thickness_mm
        if opening.pending or thickness is None or not math.isfinite(thickness) or thickness <= 0:
            unknown_reveal_hosts.add(opening.host_base)
        else:
            reveal_area[opening.host_base] = reveal_area.get(opening.host_base, 0.0) + (
                length_m * (thickness / 2.0) / MM_PER_M
            )
    return _WallsCalc(
        base_m=base_m,
        door_m=None if mixed_span else door_m,
        gap_m=None if mixed_span else gap_mm / MM_PER_M,
        open_m=edges.open_mm / MM_PER_M,
        has_gap=has_gap,
        gap_unknown_height=gap_unknown_height,
        door_height_missing=door_height_missing,
        base_area=(
            None
            if height_mm is None
            else {base: base_m[base] * height_mm / MM_PER_M for base in BASES}
        ),
        over_by_host=None if height_mm is None else over,
        unknown_over_hosts=unknown_over_hosts,
        reveal_m=reveal_m if reveal_length_known else None,
        reveal_by_host=reveal_area,
        unknown_reveal_hosts=unknown_reveal_hosts,
    )


def _breakdown(calc: _WallsCalc | None) -> CadFinishWallsBreakdownRead:
    if calc is None:
        return CadFinishWallsBreakdownRead(
            linked=False,
            monolith_m=None,
            masonry_m=None,
            gkl_m=None,
            door_m=None,
            gap_m=None,
            open_m=None,
            area_by_base=CadFinishAreaByBaseRead(monolith=None, masonry=None, gkl=None),
            door_over_area_m2=None,
            reveal_m=None,
            reveal_area_m2=None,
        )
    areas = calc.base_area
    return CadFinishWallsBreakdownRead(
        linked=True,
        monolith_m=calc.base_m["monolith"],
        masonry_m=calc.base_m["masonry"],
        gkl_m=calc.base_m["gkl"],
        door_m=calc.door_m,
        gap_m=calc.gap_m,
        open_m=calc.open_m,
        area_by_base=CadFinishAreaByBaseRead(
            monolith=None if areas is None else areas["monolith"],
            masonry=None if areas is None else areas["masonry"],
            gkl=None if areas is None else areas["gkl"],
        ),
        door_over_area_m2=(
            None
            if calc.over_by_host is None or calc.unknown_over_hosts
            else sum(calc.over_by_host.values())
        ),
        reveal_m=calc.reveal_m,
        reveal_area_m2=None if calc.unknown_reveal_hosts else sum(calc.reveal_by_host.values()),
    )


def _wall_layer_area(
    calc: _WallsCalc | None,
    layer: CadFinishLayer,
    *,
    include_reveals: bool,
    plain_area: float | None,
) -> float | None:
    """Площадь слоя стен: участки его оснований и откосы шаблона; без привязки - периметр x высота.

    Без привязки основание неизвестно: слой, ограниченный основаниями, не определён.
    """
    if calc is None:
        return plain_area if layer.bases is None else None
    if calc.base_area is None or calc.over_by_host is None:
        return None
    allowed = set(BASES) if layer.bases is None else set(layer.bases)
    all_bases = allowed == set(BASES)
    if any(host is None or host in allowed for host in calc.unknown_over_hosts):
        return None
    if not all_bases and calc.over_by_host.get(None):
        return None
    area = sum(calc.base_area[base] for base in BASES if base in allowed)
    hosts = [host for host in calc.over_by_host if all_bases or host in allowed]
    area += sum(calc.over_by_host[host] for host in hosts)
    if include_reveals:
        if any(host is None or host in allowed for host in calc.unknown_reveal_hosts):
            return None
        if not all_bases and None in calc.reveal_by_host:
            return None
        area += sum(
            value for host, value in calc.reveal_by_host.items() if all_bases or host in allowed
        )
    return area


def _zone_ring_mm(zone: CadZoneRead, frame: FinishFrame) -> list[Point] | None:
    """Контур зоны в мм DXF по кадру листа; непригодный контур - `None`."""
    if zone.calibration_missing or zone.geometry_issue is not None:
        return None
    mapped = cad_floor3d.room_zones_to_mm(
        [cad_floor3d.RoomZoneNormalized(zone.kind, [list(point) for point in zone.points])],
        page_width_pt=frame.page_width_pt,
        page_height_pt=frame.page_height_pt,
        origin_pt=frame.origin_pt,
        mm_per_pdf_point=frame.mm_per_pdf_point,
    )
    return mapped[0].shell if mapped else None


def build_finish_sheet(
    *,
    revision_id: uuid.UUID,
    page_index: int,
    zones: Sequence[CadZoneRead],
    templates: Sequence[CadFinishTemplateRead],
    levels_wall_height_mm: int | None,
    walls: FinishWallsInput | None = None,
    apartment_without_finish: bool = False,
) -> CadFinishSheetRead:
    """Ведомость по зонам листа; двери и машино-места не выводятся.

    `walls` - результат конструкций с кадром листа: стены считаются по рёбрам зон. Без него -
    периметр x высота и предупреждение `edges_unlinked`. `apartment_without_finish` - принят ответ
    «Отделка квартир: без отделки»: зоны квартир не получают шаблон (ни явный, ни по типу), слоёв
    и количеств у них нет, они идут в предупреждение `apartment_without_finish`; МОП - как прежде.
    """
    by_id = {template.id: template for template in templates}
    by_type: dict[str, CadFinishTemplateRead] = {}
    for item in templates:
        for code in item.room_types:
            by_type.setdefault(code, item)

    rooms = [zone for zone in zones if zone.kind in ROOM_KINDS]
    rows: list[CadFinishZoneRead] = []
    totals: dict[tuple[FinishSurface, str, str | None, str | None], _Total] = {}
    kinds: dict[CadRoomType, list[CadFinishZoneRead]] = {}
    no_calibration: list[uuid.UUID] = []
    geometry_issue: list[uuid.UUID] = []
    no_height: list[uuid.UUID] = []
    no_template: list[uuid.UUID] = []
    without_finish: list[uuid.UUID] = []
    gap_unknown: list[uuid.UUID] = []
    no_door_height: list[uuid.UUID] = []
    linked_ids: list[uuid.UUID] = []
    unlinked_ids: list[uuid.UUID] = []

    linked_rooms: list[ZoneEdges | None] = [None] * len(rooms)
    openings: dict[str, EdgeOpening] = {}
    door_zones: list[cad_floor3d.DoorZoneMm] = []
    door_heights: dict[str, int | None] = {}
    if walls is not None and rooms:
        index = EdgeIndex(walls.constructions, walls.openings)
        linked_rooms = index.link_rooms([_zone_ring_mm(zone, walls.frame) for zone in rooms])
        openings = index.openings
        door_zones = cad_floor3d.door_zones_to_mm(
            [
                cad_floor3d.DoorZoneNormalized(
                    [list(point) for point in zone.points], zone.door_height_mm
                )
                for zone in zones
                if zone.kind == "door"
                and zone.door_height_mm is not None
                and zone.quality_status != "failed"
            ],
            page_width_pt=walls.frame.page_width_pt,
            page_height_pt=walls.frame.page_height_pt,
            origin_pt=walls.frame.origin_pt,
            mm_per_pdf_point=walls.frame.mm_per_pdf_point,
        )

    for zone, edges in zip(rooms, linked_rooms, strict=True):
        skipped = apartment_without_finish and zone.kind == APARTMENT_ROOM_KIND
        template, source = (None, None) if skipped else _template_for(zone, by_id, by_type)
        height, height_source = _wall_height(template, levels_wall_height_mm)
        area = zone.area_m2
        calc: _WallsCalc | None = None
        if walls is not None and edges is not None:
            for opening_id in edges.reveal_contacts | edges.gap_mm.keys():
                if opening_id not in door_heights:
                    opening = openings[opening_id]
                    if opening.kind == "door":
                        door_heights[opening_id] = _door_height(
                            opening, door_zones, walls.door_height_mm
                        )
                    elif opening.gap_source == "gap":
                        door_heights[opening_id] = _door_height(opening, door_zones, None)
            calc = _calc_walls(edges, height, openings, door_heights)
        if calc is not None:
            wall_area = calc.wall_area
            linked_ids.append(zone.id)
            if calc.gap_unknown_height and not skipped:
                gap_unknown.append(zone.id)
            if calc.door_height_missing and not skipped:
                no_door_height.append(zone.id)
        else:
            unlinked_ids.append(zone.id)
            wall_area = (
                zone.perimeter_m * height / MM_PER_M
                if zone.perimeter_m is not None and height is not None
                else None
            )
        surface_area: dict[FinishSurface, float | None] = {
            "floor": area,
            "walls": wall_area,
            "ceiling": area,
        }
        layers: list[CadFinishLayerRead] = []
        if template is not None:
            by_surface: dict[FinishSurface, list[CadFinishLayer]] = {
                "floor": template.floor_layers,
                "walls": template.wall_layers,
                "ceiling": template.ceiling_layers,
            }
            for surface in SURFACES:
                for layer in by_surface[surface]:
                    layer_area = (
                        _wall_layer_area(
                            calc,
                            layer,
                            include_reveals=template.walls_include_reveals,
                            plain_area=wall_area,
                        )
                        if surface == "walls"
                        else surface_area[surface]
                    )
                    quantity = _material_qty(layer_area, layer)
                    unit = layer.consumption_unit if layer.consumption is not None else None
                    layers.append(
                        CadFinishLayerRead(
                            surface=surface,
                            work=layer.work,
                            material=layer.material,
                            coats=layer.coats,
                            thickness_mm=layer.thickness_mm,
                            bases=layer.bases,
                            area_m2=layer_area,
                            material_qty=quantity,
                            material_unit=unit,
                        )
                    )
                    total = totals.setdefault((surface, layer.work, layer.material, unit), _Total())
                    total.areas.append(layer_area)
                    total.quantities.append(quantity)
                    total.zone_ids.add(zone.id)
                    if layer_area is None or quantity is None:
                        total.unknown_zone_ids.add(zone.id)
        row = CadFinishZoneRead(
            zone_id=zone.id,
            name=zone.name,
            apartment_no=zone.apartment_no,
            room_mark=zone.room_mark,
            kind=zone.kind,
            room_type=zone.room_type,
            template_id=None if template is None else template.id,
            template_source=source,
            floor_area_m2=area,
            ceiling_area_m2=area,
            perimeter_m=zone.perimeter_m,
            wall_height_mm=height,
            wall_height_source=height_source,
            wall_area_m2=wall_area,
            walls_breakdown=_breakdown(calc),
            layers=layers,
        )
        rows.append(row)
        if zone.room_type is not None and not skipped:
            kinds.setdefault(zone.room_type, []).append(row)
        if zone.calibration_missing:
            no_calibration.append(zone.id)
        elif zone.geometry_issue is not None:
            geometry_issue.append(zone.id)
        if height is None and not skipped:
            no_height.append(zone.id)
        if skipped:
            without_finish.append(zone.id)
        elif template is None:
            no_template.append(zone.id)

    surface_order = {surface: index for index, surface in enumerate(SURFACES)}
    total_rows = [
        CadFinishTotalRead(
            surface=surface,
            work=work,
            material=material,
            material_unit=unit,
            area_m2=_sum_known(total.areas),
            material_qty=_sum_known(total.quantities),
            zone_count=len(total.zone_ids),
            unknown_zone_count=len(total.unknown_zone_ids),
            incomplete=bool(total.unknown_zone_ids),
        )
        for (surface, work, material, unit), total in sorted(
            totals.items(),
            key=lambda item: (
                surface_order[item[0][0]],
                item[0][1],
                item[0][2] or "",
                item[0][3] or "",
            ),
        )
    ]
    type_order = {code: position for position, code in enumerate(ROOM_TYPE_VALUES)}
    by_room_type = [
        _room_type_row(code, group)
        for code, group in sorted(kinds.items(), key=lambda item: type_order[item[0]])
    ]

    candidates: list[tuple[FinishWarningCode, list[uuid.UUID]]] = [
        ("calibration_missing", no_calibration),
        ("geometry_issue", geometry_issue),
        ("wall_height_missing", no_height),
        ("no_template", no_template),
        ("apartment_without_finish", without_finish),
        ("gap_unknown_height", gap_unknown),
        ("door_height_missing", no_door_height),
        # В результате конструкций окон нет: наружные стены считаются без вычета окон.
        ("windows_not_detected", linked_ids),
    ]
    warnings = [CadFinishWarningRead(code=code, zone_ids=ids) for code, ids in candidates if ids]
    # Без привязки рёбер (нет конструкций или кадра листа) предупреждение идёт всегда, в том числе
    # без зон; при привязке - только по зонам, чей контур привязать не удалось.
    if walls is None or unlinked_ids:
        warnings.append(CadFinishWarningRead(code="edges_unlinked", zone_ids=unlinked_ids))
    return CadFinishSheetRead(
        revision_id=revision_id,
        page_index=page_index,
        zones=rows,
        totals=total_rows,
        by_room_type=by_room_type,
        warnings=warnings,
    )
