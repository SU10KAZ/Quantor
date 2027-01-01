"""Лифтовые шахты по совмещённым этажам. Ограждения остаются стенами исходных этажей."""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from itertools import pairwise
from typing import Final

from app.contracts.cad_building3d import CadBuilding3dFloorRead, CadBuilding3dLiftShaftRead
from app.services.cad_constructions import _segments_distance
from app.services.cad_floor3d import ring_centroid
from app.services.geometry.validity import validate_polygon

Ring = list[list[int]]
Bounds = tuple[int, int, int, int]
ID_GRID_MM: Final = 10


def storey_key(group_key: str, elevation_mm: int) -> str:
    """В общей модели ключ этажа IFC однозначен только вместе с корпусом."""
    return f"{group_key}:z{elevation_mm}"


def _grid(center: tuple[float, float]) -> tuple[int, int]:
    return round(center[0] / ID_GRID_MM), round(center[1] / ID_GRID_MM)


def _bounds(ring: Ring) -> Bounds:
    xs, ys = zip(*ring, strict=True)
    return min(xs), min(ys), max(xs), max(ys)


def _near(shell: Ring, box: Bounds, other: Ring, tolerance: int) -> bool:
    """Сравниваем границы. У замкнутой стены шахта может быть далеко от внешней грани."""
    if len(other) < 3 or any(len(p) != 2 for p in other):
        return False
    left, bottom, right, top = _bounds(other)
    if (
        right < box[0] - tolerance
        or top < box[1] - tolerance
        or left > box[2] + tolerance
        or bottom > box[3] + tolerance
    ):
        return False
    a = [(x, y) for x, y in shell]
    b = [(x, y) for x, y in other]
    return any(
        _segments_distance(a[i - 1], p, b[j - 1], q) <= tolerance
        for i, p in enumerate(a)
        for j, q in enumerate(b)
    )


def _openings(floor: CadBuilding3dFloorRead, tolerance: int) -> Iterator[tuple[bool, Ring]]:
    """Полость замкнутой стены у двери даёт контур шахты, но не доказывает вырез плиты."""
    for shell in floor.slab_holes:
        yield True, shell
    doors = [
        (d.shell, _bounds(d.shell))
        for d in floor.doors
        if d.kind == "lift_door" and len(d.shell) >= 3 and all(len(p) == 2 for p in d.shell)
    ]
    if doors:
        for wall in floor.walls or ():
            for shell in wall.holes:
                if any(_near(door, box, shell, tolerance) for door, box in doors):
                    yield False, shell


@dataclass
class _Shaft:
    center: tuple[float, float]
    shell: Ring
    bounds: Bounds
    contours: dict[int, Ring] = field(default_factory=dict)
    slab_marks: set[int] = field(default_factory=set)

    def matches(self, center: tuple[float, float], box: Bounds, tolerance: int) -> bool:
        # Сравниваем с одной опорой по всей высоте, чтобы шахта не смещалась от этажа к этажу.
        if math.dist(self.center, center) > tolerance:
            return False
        x0, y0, x1, y1 = self.bounds
        if x1 <= box[0] or y1 <= box[1] or x0 >= box[2] or y0 >= box[3]:
            return False
        return all(abs(a - b) <= tolerance for a, b in zip(self.bounds, box, strict=True))

    def read(
        self, group: str, levels: dict[int, list[CadBuilding3dFloorRead]], tolerance: int
    ) -> CadBuilding3dLiftShaftRead | None:
        first, last = min(self.contours), max(self.contours)
        marks = sorted(z for z in levels if first <= z <= last)
        walls: set[str] = set()
        doors: set[str] = set()
        for z in marks:
            key = storey_key(group, z)
            shell = self.contours.get(z, self.shell)
            box = _bounds(shell)
            for floor in levels[z]:
                prefix = f"{key}:{floor.job_id}:{floor.page_index}:{floor.view}"
                for door in floor.doors:
                    if door.kind == "lift_door" and _near(shell, box, door.shell, tolerance):
                        doors.add(f"{prefix}:{door.opening_id}")
                for wall in floor.walls or ():
                    if wall.kind in ("monolith_wall", "masonry", "frame_partition") and any(
                        _near(shell, box, ring, tolerance) for ring in (wall.shell, *wall.holes)
                    ):
                        walls.add(f"{prefix}:{wall.id}")
        # Сквозные вырезы без лифтовой двери могут относиться к инженерным стоякам.
        if not doors:
            return None
        missing = [storey_key(group, z) for z in marks if z not in self.slab_marks]
        for z, next_z in pairwise(marks):
            top = z + max(f.floor_height_mm for f in levels[z])
            if next_z - top > tolerance:
                missing.append(f"{group}:gap:z{z}..z{next_z}")
        keys = [storey_key(group, z) for z in marks]
        x, y = _grid(self.center)
        return CadBuilding3dLiftShaftRead(
            shaft_id=f"lift-shaft:{keys[0]}:{x}:{y}",
            zone_shell=self.shell,
            z_bottom_mm=None,
            z_top_mm=last + max(f.floor_height_mm for f in levels[last]),
            storey_keys=keys,
            enclosing_wall_ids=sorted(walls),
            lift_door_ids=sorted(doors),
            height_assumed=any(not f.floor_height_known for z in marks for f in levels[z]),
            continuous=first < last and not missing,
            missing_slab_openings=missing,
            resolution_source="rule_derived",
        )


def build_lift_shafts(
    floors: Sequence[CadBuilding3dFloorRead], *, overlap_tolerance_mm: int = 300
) -> list[CadBuilding3dLiftShaftRead]:
    """Сопоставляем отверстия по корпусу и отметке. Части плана образуют один этаж."""
    if overlap_tolerance_mm < 0:
        raise ValueError("Допуск совмещения шахт не может быть отрицательным")
    groups: dict[str, dict[int, list[CadBuilding3dFloorRead]]] = defaultdict(
        lambda: defaultdict(list)
    )
    for floor in floors:
        if floor.elevation_known:
            groups[floor.group_key][floor.base_z_mm].append(floor)

    result: list[CadBuilding3dLiftShaftRead] = []
    for group, levels in sorted(groups.items()):
        shafts: list[_Shaft] = []
        for z, parts in sorted(levels.items()):
            # Сначала вырезы плит. Дубли на листах частей и полости стен их не заменяют.
            openings = (pair for f in parts for pair in _openings(f, overlap_tolerance_mm))
            seen: set[tuple[int, int]] = set()
            for slab, shell in sorted(openings, reverse=True):
                if any(len(p) != 2 for p in shell) or validate_polygon(shell) is not None:
                    continue
                center, box = ring_centroid(shell), _bounds(shell)
                cell = _grid(center)
                if cell in seen:
                    continue
                seen.add(cell)
                match = min(
                    (s for s in shafts if s.matches(center, box, overlap_tolerance_mm)),
                    key=lambda s: math.dist(s.center, center),
                    default=None,
                )
                if match is None:
                    match = _Shaft(center, shell, box)
                    shafts.append(match)
                match.contours.setdefault(z, shell)
                if slab:
                    match.slab_marks.add(z)
        for shaft in shafts:
            item = shaft.read(group, levels, overlap_tolerance_mm)
            if item is not None:
                result.append(item)
    return result
