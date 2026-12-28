"""Локальная привязка границы опоры к соседнему плану КР, координаты в мм."""

from itertools import pairwise
from math import dist, isfinite, sqrt, ulp

from shapely import (
    LinearRing,
    LineString,
    MultiPolygon,
    Point,
    Polygon,
    STRtree,
    frechet_distance,
    get_parts,
    line_merge,
)
from shapely.errors import GEOSException

type Shape = Polygon | MultiPolygon
type XY = tuple[float, float]

_DIAGONAL = sqrt(2.0)


def _parts(shape: Shape) -> list[Polygon]:
    if (
        not isinstance(shape, (Polygon, MultiPolygon))
        or shape.is_empty
        or not shape.is_valid
        or not isfinite(shape.area)
        or shape.has_z
        or shape.has_m
    ):
        raise ValueError("invalid_profile")
    return [shape] if isinstance(shape, Polygon) else list(shape.geoms)


def _vertices(shape: Polygon) -> set[XY]:
    return {xy for ring in (shape.exterior, *shape.interiors) for xy in ring.coords}


def _confirmed(gap: Polygon, base: Polygon, top: Polygon) -> bool:
    """У шва ровно две дуги с общими концами, одна с каждого плана."""
    if gap.interiors:
        return False
    old = line_merge(gap.boundary.intersection(base.boundary))
    new = line_merge(gap.boundary.intersection(top.boundary))
    if (
        not isinstance(old, LineString)
        or not isinstance(new, LineString)
        or old.is_closed
        or new.is_closed
        or not old.boundary.equals(new.boundary)
        or old.intersection(new).length > 0
        or not old.union(new).equals(gap.boundary)
    ):
        return False

    # Точки пересечения от GEOS не служат подтверждением. У торца
    # продлённой стены концы одной дуги могут лежать внутри чужих рёбер.
    if old.coords[0] != new.coords[0]:
        new = new.reverse()
    a, b = _vertices(base), _vertices(top)
    left = [xy for xy in old.coords if xy in a]
    right = [xy for xy in new.coords if xy in b]
    if not left or not right or len(left) + len(right) < 3:
        return False
    if len(left) == 1 or len(right) == 1:
        # Угол одного плана против двух концов фаски другого.
        corner = left[0] if len(left) == 1 else right[0]
        return all(dist(corner, xy) <= _DIAGONAL for xy in gap.exterior.coords)
    # Дискретное расстояние Фреше даёт монотонное сопоставление вершин
    # в обоих направлениях, включая концы длинной узкой полосы.
    return (
        frechet_distance(old, new) <= _DIAGONAL
        and frechet_distance(LineString(left), LineString(right)) <= _DIAGONAL
    )


def _roundoff(base: Polygon, top: Polygon) -> Polygon:
    """У общей вершины пересечение с наклонной гранью округлилось внутрь."""
    # Разность может быть даже пустой при отрицательном covers.
    step = 4 * max(ulp(v) for v in (*base.bounds, *top.bounds))
    if step > 1e-8 or top.difference(base).area > _DIAGONAL * step:
        return base
    vertices = _vertices(top)
    rings = [base.exterior, *base.interiors]
    for i, ring in enumerate(rings):
        coords = list(ring.coords)
        for anchor, xy in pairwise(coords):
            if xy in vertices:
                anchor, xy = xy, anchor
            if anchor not in vertices or xy in vertices or dist(anchor, xy) > _DIAGONAL:
                continue
            if not top.contains(Point(xy)) or top.boundary.distance(Point(xy)) > step:
                continue
            # Только вычисленная вершина, с проверкой строгого покрытия
            # обоих исходных контуров в каждом направлении.
            for dx, dy in (
                (-1, 0),
                (1, 0),
                (0, -1),
                (0, 1),
                (-1, -1),
                (-1, 1),
                (1, -1),
                (1, 1),
            ):
                point = (xy[0] + dx * step, xy[1] + dy * step)
                updated = rings.copy()
                updated[i] = LinearRing([point if v == xy else v for v in coords])
                trial = Polygon(updated[0], updated[1:])
                if trial.is_valid and trial.covers(base) and trial.covers(top):
                    return trial
    return base


def _align_pair(base: Polygon, top: Polygon) -> Polygon:
    if base.covers(top) or not base.relate_pattern(top, "2********"):
        return base
    for gap in get_parts(top.difference(base)):
        if not isinstance(gap, Polygon) or gap.is_empty:
            continue
        if not _confirmed(gap, base, top):
            continue
        trial = base.union(gap)
        if (
            isinstance(trial, Polygon)
            and trial.is_valid
            and len(trial.interiors) == len(base.interiors)
            and trial.covers(base)
            and trial.covers(gap)
        ):
            base = trial
    return base if base.covers(top) else _roundoff(base, top)


def align(lower: dict[str, Shape], upper: dict[str, Shape]) -> dict[str, Shape]:
    """Вернуть нижние профили с подтверждёнными швами. Входы не меняются.

    Конфликтующие предложения отклоняются вместе, без приоритета по ключу.
    """
    tops = sorted((p for g in upper.values() for p in _parts(g)), key=lambda p: p.wkb)
    index = STRtree(tops)
    result = lower.copy()
    for key, shape in lower.items():
        parts = _parts(shape)
        changed = False
        for i, base in enumerate(parts):
            for j in sorted(index.query(base)):
                try:
                    parts[i] = _align_pair(parts[i], tops[j])
                except GEOSException:
                    continue
            changed |= parts[i] is not base
        if changed:
            trial = parts[0] if isinstance(shape, Polygon) else MultiPolygon(parts)
            if trial.is_valid:
                result[key] = trial

    keys = list(result)
    shapes = list(result.values())
    neighbors = STRtree(shapes)
    for i, candidate in enumerate(shapes):
        if candidate is lower[keys[i]]:
            continue
        for j in neighbors.query(candidate):
            if i != j and candidate.relate_pattern(shapes[j], "2********"):
                result[keys[i]] = lower[keys[i]]
                result[keys[j]] = lower[keys[j]]
    return result
