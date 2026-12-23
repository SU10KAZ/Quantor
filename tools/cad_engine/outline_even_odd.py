"""Офлайн: два простых цикла в одном чётно-нечётном пути PDF с общей точкой."""

import math
from collections import Counter

from shapely import Point, Polygon
from shapely.errors import ShapelyError
from shapely.geometry.base import BaseGeometry

type Vertex = tuple[float, float]
MAX_VERTICES = 2049


def touching_cycles(path: list[Vertex], *, even_odd: bool) -> BaseGeometry | None:
    """Разделяем только по точному повтору вершины. Новых рёбер не добавляем."""
    if not even_odd or not 7 <= len(path) <= MAX_VERTICES or path[0] != path[-1]:
        return None
    if not all(math.isfinite(x) and math.isfinite(y) for x, y in path):
        return None
    counts = Counter(path[:-1])
    repeated = [v for v, n in counts.items() if n > 1]
    if len(repeated) != 1 or counts[repeated[0]] != 2:
        return None
    pivot = repeated[0]
    start = path.index(pivot)
    end = path.index(pivot, start + 1)
    first, second = path[start : end + 1], path[end:] + path[1 : start + 1]
    if min(len(first), len(second)) < 4:
        return None
    try:
        a, b = Polygon(first), Polygon(second)
        if not all(g.is_valid and 0 < g.area < math.inf for g in (a, b)):
            return None
        if not a.boundary.intersection(b.boundary).equals(Point(pivot)):
            return None
        result = a.symmetric_difference(b)
        if result.is_empty or not result.is_valid or not 0 < result.area < math.inf:
            return None
        return result
    except ShapelyError:
        return None
