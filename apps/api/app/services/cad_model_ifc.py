"""«Здание» Quantor в тела для IFC (ADR-0071): только виды, принятые человеком.

Чистый перевод: модель «Здания» (`CadBuilding3dRead` с конструкциями) и действующие одобрения видов
на входе, здания с этажами и телами и отчёт о пропущенном на выходе. Высоты - как в просмотрщике
«Здания» (`building-viewer-geometry.ts`): плита вниз от отметки этажа, стена вверх до своей отметки
или до низа плиты следующего этажа.

Двери и перемычки доступны в Reference View 1.2 за флагом АР. Связанный вырез допустим
только в теле стены, которая попадёт в файл.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from functools import cache
from typing import Final
from uuid import UUID

from app.contracts.cad_building3d import CadBuilding3dFloorRead, CadBuilding3dRead
from app.contracts.tender_exchange import ObjectBaseCoordinationAxis
from app.services.cad_building3d_assembly import wall_resolution_source
from app.services.cad_constructions import SLAB_ID
from app.services.cad_waterproofing_geometry import overlap_mm2
from app.services.model_ifc import (
    ModelBuilding,
    ModelSolid,
    ModelStorey,
    Point,
    _signed_area,
    prepare_solid,
)

# Вид листа: задание преобразования, страница с нуля, номер вида.
SheetKey = tuple[UUID, int, int]

# Доля контура в теле хозяина. В промежутке между порогами посадка неоднозначна.
MIN_OPENING_HOST_OVERLAP_RATIO: Final = 0.90
MIN_LINTEL_HOST_OVERLAP_RATIO: Final = 0.05

NOTE_SLAB_HOLES: Final = "Отверстия в плитах не вырезаны: в модели «Здания» их нет."
NOTE_OPENINGS: Final = "Окна, двери и перемычки в файл пока не входят."
REASON_NOT_APPROVED: Final = "вид не одобрен"
REASON_REMARKS: Final = "после одобрения вида открыто замечание"
REASON_NO_ELEVATION: Final = "отметка этажа не определена"
REASON_NOT_ALIGNED: Final = "этаж не совмещён со зданием по осям"
REASON_NOT_PLACED: Final = "здание не поставлено на площадку"
REASON_HEIGHT_PENDING: Final = "высота ждёт решения"
REASON_OPENING_HOST_SPLIT: Final = "opening_host_split"
REASON_LINTEL_IN_HOST_BODY: Final = "lintel_in_host_body"
REASON_PARTITION_UNRESOLVED: Final = "назначение и высота перегородки не подтверждены"
REASON_SLAB_SHARED: Final = "плита частично стоит на листах частей этажа, целиком не выгружена"
REASON_SLAB_BBOX: Final = "плита не распознана, есть только габарит по стенам"


@dataclass(frozen=True)
class ViewApproval:
    """Действующее одобрение вида и то, что случилось с листом после него."""

    id: UUID
    # Одобряется план (DXF); конструкции по нему пересчитываются и без нового решения.
    walls_newer: bool = False
    open_remarks: bool = False


@dataclass(frozen=True)
class SkippedItem:
    """Что не выгружено: этаж целиком или часть его конструкций."""

    building: str
    floor: str
    reason: str
    count: int = 1


@dataclass(frozen=True)
class ModelPlan:
    buildings: tuple[ModelBuilding, ...]
    skipped: tuple[SkippedItem, ...]
    notes: tuple[str, ...]
    floors_total: int
    floors_exported: int


def sheet_key(floor: CadBuilding3dFloorRead) -> SheetKey:
    return floor.job_id, floor.page_index, floor.view


def _sheet_slug(floor: CadBuilding3dFloorRead) -> str:
    """Адрес листа для ключа элемента. Документ, а не ревизия: id переживают новую ревизию."""
    source = floor.document_id or floor.revision_id
    return f"{source.hex[:8]}-p{floor.page_index + 1}-v{floor.view}"


def _ring(points: Iterable[Sequence[float]]) -> list[tuple[float, float]]:
    return [(float(p[0]), float(p[1])) for p in points]


def _props(floor: CadBuilding3dFloorRead, approval: ViewApproval) -> dict[str, str | bool]:
    return {
        "Лист": floor.typical_of or floor.label,
        "Страница PDF": str(floor.page_index + 1),
        "Вид": str(floor.view),
        "Ревизия": str(floor.revision_id),
        "Одобрение вида": str(approval.id),
        "Конструкции пересчитаны после одобрения": approval.walls_newer,
        "Копия типового этажа": floor.typical_of is not None,
    }


def _is_slab(key: str) -> bool:
    return key == SLAB_ID or key.startswith(f"{SLAB_ID}-")


def _slabs(floor: CadBuilding3dFloorRead, props: Mapping[str, str | bool]) -> list[ModelSolid]:
    thickness = floor.slab_thickness_mm
    own = {**props, "Толщина плиты принята условно": not floor.slab_thickness_known}
    slug = _sheet_slug(floor)
    if floor.levels:
        return [
            ModelSolid(
                key=f"{slug}-level-{index}",
                kind="floor_slab",
                shell=_ring(zone.shell),
                holes=[_ring(hole) for hole in zone.holes],
                z_bottom=zone.top_mm - thickness,
                z_top=zone.top_mm,
                props={**own, "Отверстия вырезаны": True},
            )
            for index, zone in enumerate(floor.levels, start=1)
        ]
    if floor.outline_source != "slab":
        return []
    parts = [(SLAB_ID, floor.outline)]
    parts += [(f"slab-part-{n}", part) for n, part in enumerate(floor.outline_parts, start=2)]
    return [
        ModelSolid(
            key=f"{slug}-{name}",
            kind="floor_slab",
            shell=_ring(outline),
            z_bottom=floor.base_z_mm - thickness,
            z_top=floor.base_z_mm,
            props={**own, "Отверстия вырезаны": False},
        )
        for name, outline in parts
    ]


def _walls(
    floor: CadBuilding3dFloorRead, props: Mapping[str, str | bool], *, include_ar_elements: bool
) -> tuple[list[ModelSolid], Counter[str]]:
    """Тела конструкций и число пропусков по каждой причине."""
    slug = _sheet_slug(floor)
    # Высота этажа - между верхом плит; стена кончается под плитой следующего этажа.
    default_top = floor.base_z_mm + floor.floor_height_mm - floor.slab_thickness_mm
    solids: list[ModelSolid] = []
    skipped: Counter[str] = Counter()
    for wall in floor.walls or ():
        if include_ar_elements and wall.height_basis == "partition_unresolved":
            skipped[REASON_PARTITION_UNRESOLVED] += 1
            continue
        if wall.height_pending:
            skipped[REASON_HEIGHT_PENDING] += 1
            continue
        by_floor = wall.top_mm is None
        solids.append(
            ModelSolid(
                key=f"{slug}-{wall.id}",
                kind=wall.kind,
                shell=_ring(wall.shell),
                holes=[_ring(hole) for hole in wall.holes],
                z_bottom=floor.base_z_mm,
                z_top=default_top if wall.top_mm is None else wall.top_mm,
                material=wall.material if include_ar_elements else None,
                height_basis=wall.height_basis if include_ar_elements else None,
                thickness_nominal_mm=wall.thickness_nominal_mm if include_ar_elements else None,
                resolution_source=(
                    wall_resolution_source(wall.height_basis, wall.resolution_source)
                    if include_ar_elements
                    else None
                ),
                props={
                    **props,
                    "Верх принят по высоте этажа": by_floor,
                    "Высота этажа принята условно": by_floor and not floor.floor_height_known,
                },
            )
        )
    return solids, skipped


def _valid_body(solid: ModelSolid, elevation: int) -> bool:
    """Та же проверка, что перед записью STEP. Связи с пропущенным телом недопустимы."""
    try:
        prepare_solid(solid, elevation)
    except ValueError:
        return False
    return True


def _openings(
    floor: CadBuilding3dFloorRead,
    props: Mapping[str, str | bool],
    walls: Sequence[ModelSolid],
    skipped: Counter[str],
) -> list[ModelSolid]:
    slug = _sheet_slug(floor)
    host_keys = {f"{slug}-{door.host_id}" for door in floor.doors if door.host_id is not None} | {
        f"{slug}-{lintel.host_id}" for lintel in floor.lintels if lintel.host_id is not None
    }
    hosts = {
        wall.key: wall
        for wall in walls
        if wall.key in host_keys
        and wall.kind in ("masonry", "frame_partition", "monolith_wall")
        and not wall.report_shape_volume
        and wall.resolution_source != "skill_assumption"
        and _valid_body(wall, floor.base_z_mm)
    }

    # Проём и перемычка обычно имеют один контур. Считаем пересечение один раз на этаж.
    @cache
    def host_overlap_ratio(host_key: str, shell: tuple[Point, ...]) -> float:
        """Доля площади самого контура в теле стены за вычетом её отверстий."""
        host = hosts[host_key]
        area = abs(_signed_area(shell))
        return overlap_mm2([host.shell, *host.holes], [shell]) / area if area > 0 else 0.0

    solids: list[ModelSolid] = []
    excluded: set[str] = set()
    for door in floor.doors:
        reason = door.excluded_reason
        if reason is not None or door.resolution_source == "skill_assumption":
            skipped[reason or "skill_assumption"] += 1
            excluded.add(door.opening_id)
            continue
        host = hosts.get(f"{slug}-{door.host_id}") if door.host_id is not None else None
        if host is None or max(host.z_bottom, door.z_bottom_mm) >= min(host.z_top, door.z_top_mm):
            skipped[REASON_OPENING_HOST_SPLIT] += 1
            continue
        opening = ModelSolid(
            key=f"{slug}-opening-{door.opening_id}",
            kind="opening",
            shell=_ring(door.shell),
            z_bottom=door.z_bottom_mm,
            z_top=door.z_top_mm,
            host_key=host.key,
            props=props,
            reference_only=True,
        )
        # Небольшой нахлёст на торец после округления не даёт выреза.
        if (
            not _valid_body(opening, floor.base_z_mm)
            or host_overlap_ratio(host.key, tuple(opening.shell)) < MIN_OPENING_HOST_OVERLAP_RATIO
        ):
            skipped[REASON_OPENING_HOST_SPLIT] += 1
            continue
        source = door.resolution_source
        if door.kind == "lift_door" and source in ("confirmed", "auto_parsed"):
            source = "rule_derived"
        filling = ModelSolid(
            key=f"{slug}-door-{door.opening_id}",
            kind=door.kind,
            # Когда CAD не дал контура полотна, габарит заполнения равен проёму.
            shell=_ring(door.leaf_shell) if door.leaf_shell is not None else opening.shell,
            z_bottom=opening.z_bottom,
            z_top=opening.z_top,
            fills_opening_key=opening.key,
            resolution_source=source,
            props={
                **props,
                "Mark": door.mark or "",
                "WidthMm": door.width_mm,
                "HeightMm": door.z_top_mm - door.z_bottom_mm,
                "DoorCategory": door.kind,
                "SwingDirection": door.swing_direction,
            },
            reference_only=True,
        )
        if not _valid_body(filling, floor.base_z_mm):
            skipped["no_gap"] += 1
            excluded.add(door.opening_id)
            continue
        solids.extend((opening, filling))

    for lintel in floor.lintels:
        host = hosts.get(f"{slug}-{lintel.host_id}") if lintel.host_id is not None else None
        if (
            lintel.opening_id in excluded
            or lintel.host_is_monolith
            or host is None
            or host.kind == "monolith_wall"
            or host.material == "monolith_concrete"
            or lintel.z_top_mm <= lintel.z_bottom_mm
        ):
            continue
        # Над вырезом сплошная стена уже содержит кладку. Отдельное тело нужно в разрыве.
        shell = _ring(lintel.shell)
        if host_overlap_ratio(host.key, tuple(shell)) >= MIN_LINTEL_HOST_OVERLAP_RATIO:
            skipped[REASON_LINTEL_IN_HOST_BODY] += 1
            continue
        solids.append(
            ModelSolid(
                key=f"{slug}-lintel-{lintel.opening_id}",
                kind="lintel",
                shell=shell,
                z_bottom=lintel.z_bottom_mm,
                z_top=lintel.z_top_mm,
                props=props,
                resolution_source=lintel.resolution_source,
                reference_only=True,
            )
        )
    return solids


def plan_model(
    building: CadBuilding3dRead,
    approvals: Mapping[SheetKey, ViewApproval],
    axes: Mapping[str, Sequence[ObjectBaseCoordinationAxis]] | None = None,
    *,
    include_ar_elements: bool = False,
) -> ModelPlan:
    """Здания и этажи для IFC. `approvals` - действующие одобрения видов человеком.

    `axes` - общая сетка по ключу здания, та же, что в координационном файле базы.
    """
    groups = {group.key: group for group in building.groups}
    # Из общего плана «Здание» уже убрало конструкции и целые части плиты, стоящие на листах частей.
    # Часть, стоящая там не целиком (`slab_left`), и участки уровней остаются во весь контур:
    # тела наложились бы на плиты частей. Адресов у контуров нет, поэтому плита листа не пишется.
    shared: set[SheetKey] = set()
    # Плита листа целиком стоит на листах частей: в файле её нет, но и не потеряна.
    moved: set[SheetKey] = set()
    for sheet in building.reduced_sheets:
        key = (sheet.job_id, sheet.page_index, sheet.view)
        if any(left < 1.0 for left in sheet.slab_left.values()):
            shared.add(key)
        if any(_is_slab(item) for item in sheet.excluded_ids):
            moved.add(key)
    skipped: list[SkippedItem] = []
    # Планы частей этажа на одной отметке - один этаж здания.
    storeys: dict[str, dict[int, list[ModelSolid]]] = defaultdict(lambda: defaultdict(list))
    labels: dict[tuple[str, int], str] = {}
    exported = 0
    plain_slab = False
    recalculated = 0
    for floor in building.floors:
        group = groups.get(floor.group_key)
        approval = approvals.get(sheet_key(floor))
        reason: str | None = None
        if approval is None:
            reason = REASON_NOT_APPROVED
        elif approval.open_remarks:
            reason = REASON_REMARKS
        elif not floor.elevation_known:
            reason = REASON_NO_ELEVATION
        elif floor.alignment == "none" and (group is None or group.floor_count > 1):
            reason = REASON_NOT_ALIGNED
        elif len(groups) > 1 and (group is None or group.placement == "none"):
            reason = REASON_NOT_PLACED
        if approval is None or reason is not None:
            skipped.append(SkippedItem(floor.group_label, floor.label, reason or ""))
            continue
        props = _props(floor, approval)
        sheet_id = sheet_key(floor)
        slab_shared = sheet_id in shared or (sheet_id in moved and bool(floor.levels))
        slabs = [] if slab_shared else _slabs(floor, props)
        walls, omissions = _walls(floor, props, include_ar_elements=include_ar_elements)
        if include_ar_elements and (floor.doors or floor.lintels):
            walls.extend(_openings(floor, props, walls, omissions))
        if slab_shared:
            skipped.append(SkippedItem(floor.group_label, floor.label, REASON_SLAB_SHARED))
        elif not slabs and sheet_id not in moved:
            skipped.append(SkippedItem(floor.group_label, floor.label, REASON_SLAB_BBOX))
        skipped.extend(
            SkippedItem(floor.group_label, floor.label, why, count)
            for why, count in omissions.items()
        )
        plain_slab = plain_slab or (bool(slabs) and not floor.levels)
        storeys[floor.group_key][floor.base_z_mm].extend([*slabs, *walls])
        labels.setdefault((floor.group_key, floor.base_z_mm), floor.label)
        exported += 1
        recalculated += approval.walls_newer
    buildings = tuple(
        ModelBuilding(
            key=key,
            label=groups[key].label if key in groups else key,
            axes=tuple((axes or {}).get(key, ())),
            storeys=tuple(
                ModelStorey(
                    key=f"z{elevation}",
                    label=labels[(key, elevation)],
                    elevation_mm=elevation,
                    solids=tuple(solids),
                )
                for elevation, solids in sorted(levels.items())
            ),
        )
        for key, levels in storeys.items()
    )
    notes = ["Окна в файл пока не входят." if include_ar_elements else NOTE_OPENINGS]
    if plain_slab:
        notes.insert(0, NOTE_SLAB_HOLES)
    if recalculated:
        notes.append(
            f"Этажей, где конструкции пересчитаны после одобрения вида: {recalculated}. "
            "Их состав человек отдельно не подтверждал."
        )
    return ModelPlan(
        buildings=buildings,
        skipped=tuple(skipped),
        notes=tuple(notes),
        floors_total=len(building.floors),
        floors_exported=exported,
    )
