"""Перенос точного контура на сетку 0,001 мм для IFC без потери топологии.

Сначала каждая вершина просто округляется. Если контур при этом повреждён,
строится вариант GEOS с узлами на сетке: он убирает шпильки нулевой ширины.
Оба варианта проходят одну проверку по исходному контуру, иначе отказ.
Результат — кандидат, инженерной приёмкой не является.
"""

from collections.abc import Sequence
from math import isfinite

import numpy as np
import shapely
from shapely import LinearRing, Polygon, STRtree, set_precision
from shapely.errors import GEOSException
from shapely.geometry.base import BaseGeometry

GRID = 0.001
# Зазор меньше этого — погрешность преобразования координат, а не форма.
_NOISE = 1e-6
# Ближе половины шага вершина и чужая грань на сетке неразличимы.
_CLEARANCE = GRID / 2 - _NOISE
# Наибольший радиус утраченного участка, в шагах сетки. Запас к половине шага
# нужен там, где шпилька смыкается со сдвигом основной грани.
_THIN = 0.6
# Допустимое изменение каждого кольца относительно его площади.
_LOSS = 0.01
# Дальше точности double уже не хватает для сравнения с шагом сетки.
_LIMIT = 1e9

Ring = Sequence[Sequence[float]]


class _Refused(Exception):
    """Вариант не сохраняет исходный контур. Текст — код причины."""


def _round(ring: Ring) -> list[tuple[float, float]]:
    """Вершины на сетке без подряд идущих повторов, без замыкающей точки."""
    result: list[tuple[float, float]] = []
    for x, y in ring:
        point = (round(x, 3) + 0.0, round(y, 3) + 0.0)
        if not result or result[-1] != point:
            result.append(point)
    while len(result) > 1 and result[0] == result[-1]:
        result.pop()
    if len(result) < 3:
        raise _Refused("collapsed_ring")
    return result


def _rings(shape: Polygon) -> list[LinearRing]:
    return [shape.exterior, *shape.interiors]


def _rounded(source: Polygon) -> Polygon:
    shell, *holes = (_round(r.coords) for r in _rings(source))
    return Polygon(shell, holes)


def _snapped(source: Polygon) -> Polygon:
    shape: BaseGeometry = source
    # Сдвиг грани к узлу изредка подводит её к соседней вершине, тогда повтор.
    for _ in range(3):
        shape = set_precision(set_precision(shape, GRID), 0)
        if shape.is_empty:
            raise _Refused("collapsed_profile")
        if not isinstance(shape, Polygon):
            raise _Refused("split_profile")
        if shape.minimum_clearance >= _CLEARANCE:
            break
    return _rounded(shape)


def _match_holes(source: Polygon, shape: Polygon) -> Polygon:
    """Вернуть отверстия в исходном порядке. Каждому — ровно одно своё."""
    if len(source.interiors) != len(shape.interiors):
        raise _Refused("changed_holes")
    holes = [Polygon(r) for r in shape.interiors]
    tree = STRtree(holes)
    order: list[int] = []
    for ring in source.interiors:
        hole = Polygon(ring)
        shared = [
            (hole.intersection(holes[i]).area, -int(i))
            for i in tree.query(hole, predicate="intersects")
        ]
        area, index = max(shared, default=(0.0, 0))
        if area <= 0 or -index in order:
            raise _Refused("changed_holes")
        order.append(-index)
    return Polygon(shape.exterior, [shape.interiors[i] for i in order])


def _contacts(rings: list[LinearRing]) -> set[tuple[int, int]]:
    """Пары соприкасающихся колец: между ними нет материала."""
    left, right = STRtree(rings).query(rings, predicate="dwithin", distance=_NOISE)
    return {(int(i), int(j)) for i, j in zip(left, right, strict=True) if i < j}


def _distances(ring: LinearRing, target: LinearRing) -> np.ndarray:
    return shapely.distance(shapely.points(shapely.get_coordinates(ring)[:-1]), target)


def _thick(change: BaseGeometry) -> bool:
    """Есть ли в изменении участок шире погрешности сетки."""
    if change.is_empty:
        return False
    # Местные координаты в шагах сетки: смещение 0,0006 мм при координате
    # в сотни метров теряло бы значащие цифры.
    origin = np.array(change.bounds[:2])
    local = shapely.transform(change, lambda xy: (xy - origin) / GRID)
    return not local.buffer(-_THIN).is_empty


