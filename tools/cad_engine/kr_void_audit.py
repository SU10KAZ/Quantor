"""Независимая сверка маски и материала после экспорта, в мм. Без исправления геометрии."""

from collections.abc import Iterator, Sequence
from itertools import pairwise
from math import isfinite
from typing import Literal, TypedDict

from shapely import (
    GeometryCollection,
    LineString,
    MultiPolygon,
    Polygon,
    STRtree,
    box,
    set_precision,
    shortest_line,
    total_bounds,
)
from shapely.errors import ShapelyError
from shapely.geometry.base import BaseGeometry

type Ring = Sequence[Sequence[float]]
type Shape = Polygon | MultiPolygon

# Шаг округления масок. Это предупреждение для инспекции, не строительный допуск.
_BRIDGE_MM = 1.0


class Hole(TypedDict):
    index: int
    code: str
    cover_mm2: float | None
    clearance_mm: float | None
    cover_parts_mm2: list[float]


class Report(TypedDict):
    accepted: Literal[False]
    code: str
    lost_mm2: float | None
    added_mm2: float | None
    holes: list[Hole]
    false_voids_mm2: list[float]


def _unknown(count: int, code: str) -> Report:
    return Report(
        accepted=False,
        code=code,
        lost_mm2=None,
        added_mm2=None,
        holes=[
            Hole(
                index=i,
                code=code,
                cover_mm2=None,
                clearance_mm=None,
                cover_parts_mm2=[],
            )
            for i in range(1, count + 1)
        ],
        false_voids_mm2=[],
    )


def _parts(shape: BaseGeometry) -> Iterator[Polygon]:
    if isinstance(shape, Polygon) and not shape.is_empty:
        yield shape
    elif isinstance(shape, (MultiPolygon, GeometryCollection)):
        for part in shape.geoms:
            yield from _parts(part)


def _finite(value: float) -> float:
    if not isfinite(value):
        raise ValueError("nonfinite")
    return float(value)


def _code(flags: list[str]) -> str:
    return "+".join(dict.fromkeys(flags)) or "ok"


def _neck(region: Polygon, material: Shape) -> float | None:
    """Перемычка между сторонами одного извилистого контура."""
    if region.minimum_clearance >= _BRIDGE_MM:
        return None
    widths: list[float] = []
    for ring in (region.exterior, *region.interiors):
        coords = list(ring.coords)
        edges = [LineString([a, b]) for a, b in pairwise(coords) if a != b]
        tree = STRtree(edges)
        for i, edge in enumerate(edges):
            for j in tree.query(edge, predicate="dwithin", distance=_BRIDGE_MM):
                if j <= i + 1 or (i == 0 and j == len(edges) - 1):
                    continue
                cross = shortest_line(edge, edges[j])
                # Не путать короткое ребро или щель внутри пустоты с материалом.
                if 0 < cross.length < _BRIDGE_MM and material.contains(cross):
                    widths.append(_finite(cross.length))
    return min(widths, default=None)


