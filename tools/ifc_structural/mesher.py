"""Структурированные сетки плит. Нумерация по строкам, обход ячейки против часовой стрелки."""

from collections.abc import Sequence
from dataclasses import dataclass
from itertools import pairwise
from math import ceil, isfinite

Point = tuple[float, float]
Rect = tuple[float, float, float, float]
Quad = tuple[int, int, int, int]


@dataclass(frozen=True)
class QuadMesh:
    """Индексы опор лежат на заданных линиях, по умолчанию на внешней кромке.

    Закрепления для расчёта задаются отдельно. Метки left/right/bottom/top
    соответствуют сторонам габаритного прямоугольника.
    """

    nodes_xy_m: tuple[Point, ...]
    quads: tuple[Quad, ...]
    support_node_indices: tuple[int, ...]
    node_boundary_tags: dict[str, tuple[int, ...]]


def _align(
    edges: set[float], support_lines: Sequence[float]
) -> tuple[set[float], set[float]]:
    """Сливаем совпадающие по точности вычислений грани, сохраняя признак опоры."""
    supports = set(support_lines)
    if not all(map(isfinite, edges | supports)):
        raise ValueError("Координаты должны быть конечными")
    low, high = min(edges), max(edges)
    tolerance = (high - low) * 1e-12
    if not all(low - tolerance <= x <= high + tolerance for x in supports):
        raise ValueError("Линия сетки за пределами плиты")
    anchors: set[float] = set()
    aligned: set[float] = set()
    current = low
    for value in sorted(edges | supports):
        if high - value <= tolerance:
            current = high
        elif value - current > tolerance:
            current = value
        anchors.add(current)
        if value in supports:
            aligned.add(current)
    return anchors, aligned


def _axis(length: float, count: int, anchors: set[float]) -> list[float]:
    if length <= 0 or not isinstance(count, int) or count < 1:
        raise ValueError("Нужны положительные длина и число делений")
    # Заданная грань приоритетнее практически совпадающей регулярной линии.
    grid = {0.0, length, *anchors}
    for i in range(1, count):
        coord = length * i / count
        if all(abs(coord - a) > length * 1e-12 for a in anchors):
            grid.add(coord)
    return sorted(grid)


def _subdivide(coords: set[float], step: float) -> list[float]:
    anchors = sorted(coords)
    grid = [anchors[0]]
    for a, b in pairwise(anchors):
        count = ceil((b - a) / step)
        grid.extend(a + (b - a) * i / count for i in range(1, count))
        grid.append(b)
    return grid


def _inside(x: float, y: float, ring: Sequence[Point]) -> bool:
    hit = False
    ax, ay = ring[-1]
    for bx, by in ring:
        if (ay > y) != (by > y) and x < ax + (y - ay) * (bx - ax) / (by - ay):
            hit = not hit
        ax, ay = bx, by
    return hit


