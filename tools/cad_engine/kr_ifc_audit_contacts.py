"""Горизонтальные грани призм КР. Все координаты здесь в миллиметрах."""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass
from typing import Literal

from shapely import MultiPolygon, Polygon, STRtree, box, union_all
from shapely.geometry.base import BaseGeometry

Side = Literal["bottom", "top"]


@dataclass(frozen=True)
class Prism:
    index: int  # Индекс в elements отчёта одного тома.
    frame: str
    slab: bool
    bottom: int
    top: int
    polygon: Polygon | MultiPolygon
    usable: (
        bool  # Недостоверный профиль участвует только габаритом в поиске кандидатов.
    )


@dataclass(frozen=True)
class Evidence:
    element: int
    dz_mm: int
    distance_mm: float | None
    share: float | None
    relation: str


@dataclass(frozen=True)
class Face:
    slab: str
    vertical: str
    coverage: float
    exact: bool
    evidence: list[Evidence]


@dataclass(frozen=True)
class Check:
    element: int
    bottom: Face
    top: Face
    missing: str
    missing_exact: str


def _missing(bottom: bool, top: bool) -> str:
    if bottom and top:
        return "none"
    if bottom:
        return "top"
    return "bottom" if top else "both"


class _Level:
    """Индекс одной отметки ответной грани, отдельно для каждой системы координат."""

    def __init__(self, items: list[Prism]) -> None:
        self.items = items
        self.tree = STRtree([p.polygon for p in items])
        self.low = min((p.bottom for p in items if p.slab), default=None)
        self.high = max((p.top for p in items if p.slab), default=None)

    def has_slab(self, side: Side, z: int) -> bool:
        if side == "bottom":
            return self.low is not None and self.low < z
        return self.high is not None and self.high > z

    def nearby(self, shape: BaseGeometry) -> list[Prism]:
        # Запрос по габариту без intersects сохраняет кандидатов внутри отверстий.
        return [self.items[int(i)] for i in sorted(self.tree.query(shape))]


def _state(matches: list[Evidence], empty: str) -> str:
    relations = {item.relation for item in matches}
    for label in ("overlap", "unknown", "hole", "touch", "near"):
        if label in relations:
            return label
    return empty


class Contacts:
    def __init__(self, prisms: list[Prism], z_mm: float, xy_mm: float) -> None:
        self.z_mm = z_mm
        self.xy_mm = xy_mm
        groups: dict[tuple[str, Side, int], list[Prism]] = defaultdict(list)
        for p in prisms:
            groups[p.frame, "bottom", p.top].append(p)
            groups[p.frame, "top", p.bottom].append(p)
        self.levels = {key: _Level(items) for key, items in groups.items()}
        self.heights: dict[tuple[str, Side], list[int]] = defaultdict(list)
        for frame, side, z in sorted(groups):
            self.heights[frame, side].append(z)

    def check(self, p: Prism) -> Check:
        bottom = self._face(p, "bottom")
        top = self._face(p, "top")

        def classify(exact: bool) -> str:
            found = []
            for side in (bottom, top):
                overlap = side.exact if exact else side.coverage > 0
                if not overlap and any(
                    e.relation == "unknown" and (not exact or e.dz_mm == 0)
                    for e in side.evidence
                ):
                    return "unknown"
                found.append(overlap)
            return _missing(found[0], found[1])

        return Check(p.index, bottom, top, classify(False), classify(True))

    def _face(self, p: Prism, side: Side) -> Face:
        shape = p.polygon
        if not p.usable:
            raise ValueError("Нельзя проверять вертикаль с недостоверным контуром")
        z = p.bottom if side == "bottom" else p.top
        heights = self.heights[p.frame, side]
        start = bisect_left(heights, z - self.z_mm)
        stop = bisect_right(heights, z + self.z_mm)
        x0, y0, x1, y1 = shape.bounds
        d = self.xy_mm
        window = box(x0 - d, y0 - d, x1 + d, y1 + d) if d else shape
        slabs: list[Evidence] = []
        verticals: list[Evidence] = []
        pieces: list[BaseGeometry] = []
        has_slab = False
        for h in heights[start:stop]:
            level = self.levels[p.frame, side, h]
            has_slab |= level.has_slab(side, z)
            for other in level.nearby(window):
                if other.index == p.index:
                    continue
                # Даже при большом допуске сосед должен продолжаться за грань.
                if (side == "bottom" and other.bottom >= z) or (
                    side == "top" and other.top <= z
                ):
                    continue
                target = slabs if other.slab else verticals
                polygon = other.polygon
                if not other.usable:
                    target.append(Evidence(other.index, h - z, None, None, "unknown"))
                    continue
                common = shape.intersection(polygon)
                distance = shape.distance(polygon) if common.is_empty else 0.0
                if common.area > 0:
                    relation = "overlap"
                    pieces.append(common)
                elif any(
                    part.interiors and Polygon(part.exterior).covers(shape)
                    for part in (
                        polygon.geoms
                        if isinstance(polygon, MultiPolygon)
                        else [polygon]
                    )
                ):
                    relation = "hole"
                elif distance == 0:
                    relation = "touch"
                elif distance <= d:
                    relation = "near"
                else:
                    continue
                target.append(
                    Evidence(
                        other.index, h - z, distance, common.area / shape.area, relation
                    )
                )
        evidence = slabs + verticals
        area = (
            union_all(pieces).area
            if len(pieces) > 1
            else sum(piece.area for piece in pieces)
        )
        return Face(
            _state(slabs, "outside" if has_slab else "no_slab_at_level"),
            _state(verticals, "none"),
            min(1.0, area / shape.area),
            any(e.dz_mm == 0 and e.relation == "overlap" for e in evidence),
            evidence,
        )
