"""Опора спорного края плиты: повторяют ли его другие листы и начерчен ли он на своём.

Опорой служит только принятая плита или принятая стена. Спорный край соседа и край, принятый по
опоре, ничего не подтверждают, поэтому порядок листов на ответ не влияет.

Одного совпадения с соседом мало: контур чужого этажа совпадает с ним полностью. Край подтверждён,
только если на каждом участке есть толстая линия своего листа либо средняя, где край повторил
другой лист, и при этом контур наружный: за ним нет ни замкнутой области, ни второй толстой линии.
"""

from __future__ import annotations

import math
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass, replace
from itertools import groupby
from typing import Final

from shapely import MultiLineString, STRtree, union_all
from shapely.geometry import LineString, Point, Polygon
from shapely.geometry.base import BaseGeometry

from monolith_sheet_places import Affine, Sheet

SCHEMA: Final = "quantor.monolith_edge_support.v1"

_TOL_MM: Final = 60.0
_STEP_MM: Final = 100.0
_NEIGHBOURS: Final = 4
# ЖК Начало, К1–К8: у 142 верных контуров доля не ниже 0,99, разрыв до 0,3 м. Из 11 322 неверных
# первый с ошибкой площади больше 1 % проходит при доле 0,95 и разрыве 2 м.
_MIN_SHARE: Final = 0.99
_MAX_GAP_MM: Final = 500.0
# Вторая толстая линия снаружи вдоль края: у верных до 0,095 длины, у края по внутренней — от 0,3.
_SHADOW_MM: Final = (70.0, 600.0)
_MAX_SHADOW: Final = 0.1
_MIN_WALLS_INSIDE: Final = 0.95
# Лист без вертикалей этой проверки лишён: край обязан повторить другой лист. Неверный контур,
# который останавливали только стены, повторял соседей на 0,80; верный край покрытия — на 0,95.
_MIN_SUPPORT_NO_WALLS: Final = 0.9
# Просвет, который закрывает толстая линия движка, — 150 мм; здесь по половине с каждой стороны.
_CLOSE_MM: Final = 75.0
_MIN_OUTSIDE_MM2: Final = 1e6
_REACH_MM: Final = 20_000.0
# Плита соседнего тома — та же отметка с точностью до ступени.
_LEVEL_TOL_MM: Final = 600.0


@dataclass(frozen=True)
class Ink:
    """Сплошные линии листа в сетке, мм: толстые (край плиты) и средние."""

    thick: tuple[LineString, ...]
    medium: tuple[LineString, ...]


@dataclass(frozen=True)
class Gap:
    """Участок края без опоры."""

    length_mm: float
    ends: tuple[tuple[float, float], tuple[float, float]]


@dataclass(frozen=True)
class Check:
    """Опора контура и ответ, подтверждён ли он. Доли — от длины края."""

    area_mm2: float
    support: float
    support_gap_mm: float
    drawn: float
    drawn_gap_mm: float
    proven: float
    proven_gap_mm: float
    # None — контур не начерчен целиком, снаружи не смотрели.
    outside_mm2: float | None
    shadow: float | None
    walls_inside: float | None
    sources: tuple[tuple[str, float], ...]
    gaps: tuple[Gap, ...]
    failed: tuple[str, ...]

    @property
    def confirmed(self) -> bool:
        return not self.failed


@dataclass(frozen=True)
class _Edge:
    """Точки вдоль края через равный шаг, по кольцам."""

    points: tuple[Point, ...]
    rings: tuple[int, ...]

    def runs(self, ok: Sequence[bool]) -> list[tuple[int, ...]]:
        """Участки подряд идущих точек без опоры; кольцо замкнуто."""
        found: list[tuple[int, ...]] = []
        start = 0
        for size in self.rings:
            ring = range(start, start + size)
            start += size
            first = next((i for i in ring if ok[i]), None)
            if first is None:
                found.append(tuple(ring))
                continue
            turned = [*range(first, ring.stop), *range(ring.start, first)]
            groups = groupby(turned, key=lambda i: ok[i])
            found += [tuple(run) for good, run in groups if not good]
        return found

    def measure(self, ok: Sequence[bool]) -> tuple[float, float]:
        longest = max((len(r) for r in self.runs(ok)), default=0)
        return sum(ok) / len(ok), longest * _STEP_MM

    def near(self, lines: Sequence[BaseGeometry]) -> list[bool]:
        if not lines:
            return [False] * len(self.points)
        hit = STRtree(lines).query(self.points, predicate="dwithin", distance=_TOL_MM)
        good = set(hit[0].tolist())
        return [i in good for i in range(len(self.points))]