def _check(
    source: Polygon, shape: Polygon, vertex_wise: bool
) -> tuple[Polygon, dict[str, object]]:
    # Второй контроль — в целых шагах, где координаты представимы точно.
    lattice = shapely.transform(shape, lambda xy: np.rint(xy / GRID))
    if shape.is_empty or not shape.is_valid or not lattice.is_valid:
        raise _Refused("invalid_profile")
    shape = _match_holes(source, shape)
    clearance = shape.minimum_clearance
    if clearance < _CLEARANCE:
        raise _Refused("narrow_gap")
    before, after = _rings(source), _rings(shape)
    if _contacts(before) != _contacts(after):
        raise _Refused("changed_contact")

    shift = spike = 0.0
    spikes = 0
    for old, new in zip(before, after, strict=True):
        area = Polygon(old).area
        change = Polygon(old).symmetric_difference(Polygon(new))
        if change.area > _LOSS * area:
            raise _Refused("ring_size")
        moved = float(_distances(new, old).max())
        if moved > GRID or change.area > GRID * old.length:
            raise _Refused("boundary_shift")
        # При повершинном округлении грань не уходит дальше своих вершин.
        # Вариант GEOS меняет состав вершин, поэтому ширина проверяется отдельно.
        if not vertex_wise and _thick(change):
            raise _Refused("lost_area")
        shift = max(shift, moved)
        lost = _distances(old, new)
        lost = lost[lost > GRID]
        if lost.size:
            spikes += int(lost.size)
            spike = max(spike, float(lost.max()))
    return shape, {
        "shift_mm": shift,
        "spikes": spikes,
        "spike_mm": spike,
        "difference_mm2": source.symmetric_difference(shape).area,
        "delta_mm2": shape.area - source.area,
        "clearance_mm": clearance,
        "vertices": [sum(len(r.coords) - 1 for r in rs) for rs in (before, after)],
        "holes": len(after) - 1,
    }


def snap(raw: Sequence[Ring]) -> dict[str, object]:
    """Контур на сетке 0,001 мм или отказ с причиной.

    raw — кольца одного полигона в мм до округления: наружное, затем отверстия.
    При успехе code = "ok", shape — Polygon с отверстиями в исходном порядке.
    При отказе shape = None, code — причина, attempts — причина по вариантам.
    """
    attempts: dict[str, str] = {}
    result: dict[str, object] = {
        "code": "bad_input",
        "accepted": False,
        "shape": None,
        "attempts": attempts,
    }
    try:
        rings = [[(float(x), float(y)) for x, y in ring] for ring in raw]
        if not rings:
            return result
        if any(not isfinite(v) or abs(v) > _LIMIT for r in rings for p in r for v in p):
            return result | {"code": "coordinate_range"}
        source = Polygon(rings[0], rings[1:])
    except (TypeError, ValueError):
        return result
    if source.is_empty or not source.is_valid:
        return result | {"code": "invalid_source"}

    for method, build in (("rounded", _rounded), ("snapped", _snapped)):
        try:
            shape, measures = _check(source, build(source), method == "rounded")
        except _Refused as exc:
            attempts[method] = str(exc)
        except GEOSException:
            attempts[method] = "geometry_error"
        else:
            return result | {"code": "ok", "shape": shape, "method": method} | measures
    return result | {"code": attempts["snapped"]}


def repair_opening(raw, exported, index):
    """Только указанная пустота. Не переносить ошибку посадки на края других плит."""
    if (
        not isinstance(exported, Polygon)
        or not exported.is_valid
        or type(index) is not int
        or not 1 <= index < len(raw)
        or len(exported.interiors) != len(raw) - 1
    ):
        return None
    proposal = snap(raw)
    if proposal["code"] != "ok":
        return None
    original = Polygon(raw[index])
    if original.minimum_clearance >= _NOISE:
        return None

    def locate(profile):
        return [
            i
            for i, h in enumerate(profile.interiors)
            if Polygon(h).intersection(original).area
            > 0.99 * max(original.area, Polygon(h).area)
        ]

    before = locate(exported)
    new = locate(proposal["shape"])
    if len(before) != 1 or len(new) != 1:
        return None
    rings = list(exported.interiors)
    old = original.symmetric_difference(Polygon(rings[before[0]])).area
    rings[before[0]] = proposal["shape"].interiors[new[0]]
    updated = Polygon(exported.exterior, rings)
    err = original.symmetric_difference(Polygon(rings[before[0]])).area
    if (
        not updated.is_valid
        or err >= old
        or err > 100
        or _contacts(_rings(exported)) != _contacts(_rings(updated))
    ):
        return None
    return updated, {
        "before_mm2": old,
        "after_mm2": err,
        "index": index,
        "accepted": False,
    }