def _mesh(
    xs: list[float],
    ys: list[float],
    support_x: set[float],
    support_y: set[float],
    holes: Sequence[Sequence[Point]],
    outer: Sequence[Point] = (),
    skew: float = 0.0,
) -> QuadMesh:
    cells: set[tuple[int, int]] = set()
    openings: set[tuple[int, int]] = set()
    used: set[tuple[int, int]] = set()
    for j, y0 in enumerate(ys[:-1]):
        y = (y0 + ys[j + 1]) / 2
        for i, x0 in enumerate(xs[:-1]):
            x = (x0 + xs[i + 1]) / 2
            if len(outer) and not _inside(x, y, outer):
                continue
            if any(_inside(x, y, ring) for ring in holes):
                openings.add((i, j))
                continue
            cells.add((i, j))
            used.update(((i, j), (i + 1, j), (i + 1, j + 1), (i, j + 1)))
    if not cells:
        raise ValueError("В контуре нет ячеек плиты")

    nodes: list[Point] = []
    ids: dict[tuple[int, int], int] = {}
    supports: list[int] = []
    tags: dict[str, set[int]] = {
        key: set() for key in ("left", "right", "bottom", "top", "outer", "opening")
    }
    locked_x = support_x.union(x for ring in holes for x, _ in ring)
    for i, j in sorted(used, key=lambda p: (p[1], p[0])):
        x, y = xs[i], ys[j]
        index = len(nodes)
        ids[i, j] = index
        if x in support_x or y in support_y:
            supports.append(index)
        if x == xs[0]:
            tags["left"].add(index)
        if x == xs[-1]:
            tags["right"].add(index)
        if y == ys[0]:
            tags["bottom"].add(index)
        if y == ys[-1]:
            tags["top"].add(index)
        # Сдвигаем только внутренние узлы, сохраняя грани проёмов и опор.
        if skew and 0 < j < len(ys) - 1 and 0 < i < len(xs) - 1 and x not in locked_x:
            x += (-1) ** j * skew * min(x - xs[i - 1], xs[i + 1] - x)
        nodes.append((x, y))

    quads: list[Quad] = []
    for i, j in sorted(cells, key=lambda p: (p[1], p[0])):
        a, b = ids[i, j], ids[i + 1, j]
        c, d = ids[i + 1, j + 1], ids[i, j + 1]
        quads.append((a, b, c, d))
        for neighbor, edge in (
            ((i, j - 1), (a, b)),
            ((i + 1, j), (b, c)),
            ((i, j + 1), (c, d)),
            ((i - 1, j), (d, a)),
        ):
            if neighbor not in cells:
                tags["opening" if neighbor in openings else "outer"].update(edge)
    boundaries = {key: tuple(sorted(indices)) for key, indices in tags.items()}
    fixed = tuple(supports) if support_x or support_y else boundaries["outer"]
    return QuadMesh(tuple(nodes), tuple(quads), fixed, boundaries)


def build_rect_mesh(
    lx_m: float,
    ly_m: float,
    nx: int,
    ny: int,
    *,
    openings_rect: Sequence[Rect] = (),
    extra_x: Sequence[float] = (),
    extra_y: Sequence[float] = (),
    skew_factor: float = 0.0,
) -> QuadMesh:
    """Добавляет линии к регулярной сетке. Сдвиг задаётся в долях шага."""
    if not -1 < skew_factor < 1:
        raise ValueError("Модуль сдвига должен быть меньше шага сетки")
    holes: list[tuple[Point, ...]] = []
    for x0, y0, x1, y1 in openings_rect:
        if not (0 <= x0 < x1 <= lx_m and 0 <= y0 < y1 <= ly_m):
            raise ValueError("Некорректные границы проёма")
        holes.append(((x0, y0), (x1, y0), (x1, y1), (x0, y1)))
    xs, sx = _align({0.0, lx_m}.union(x for ring in holes for x, _ in ring), extra_x)
    ys, sy = _align({0.0, ly_m}.union(y for ring in holes for _, y in ring), extra_y)
    return _mesh(
        _axis(lx_m, nx, xs), _axis(ly_m, ny, ys), sx, sy, holes, skew=skew_factor
    )


def build_polygon_plate_mesh(
    outer_xy_m: Sequence[Point],
    target_h_m: float,
    *,
    openings_xy_m: Sequence[Sequence[Point]] = (),
    snap_coords_x: Sequence[float] = (),
    snap_coords_y: Sequence[float] = (),
) -> QuadMesh:
    """Наклонные грани аппроксимируются ступенчато по центрам ячеек."""
    if not isfinite(target_h_m) or target_h_m <= 0:
        raise ValueError("Нужен положительный шаг сетки")
    rings = (outer_xy_m, *openings_xy_m)
    if any(len(ring) < 3 for ring in rings):
        raise ValueError("Контур должен содержать хотя бы три вершины")
    xs, sx = _align({x for ring in rings for x, _ in ring}, snap_coords_x)
    ys, sy = _align({y for ring in rings for _, y in ring}, snap_coords_y)
    return _mesh(
        _subdivide(xs, target_h_m),
        _subdivide(ys, target_h_m),
        sx,
        sy,
        openings_xy_m,
        outer_xy_m,
    )