def _compare(source: Polygon, material: Shape) -> Report:
    original = [Polygon(r) for r in source.interiors]
    # Дополнение в рамке даёт и открытые вырезы, и замкнутые пустоты с
    # островками материала. Кольца MultiPolygon по отдельности их не описывают.
    x0, y0, x1, y1 = total_bounds([source, material])
    frame = box(x0 - 1, y0 - 1, x1 + 1, y1 + 1)
    regions = list(_parts(frame.difference(material)))
    outer = [p for p in regions if p.exterior.equals(frame.exterior)]
    if len(outer) != 1:
        raise ValueError("missing_exterior")
    outside = outer[0]
    voids = [p for p in regions if p is not outside]
    tree = STRtree(voids)
    matches: list[list[int]] = []
    owners = [0] * len(voids)
    for hole in original:
        hits = [
            int(j)
            for j in tree.query(hole)
            if hole.relate_pattern(voids[j], "2********")
        ]
        matches.append(hits)
        for j in hits:
            owners[j] += 1

    gaps: list[float] = []
    reasons: list[list[str]] = []
    for j, void in enumerate(voids):
        shell = _finite(void.distance(outside))
        gap = shell
        flags: list[str] = []
        if shell == 0:
            flags.append("shell_touch")
        nearest = tree.query_nearest(void, exclusive=True, all_matches=False)
        if len(nearest):
            gap = min(gap, _finite(void.distance(voids[nearest[0]])))
            if void.touches(voids[nearest[0]]):
                flags.append("hole_touch")
        neck = _neck(void, material)
        if neck is not None:
            gap = min(gap, neck)
        if 0 < gap < _BRIDGE_MM or neck is not None:
            flags.append("thin_bridge")
        gaps.append(gap)
        reasons.append(flags)

    raw_tree = STRtree(original)
    holes: list[Hole] = []
    issues: list[str] = []
    for i, (hole, hits) in enumerate(zip(original, matches, strict=True), 1):
        cover = hole.intersection(material)
        open_edge = hole.relate_pattern(outside, "2********")
        flags = []
        # Один вырез может распасться даже при общей пустоте за его границей.
        if len(hits) + int(open_edge) > 1 or (
            cover.area > 0 and sum(1 for _ in _parts(hole.difference(material))) > 1
        ):
            flags.append("split")
        if any(owners[j] > 1 for j in hits):
            flags.append("merge")
        if open_edge:
            flags.append("shell_open")
        for j in hits:
            flags.extend(reasons[j])
        if not open_edge and not hits:
            flags.append("filled")
        elif cover.area > 0:
            flags.append("partial_cover")
        if any(voids[j].relate_pattern(source, "2********") for j in hits):
            flags.append("enlarged")
        if hole.intersects(source.exterior) and "shell_touch" not in flags:
            flags.append("source_shell_touch")
        for neighbor in raw_tree.query(hole, predicate="touches"):
            if not any(
                voids[a].touches(voids[b]) for a in hits for b in matches[neighbor]
            ):
                flags.append("source_hole_touch")
                break
        holes.append(
            Hole(
                index=i,
                code=_code(flags),
                cover_mm2=_finite(cover.area),
                clearance_mm=0.0
                if open_edge
                else min((gaps[j] for j in hits), default=None),
                cover_parts_mm2=sorted(_finite(p.area) for p in _parts(cover)),
            )
        )
        issues.extend(flags)

    false = sorted(_finite(p.area) for j, p in enumerate(voids) if not owners[j])
    if false:
        issues.append("false_void")
        for j, flags in enumerate(reasons):
            if not owners[j]:
                issues.extend(flags)
    if material.is_empty:
        issues.append("empty_export")
    elif isinstance(material, MultiPolygon) and len(material.geoms) > 1:
        issues.append("material_split")
    if _neck(outside, material) is not None:
        issues.append("thin_bridge")
    lost = _finite(source.difference(material).area)
    added = _finite(material.difference(source).area)
    if not issues:
        if lost:
            issues.append("material_lost")
        if added:
            issues.append("material_added")
    return Report(
        accepted=False,
        code=_code(issues),
        lost_mm2=lost,
        added_mm2=added,
        holes=holes,
        false_voids_mm2=false,
    )


def audit(raw: Sequence[Ring], exported: Shape) -> Report:
    """Коды совмещаются через «+». Зазор — до края или соседней пустоты после экспорта."""
    count = max(0, len(raw) - 1)
    failure = "invalid_raw"
    try:
        if not raw or any(
            len(r) < 3 or any(len(p) != 2 or not all(map(isfinite, p)) for p in r)
            for r in raw
        ):
            return _unknown(count, failure)
        source = Polygon(raw[0], raw[1:])
        if not source.is_valid or _finite(source.area) <= 0:
            return _unknown(count, failure)
        failure = "invalid_export"
        if not isinstance(exported, (Polygon, MultiPolygon)) or not exported.is_valid:
            return _unknown(count, failure)
        _finite(exported.area)
        failure = "geometry_error"
        # Снять сетку точности экспорта, иначе GEOS может округлить и исходник.
        return _compare(source, set_precision(exported, 0))
    except (ShapelyError, TypeError, ValueError, ArithmeticError):
        return _unknown(count, failure)
