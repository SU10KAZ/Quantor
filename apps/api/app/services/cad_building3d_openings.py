"""Двери и перемычки АР в общем виде здания. Все координаты и отметки в мм.

До совмещения берём проём из walls.json, высоту от чистого пола и решения по откосам.
После расстановки типовых этажей ограничиваем проём верхом его стены. Исключённые
двери остаются в модели для отчёта IFC, без тела и без перемычки.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Sequence

from app.contracts.cad_building3d import (
    CadBuilding3dDoorExclusion,
    CadBuilding3dDoorRead,
    CadBuilding3dFloorRead,
    CadBuilding3dLintelRead,
    CadBuilding3dWallRead,
    CadBuilding3dWarningRead,
)
from app.contracts.cad_constructions import WallsOpening
from app.contracts.cad_floor3d import WallsFloorExtras
from app.services import cad_building3d as b3d
from app.services import (
    cad_building3d_windows,
    cad_constructions,
    cad_lift_openings,
    cad_partitions,
    cad_site_cores,
)

CODE_ABOVE_WALL = "building_doors_above_wall"
CODE_HEIGHT_MISSING = "building_doors_height_missing"
_ASSUMED_STATUSES = ("default", "inferred", "norm_assumption")


def _height(
    opening: WallsOpening, levels: cad_constructions.EffectiveLevels, sheet_status: str
) -> tuple[int, str]:
    if opening.kind == "gap":
        height = (
            opening.opening_height_mm if cad_constructions.has_opening_height(opening) else None
        )
        # Ответ подтверждает число, но тип двери определён по соседству с холлом.
        status = opening.opening_height_status or ""
        assumed = status in _ASSUMED_STATUSES or cad_constructions.source_of(status) == "assumption"
        return height or 0, "skill_assumption" if assumed else "rule_derived"

    height = cad_constructions.door_height_mm(opening, levels)
    source = levels.door_height.source
    if opening.opening_height_status == "manual" and opening.opening_height_mm:
        source = "manual"
    elif source != "manual" and sheet_status in _ASSUMED_STATUSES:
        # В общих уровнях эти статусы уже сведены к derived. Ручная высота сильнее.
        source = "assumption"
    return height or 0, cad_partitions.resolution_source(source) or "rule_derived"


def _ring(points: list[list[float]] | None) -> list[list[int]] | None:
    if not points or any(len(p) != 2 or not all(map(math.isfinite, p)) for p in points):
        return None
    return b3d.wall_ring(points)


def floor_openings(
    floor: CadBuilding3dFloorRead,
    lifted: cad_lift_openings.LiftOpenings,
    extras: WallsFloorExtras,
    levels: cad_constructions.EffectiveLevels,
    *,
    marker_gaps: frozenset[str] = frozenset(),
    without_finish: frozenset[str] = frozenset(),
    pending: frozenset[str] = frozenset(),
    defer_to_stack: bool = False,
) -> CadBuilding3dFloorRead:
    """Двери и перемычки листа. В сборке привязку к отметкам завершает стопка.

    До чтения паспорта чистый пол может быть неизвестен. У такой двери пока нет
    высоты тела. Обычный разрыв без дверного блока дверью не становится.
    """
    bottom = floor.opening_floor_z_mm
    by_id = {extra.id: extra for extra in extras.openings}
    hosts = {wall.id for wall in floor.walls or ()}
    doors: list[CadBuilding3dDoorRead] = []
    for opening in lifted.document.openings:
        lift = opening.id in lifted.lift_gap_ids
        if opening.kind != "door" and not lift:
            continue
        extra = by_id.get(opening.id)
        shell = _ring(opening.lintel if extra is None else extra.lintel or opening.lintel)
        leaf = _ring(extra.leaf) if extra is not None else None
        height, source = _height(opening, levels, lifted.document.heights.door_height_status)
        width = b3d._round_mm(opening.width_mm) if math.isfinite(opening.width_mm) else 0
        reason: CadBuilding3dDoorExclusion | None = None
        if opening.id in marker_gaps:
            reason = "marker_row"
        elif opening.id in without_finish:
            reason = "without_finish"
        elif not lift and opening.status == "no_data":
            reason = "no_gap"
        elif (
            height <= 0
            or (bottom is None and floor.elevation_known)
            or (opening.id in pending and opening.host_id in hosts)
        ):
            reason = "height_missing"
        elif not shell or width <= 0:
            reason = "no_gap"

        # Без отметки оба z нулевые, привязки к плите нет.
        z = bottom if bottom is not None else 0
        doors.append(
            CadBuilding3dDoorRead(
                opening_id=opening.id,
                host_id=opening.host_id,
                kind="lift_door" if lift else "door",
                shell=shell or [],
                leaf_shell=leaf,
                z_bottom_mm=z,
                z_top_mm=z if reason or bottom is None else z + height,
                opening_height_mm=height,
                width_mm=width,
                excluded_reason=reason,
                resolution_source=source,
            )
        )
    result = floor.model_copy(update={"doors": doors, "lintels": []})
    return result if defer_to_stack else finalize_openings(result)


def _wall_top(floor: CadBuilding3dFloorRead, wall: CadBuilding3dWallRead) -> int | None:
    if wall.height_pending or wall.height_basis == "partition_unresolved":
        return None
    if wall.top_mm is not None:
        return wall.top_mm
    if not cad_building3d_windows.wall_height_known(floor):
        return None
    return floor.base_z_mm + floor.floor_height_mm - floor.slab_thickness_mm


def finalize_openings(floor: CadBuilding3dFloorRead) -> CadBuilding3dFloorRead:
    """Верх полотна и надпроёмная часть зависят от конкретного хозяина на этом этаже."""
    if not floor.doors:
        return floor
    walls = {wall.id: wall for wall in floor.walls or ()}
    doors: list[CadBuilding3dDoorRead] = []
    lintels: list[CadBuilding3dLintelRead] = []
    for door in floor.doors:
        wall = walls.get(door.host_id) if door.host_id is not None else None
        if door.excluded_reason:
            doors.append(door)
            continue
        bottom = floor.opening_floor_z_mm
        if bottom is None:
            doors.append(
                door.model_copy(
                    update={"excluded_reason": "height_missing", "z_bottom_mm": 0, "z_top_mm": 0}
                )
            )
            continue
        if wall is None:
            # Отсутствие хозяина отдельно учитывает план IFC (opening_host_split).
            doors.append(door)
            continue
        top = _wall_top(floor, wall)
        if top is None or bottom >= top:
            doors.append(
                door.model_copy(
                    update={
                        "excluded_reason": "height_missing",
                        "z_bottom_mm": bottom,
                        "z_top_mm": bottom,
                    }
                )
            )
            continue
        head = min(bottom + door.opening_height_mm, top)
        doors.append(door.model_copy(update={"z_bottom_mm": bottom, "z_top_mm": head}))
        if head < top:
            lintels.append(
                CadBuilding3dLintelRead(
                    opening_id=door.opening_id,
                    host_id=wall.id,
                    host_is_monolith=wall.kind.startswith("monolith"),
                    shell=door.shell,
                    z_bottom_mm=head,
                    z_top_mm=top,
                    resolution_source=(
                        "skill_assumption"
                        if "skill_assumption" in (wall.resolution_source, door.resolution_source)
                        else "rule_derived"
                    ),
                )
            )
    return floor.model_copy(update={"doors": doors, "lintels": lintels})


def place_openings(
    floor: CadBuilding3dFloorRead, excluded: frozenset[str] = frozenset()
) -> CadBuilding3dFloorRead:
    """Контуры исходного листа проходят итоговое преобразование до построения перемычек."""
    if not floor.doors:
        return floor

    def move(ring: list[list[int]]) -> list[list[int]]:
        result = []
        for x, y in ring:
            px, py = cad_site_cores.transform_point(x, y, floor.rotation_deg, *floor.offset_mm)
            result.append([b3d._round_mm(px), b3d._round_mm(py)])
        return result

    doors = [
        door.model_copy(
            update={
                "shell": move(door.shell),
                "leaf_shell": move(door.leaf_shell) if door.leaf_shell is not None else None,
            }
        )
        for door in floor.doors
        if door.opening_id not in excluded
    ]
    return floor.model_copy(update={"doors": doors, "lintels": []})


def lift_openings(floor: CadBuilding3dFloorRead, dz_mm: int) -> CadBuilding3dFloorRead:
    """Перенос типового этажа сохраняет относительные высоты проёмов."""
    if not floor.doors and not floor.lintels:
        return floor

    def shift[T: (CadBuilding3dDoorRead, CadBuilding3dLintelRead)](item: T) -> T:
        return item.model_copy(
            update={"z_bottom_mm": item.z_bottom_mm + dz_mm, "z_top_mm": item.z_top_mm + dz_mm}
        )

    return floor.model_copy(
        update={
            "doors": [shift(d) for d in floor.doors],
            "lintels": [shift(lintel) for lintel in floor.lintels],
        }
    )


def summarize(floors: Sequence[CadBuilding3dFloorRead]) -> list[CadBuilding3dWarningRead]:
    """Предупреждения только по этажам, оставшимся в стопке."""
    counts: Counter[str] = Counter()
    for floor in floors:
        if not floor.doors:
            continue
        tops = {wall.id: _wall_top(floor, wall) for wall in floor.walls or ()}
        for door in floor.doors:
            if door.excluded_reason != "height_missing":
                continue
            top = tops.get(door.host_id) if door.host_id is not None else None
            if top is not None and floor.opening_floor_z_mm is not None and door.z_bottom_mm >= top:
                counts[CODE_ABOVE_WALL] += 1
            elif door.kind == "lift_door" and door.opening_height_mm <= 0:
                counts[cad_lift_openings.WARNING_LIFT_DOOR_HEIGHT_UNKNOWN] += 1
            else:
                counts[CODE_HEIGHT_MISSING] += 1
    messages = {
        CODE_ABOVE_WALL: "Низ проёма не ниже верха стены, дверь пропущена",
        CODE_HEIGHT_MISSING: "Не определены чистый пол, высота двери или верх стены",
        cad_lift_openings.WARNING_LIFT_DOOR_HEIGHT_UNKNOWN: (
            cad_lift_openings.MESSAGE_LIFT_DOOR_HEIGHT_UNKNOWN
        ),
    }
    return [
        CadBuilding3dWarningRead(code=code, message=f"{messages[code]}. Проёмов: {count}.")
        for code, count in counts.items()
    ]
