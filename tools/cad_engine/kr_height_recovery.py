"""Высота пропущенной вертикали КР до низа плит верхнего вида, в мм."""

from __future__ import annotations

from collections import defaultdict
from math import isfinite
from typing import Literal, TypedDict

from kr_ifc_audit_contacts import Prism
from shapely import MultiPolygon, Polygon, STRtree, union_all
from shapely.errors import ShapelyError

Profile = Polygon | MultiPolygon
Status = Literal["supported", "blocked", "conflict"]


class Assessment(TypedDict):
    status: Status
    height_mm: int | None
    reason: str
    neighbors: list[int]
    coverage: float


def _valid(shape: Profile) -> bool:
    area = shape.area
    return isfinite(area) and area > 0 and shape.is_valid


def _result(
    status: Status,
    reason: str,
    neighbors: list[int] | None = None,
    coverage: float = 0.0,
    height_mm: int | None = None,
) -> Assessment:
    return {
        "status": status,
        "height_mm": height_mm,
        "reason": reason,
        "neighbors": neighbors or [],
        "coverage": coverage,
    }


class HeightIndex:
    """Индексы тел относятся к одному тому, проекции сравниваются внутри frame."""

    def __init__(self, prisms: list[Prism]) -> None:
        if len({p.index for p in prisms}) != len(prisms):
            raise ValueError("Индексы призм должны быть уникальны")
        self._items = tuple(prisms)
        self._by_id = {p.index: p for p in prisms}
        self._tree = STRtree([p.polygon for p in prisms])
        self._slabs: dict[str, set[int]] = defaultdict(set)
        self._unknown: set[int] = set()
        for p in prisms:
            if p.slab:
                self._slabs[p.frame].add(p.index)
            if not p.usable or p.top <= p.bottom or not _valid(p.polygon):
                self._unknown.add(p.index)

    def _nearest(
        self, frame: str, bottom_mm: int, polygon: Profile, omit: int | None
    ) -> list[Prism]:
        # В поиске первой преграды участвуют и тела за пределами верхнего вида.
        levels: dict[int, list[Prism]] = defaultdict(list)
        for pos in self._tree.query(polygon):
            p = self._items[int(pos)]
            if p.index != omit and p.frame == frame and p.top > bottom_mm:
                levels[p.bottom].append(p)
        for z in sorted(levels):
            hits: list[Prism] = []
            for p in levels[z]:
                shape = p.polygon.envelope if p.index in self._unknown else p.polygon
                # Пересечение внутренностей по площади, без касаний кромкой или точкой.
                if polygon.relate_pattern(shape, "2********"):
                    hits.append(p)
            if hits:
                return sorted(hits, key=lambda item: item.index)
        return []

    def assess(
        self,
        frame: str,
        bottom_mm: int,
        polygon: Profile,
        *,
        target_indices: set[int],
        candidate_mm: int | None = None,
    ) -> Assessment:
        """Соседи на ближайшей отметке и доля покрытия допустимыми плитами."""
        return self._assess(
            frame, bottom_mm, polygon, target_indices, candidate_mm, None
        )

    def predict_existing(self, index: int) -> Assessment:
        """Контроль без подсказки: исключить саму вертикаль и не читать её верх."""
        p = self._by_id[index]
        if p.slab or not p.usable:
            return _result("blocked", "invalid_subject")
        return self._assess(
            p.frame, p.bottom, p.polygon, self._slabs.get(p.frame, set()), None, index
        )

    def _assess(
        self,
        frame: str,
        bottom_mm: int,
        polygon: Profile,
        target_indices: set[int],
        candidate_mm: int | None,
        omit: int | None,
    ) -> Assessment:
        if not target_indices:
            return _result("blocked", "no_targets")
        if not target_indices <= self._slabs.get(frame, set()):
            return _result("blocked", "invalid_targets")
        if not _valid(polygon):
            return _result("blocked", "invalid_polygon")

        try:
            hits = self._nearest(frame, bottom_mm, polygon, omit)
            if not hits:
                return _result("blocked", "no_projection")
            ids = [p.index for p in hits]
            height = hits[0].bottom - bottom_mm
            slabs = [
                p.polygon
                for p in hits
                if height > 0
                and p.index in target_indices
                and p.index not in self._unknown
            ]
            full, share = False, 0.0
            if slabs:
                roof = slabs[0] if len(slabs) == 1 else union_all(slabs)
                # Площадь с крошечным отверстием может округлиться до полной.
                full = roof.covers(polygon)
                share = 1.0 if full else roof.intersection(polygon).area / polygon.area
        except ShapelyError:
            return _result("blocked", "geometry_error")

        if not isfinite(share):
            return _result("blocked", "geometry_error", ids)
        share = min(1.0, share)
        if not self._unknown.isdisjoint(ids):
            return _result("blocked", "unknown_profile", ids, share)
        if any(not p.slab for p in hits):
            return _result("conflict", "existing_vertical", ids, share)
        if height <= 0:
            return _result("conflict", "inside_slab", ids)
        if len(slabs) != len(hits):
            return _result("conflict", "foreign_slab", ids, share)
        if not full:
            return _result("blocked", "partial_coverage", ids, share)
        if candidate_mm is not None and candidate_mm != height:
            return _result("conflict", "candidate_mismatch", ids, share)
        return _result("supported", "full_coverage", ids, share, height)
