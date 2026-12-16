"""Назначение дверей v2: максимум пар, затем минимум суммы расстояний центров."""

import math
from collections import deque

from .jsonx import Json, arr, num
from .models import DoorMatch, DoorSlice
from .raster import Point


def vector(value: Json) -> Point | None:
    xy = arr(value)
    if len(xy) < 2:
        return None
    x, y = num(xy[0]), num(xy[1])
    if x is None or y is None or not math.isfinite(x) or not math.isfinite(y):
        return None
    return x, y


def compatible(
    host: str | None,
    axis: Point | None,
    width: float | None,
    ref_host: str | None,
    ref_axis: Point | None,
    ref_width: float | None,
) -> bool:
    """Неизвестный признак не запрещает пару. Ось проёма ненаправленная."""
    if host and ref_host and host != ref_host:
        return False
    if axis and ref_axis:
        norm = math.hypot(*axis) * math.hypot(*ref_axis)
        if abs(math.sumprod(axis, ref_axis)) < norm * math.cos(math.radians(15)):
            return False
    return width is None or ref_width is None or abs(width - ref_width) <= ref_width * 0.25


type Edges = dict[tuple[int, int], float]


def assign(edges: Edges, tolerance: float) -> dict[int, int]:
    """Кратчайшие увеличивающие пути в остаточной сети; обратное ребро отменяет пару.

    Цены в общей двоичной шкале без округления: цикл нулевой цены не станет отрицательным.
    Узлы эталона >= 0, предсказаний — побитовое дополнение индекса.
    """
    costs = {k: v.as_integer_ratio() for k, v in edges.items() if v <= tolerance}
    scale = max((den for _, den in costs.values()), default=1)
    graph: dict[int, dict[int, int]] = {}
    for (i, j), (n, den) in costs.items():
        graph.setdefault(i, {})[~j] = n * (scale // den)
    pairs: dict[int, int] = {}
    while True:
        reverse = {~j: {i: -graph[i][~j]} for i, j in pairs.items()}
        dist = {i: 0 for i in graph if i not in pairs}
        queue = deque(dist)
        parent: dict[int, int] = {}
        while queue:
            u = queue.popleft()
            for v, cost in (graph[u] if u >= 0 else reverse.get(u, {})).items():
                candidate = dist[u] + cost
                if v not in dist or candidate < dist[v]:
                    dist[v] = candidate
                    parent[v] = u
                    queue.append(v)
        free = [v for v in dist if v < 0 and v not in reverse]
        if not free:
            return pairs
        end = min(free, key=dist.__getitem__)
        while end in parent:
            start = parent[end]
            pairs[start] = ~end
            if start not in parent:
                break
            end = parent[start]


def measure(
    edges: Edges, n_ref: int, n_pred: int, tolerance: float
) -> tuple[DoorMatch, dict[int, int]]:
    if not math.isfinite(tolerance) or tolerance < 0:
        raise ValueError("Допуск сопоставления дверей должен быть конечным и неотрицательным")
    slices: list[DoorSlice] = []
    selected: dict[int, int] = {}
    for limit in dict.fromkeys((50.0, 100.0, 300.0, tolerance)):
        pairs = assign(edges, limit)
        if limit == tolerance:
            selected = pairs
        count = len(pairs)
        slices.append(
            DoorSlice(
                limit,
                count,
                round(count / n_ref, 5) if n_ref else None,
                round(count / n_pred, 5) if n_pred else None,
                round(math.fsum(edges[pair] for pair in pairs.items()), 5),
            )
        )
    main = next(s for s in slices if s.tolerance_mm == tolerance)
    return DoorMatch(
        n_ref, n_pred, main.matched, main.recall, main.precision, tolerance, slices
    ), selected