def _edge(shape: Polygon) -> _Edge:
    ring = shape.exterior.simplify(2)
    size = max(2, int(ring.length / _STEP_MM))
    points = tuple(ring.interpolate((i + 0.5) * ring.length / size) for i in range(size))
    return _Edge(points, (size,))


def _name(sheet: Sheet, own: Sheet, kind: str) -> str:
    volume = "" if sheet.volume == own.volume else f"{sheet.volume}:"
    view = "" if sheet.view is None else f".{sheet.view}"
    return f"{kind}:{volume}{sheet.page}{view}"


def _outer_faces(walls: Iterable[Polygon], shape: Polygon) -> list[BaseGeometry]:
    """Грани стен, стоящих на плите: стена за краем означает край по её внутренней грани."""
    inside = shape.buffer(_TOL_MM)
    return [w.boundary for w in walls if w.area and w.difference(inside).area < 0.02 * w.area]


def _sources(
    shape: Polygon, own: Sheet, sheets: Sequence[Sheet], skip: Collection[int]
) -> list[tuple[str, bool, list[BaseGeometry]]]:
    """Имя источника, независим ли он от своего листа, линии."""
    same = [s for s in sheets if s.volume == own.volume and s.order != own.order]
    same = [s for s in same if s.page not in skip]
    plates = sorted((s for s in same if s.plates), key=lambda s: abs(s.order - own.order))
    found: list[tuple[str, bool, list[BaseGeometry]]] = [
        (_name(s, own, "плита"), True, [g.exterior for g in s.plates]) for s in plates[:_NEIGHBOURS]
    ]
    found += [
        (_name(s, own, "стены"), True, _outer_faces(s.walls, shape))
        for s in same
        if abs(s.order - own.order) == 1
    ]
    found.append((_name(own, own, "стены"), False, _outer_faces(own.walls, shape)))
    found += [
        (_name(s, own, "плита"), True, [g.exterior for g in s.plates])
        for s in sheets
        if s.volume != own.volume
        and any(abs(a - b) <= _LEVEL_TOL_MM for a in own.levels_mm for b in s.levels_mm)
        and any(g.distance(shape) < _TOL_MM for g in s.plates)
    ]
    return found


def _outside(shape: Polygon, ink: Ink, taken: BaseGeometry | None) -> float:
    """Площадь областей за краем, замкнутых толстыми линиями: контур не наружный.

    Место `taken` уже занято другими плитами: там за краем ничего не потеряно.
    """
    core, field = shape.buffer(-2 * _TOL_MM), shape.buffer(_REACH_MM)
    lines = [g for g in ink.thick if field.intersects(g) and not core.contains(g)]
    ring = shape.exterior.buffer(_CLOSE_MM, quad_segs=1)
    band = MultiLineString(lines).buffer(_CLOSE_MM, quad_segs=1).union(ring)
    cells = [Polygon(r) for g in getattr(band, "geoms", [band]) for r in g.interiors]
    if taken is not None:
        rests = [c.difference(taken) for c in cells]
        cells = [p for g in rests for p in getattr(g, "geoms", [g]) if isinstance(p, Polygon)]
    cells = [c.buffer(_CLOSE_MM) for c in cells if c.area >= _MIN_OUTSIDE_MM2]
    cells = [c for c in cells if c.intersection(shape).area < 0.05 * c.area]
    if not cells:
        return 0.0
    joined = union_all(cells).buffer(1)
    parts = getattr(joined, "geoms", [joined])
    return float(sum(g.area for g in parts if g.distance(shape) <= 2 * _TOL_MM))


def _shadow(shape: Polygon, ink: Ink) -> float:
    """Доля края, вдоль которой снаружи рядом идёт параллельная толстая линия."""
    ring = shape.exterior.simplify(2)
    size = max(2, int(ring.length / 300))
    low, high = _SHADOW_MM
    rays: list[LineString] = []
    ways: list[tuple[float, float]] = []
    for i in range(size):
        at = (i + 0.5) * ring.length / size
        p, q = ring.interpolate(at), ring.interpolate(min(at + 20, ring.length))
        step = math.hypot(q.x - p.x, q.y - p.y)
        if step < 5:
            continue
        ux, uy = (q.x - p.x) / step, (q.y - p.y) / step
        nx, ny = uy, -ux
        if shape.contains(Point(p.x + nx * low, p.y + ny * low)):
            nx, ny = -nx, -ny
        rays.append(
            LineString(
                [(p.x + nx * low, p.y + ny * low), (p.x + nx * high, p.y + ny * high)],
            )
        )
        ways.append((ux, uy))
    if not rays or not ink.thick:
        return 0.0
    beside: set[int] = set()
    hits = STRtree(ink.thick).query(rays, predicate="intersects")
    for i, j in zip(*hits.tolist(), strict=True):
        (ax, ay), (bx, by) = ink.thick[j].coords[0], ink.thick[j].coords[-1]
        length = math.hypot(bx - ax, by - ay)
        along = abs((bx - ax) * ways[i][0] + (by - ay) * ways[i][1])
        if length >= 300 and along > 0.97 * length:
            beside.add(i)
    return len(beside) / len(rays)


def check(
    shape: Polygon,
    own: Sheet,
    sheets: Sequence[Sheet],
    ink: Ink | None,
    skip: Collection[int] = (),
    foreign: Sequence[BaseGeometry] = (),
    taken: BaseGeometry | None = None,
) -> Check:
    """Проверить внешний контур `shape` листа `own`.

    Без линий листа и чужой границы контур не подтвердить. `foreign` — граница принятой плиты
    соседнего тома той же отметки: участок на ней доказан по решению владельца. `taken` — место
    остальных плит вокруг.
    """
    edge = _edge(shape)
    count = len(edge.points)
    supported, other = [False] * count, [False] * count
    sources: list[tuple[str, float]] = []
    for name, independent, lines in _sources(shape, own, sheets, skip):
        near = edge.near(lines)
        if any(near):
            sources.append((name, round(sum(near) / count, 3)))
        supported = [a or b for a, b in zip(supported, near, strict=True)]
        if independent:
            other = [a or b for a, b in zip(other, near, strict=True)]
    thick = edge.near(ink.thick) if ink else [False] * count
    medium = edge.near(ink.medium) if ink else [False] * count
    proven = [a or (b and c) for a, b, c in zip(thick, medium, other, strict=True)]
    beyond = edge.near(foreign)
    proven = [a or b for a, b in zip(proven, beyond, strict=True)]
    supported = [a or b for a, b in zip(supported, beyond, strict=True)]
    share, gap = edge.measure(proven)
    walls = union_all(own.walls) if own.walls else None
    inside = (
        walls.intersection(shape.buffer(_TOL_MM)).area / walls.area
        if walls is not None and walls.area
        else None
    )
    failed: list[str] = []
    outside: float | None = None
    shadow: float | None = None
    drawn = ink is not None and bool(ink.thick)
    if not drawn and not foreign:
        failed.append("no_ink")
    elif share < _MIN_SHARE or gap > _MAX_GAP_MM:
        failed.append("edge_not_proven")
    elif ink is not None and ink.thick:
        # Дорогие проверки нужны только контуру, который начерчен целиком.
        outside, shadow = _outside(shape, ink, taken), _shadow(shape, ink)
        if outside:
            failed.append("not_outermost")
        if shadow > _MAX_SHADOW:
            failed.append("second_line_outside")
    support, support_gap = edge.measure(supported)
    if inside is None and support < _MIN_SUPPORT_NO_WALLS:
        failed.append("no_second_witness")
    if inside is not None and inside < _MIN_WALLS_INSIDE:
        failed.append("walls_outside")
    return Check(
        area_mm2=shape.area,
        support=support,
        support_gap_mm=support_gap,
        drawn=edge.measure(thick)[0],
        drawn_gap_mm=edge.measure(thick)[1],
        proven=share,
        proven_gap_mm=gap,
        outside_mm2=outside,
        shadow=shadow,
        walls_inside=inside,
        sources=tuple(sources),
        gaps=tuple(
            Gap(
                len(run) * _STEP_MM,
                (
                    (edge.points[run[0]].x, edge.points[run[0]].y),
                    (edge.points[run[-1]].x, edge.points[run[-1]].y),
                ),
            )
            for run in edge.runs(supported)
        ),
        failed=tuple(failed),
    )


def propose(
    own: Sheet, sheets: Sequence[Sheet], ink: Ink | None
) -> list[tuple[str, Polygon, Check]]:
    """Контуры соседних листов как догадка для листа без плиты, лучший первым.

    Контур взят у соседа, поэтому сосед его не подтверждает: из опоры убраны все листы с таким же
    контуром. Две разные подошедшие догадки противоречат друг другу: не подтверждена ни одна.
    """
    near = [s for s in sheets if s.volume == own.volume and s.order != own.order and s.plates]
    near = sorted(near, key=lambda s: abs(s.order - own.order))[:_NEIGHBOURS]
    found: list[tuple[str, Polygon, Check]] = []
    for sheet in near:
        for shape in sheet.plates:
            twins = {
                s.page
                for s in sheets
                if s.volume == own.volume and any(_same(shape, g) for g in s.plates)
            }
            if all(not _same(shape, g) for _, g, _ in found):
                name = _name(sheet, own, "плита")
                found.append((name, shape, check(shape, own, sheets, ink, twins)))
    found.sort(key=lambda row: (row[2].confirmed, row[2].proven), reverse=True)
    if sum(row[2].confirmed for row in found) < 2:
        return found
    return [(a, g, replace(c, failed=(*c.failed, "ambiguous"))) for a, g, c in found]


def _same(a: Polygon, b: Polygon) -> bool:
    return bool(a.symmetric_difference(b).area < 0.01 * a.area)


def as_details(result: Check, place: Affine) -> dict[str, object]:
    """Запись в `details` спорного края: координаты участков — в пунктах листа."""
    a, b, c, d, e, f = place
    det = a * d - b * c

    def back(p: tuple[float, float]) -> list[float]:
        x, y = p[0] - e, p[1] - f
        return [round((d * x - b * y) / det, 1), round((a * y - c * x) / det, 1)]

    return {
        "schema": SCHEMA,
        "confirmed": result.confirmed,
        "failed": list(result.failed),
        "support": round(result.support, 3),
        "support_gap_m": round(result.support_gap_mm / 1000, 1),
        "drawn": round(result.drawn, 3),
        "drawn_gap_m": round(result.drawn_gap_mm / 1000, 1),
        "proven": round(result.proven, 3),
        "proven_gap_m": round(result.proven_gap_mm / 1000, 1),
        "outside_m2": None if result.outside_mm2 is None else round(result.outside_mm2 / 1e6, 1),
        "second_line": None if result.shadow is None else round(result.shadow, 3),
        "walls_inside": None if result.walls_inside is None else round(result.walls_inside, 3),
        "sources": [{"source": name, "share": share} for name, share in result.sources],
        "gaps": [
            {"length_m": round(g.length_mm / 1000, 1), "ends_pt": [back(p) for p in g.ends]}
            for g in sorted(result.gaps, key=lambda g: -g.length_mm)
        ],
    }
