"""Кандидаты для сверки ступенчатых разрезов КР, без автоматической приёмки.

В системе отображения u идёт вдоль разреза, v — поперёк. На каждом
переходе нужны два Г-образных уголка. Продольные плечи направлены наружу,
поперечные — навстречу друг другу на одной оси. Соседние уголки могут
иметь общий штрих, если он целиком соединяет их вершины.
Поддержаны оба направления смещения, несколько ступеней и возврат на
исходную линию. Косые и разветвлённые следы не восстанавливаются.
"""

import re
from bisect import bisect_left, bisect_right
from collections import Counter
from collections.abc import Mapping, Sequence
from itertools import combinations, pairwise
from math import isfinite
from typing import NamedTuple

from shapely import LineString, Polygon, get_parts
from shapely.affinity import affine_transform

_MARK = re.compile(r"([А-ЯЁA-Z0-9]+)(?:\s*\(\s*(\d+)\s*\))?")
_ALIGN = 0.75  # pt, несовпадение осей штрихов при печати в PDF


class _Bar(NamedTuple):
    lo: float
    hi: float
    axis: float
    thickness: float

    @property
    def length(self) -> float:
        return self.hi - self.lo

    @property
    def mid(self) -> float:
        return (self.lo + self.hi) / 2


class _Label(NamedTuple):
    u: float
    v: float
    ref: str | None


class _Corner(NamedTuple):
    arm: _Bar
    leg: _Bar
    incoming: bool
    direction: int


def _box(
    row: Sequence[object], horizontal: bool
) -> tuple[float, float, float, float] | None:
    coords = [
        float(t) for t in row if isinstance(t, (float, int)) and not isinstance(t, bool)
    ]
    if len(row) != 4 or len(coords) != 4 or not all(map(isfinite, coords)):
        return None
    x, y, r, b = coords
    if x >= r or y >= b:
        return None
    return (x, y, r, b) if horizontal else (y, x, b, r)


def _bars(rows: Sequence[object], horizontal: bool) -> tuple[list[_Bar], list[_Bar]]:
    along, across = set[_Bar](), set[_Bar]()
    for row in rows:
        if not isinstance(row, (list, tuple)) or not (box := _box(row, horizontal)):
            continue
        u, v, r, b = box
        if r - u >= 3 * (b - v):
            along.add(_Bar(u, r, (v + b) / 2, b - v))
        elif b - v >= 3 * (r - u):
            across.add(_Bar(v, b, (u + r) / 2, r - u))
    return sorted(along), sorted(across, key=lambda bar: bar.axis)


def _labels(rows: Sequence[object], name: str, horizontal: bool) -> set[_Label]:
    labels = set[_Label]()
    requested = _MARK.fullmatch(name.strip())
    if not requested:
        return labels
    for row in rows:
        if (
            not isinstance(row, (list, tuple))
            or len(row) != 5
            or not isinstance(row[0], str)
        ):
            continue
        mark = _MARK.fullmatch(row[0].strip())
        if (
            not mark
            or mark[1] != requested[1]
            or (requested[2] and mark[2] != requested[2])
        ):
            continue
        if box := _box(row[1:], horizontal):
            u, v, r, b = box
            labels.add(_Label((u + r) / 2, (v + b) / 2, mark[2]))
    return labels


def _same_pen(a: _Bar, b: _Bar) -> bool:
    return max(a.thickness, b.thickness) <= 1.5 * min(a.thickness, b.thickness)


def _corners(arms: list[_Bar], legs: list[_Bar]) -> list[_Corner]:
    # Ищем примыкание именно концов. Сквозное пересечение не задаёт поворот.
    axes = [leg.axis for leg in legs]
    reach = max((leg.thickness for leg in legs), default=0) / 2 + _ALIGN
    found = []
    for arm in arms:
        for u, incoming in ((arm.hi, True), (arm.lo, False)):
            lo = bisect_left(axes, u - reach)
            hi = bisect_right(axes, u + reach)
            for leg in legs[lo:hi]:
                if (
                    not _same_pen(arm, leg)
                    or abs(leg.axis - u) > leg.thickness / 2 + _ALIGN
                ):
                    continue
                for v, direction in ((leg.lo, 1), (leg.hi, -1)):
                    if abs(v - arm.axis) <= arm.thickness / 2 + _ALIGN:
                        found.append(_Corner(arm, leg, incoming, direction))
    return sorted(found, key=lambda c: c.leg.axis)


def _mates(a: _Corner, b: _Corner, column: list[_Corner]) -> bool:
    if b.incoming or a.direction != -b.direction:
        return False
    span = (b.arm.axis - a.arm.axis) * a.direction
    # Хвосты обоих поперечных штрихов должны остаться между линиями.
    return (
        span > max(a.arm.thickness, b.arm.thickness)
        and max(a.leg.length, b.leg.length) <= span + a.arm.thickness + _ALIGN
        and _same_pen(a.leg, b.leg)
        # На одной поперечной оси могут стоять несколько независимых пар.
        # Перемычка через начало следующей пары недопустима.
        and not any(
            c.incoming
            and _ALIGN < (c.arm.axis - a.arm.axis) * a.direction < span - _ALIGN
            for c in column
        )
    )


def _chain(
    left: _Bar, right: _Bar, corners: list[_Corner]
) -> tuple[list[list[float]], set[_Corner]] | None:
    inside = [
        c for c in corners if left.hi < c.leg.axis < right.lo and _same_pen(left, c.arm)
    ]
    used = set[_Corner]()
    points = [[left.mid, left.axis]]
    last = left
    for start in inside:
        if not start.incoming or abs(start.arm.axis - last.axis) > _ALIGN:
            continue
        # Нельзя пропустить незаконченный поворот и перейти к следующему.
        column = [c for c in inside if abs(c.leg.axis - start.leg.axis) <= _ALIGN]
        exits = [other for other in column if _mates(start, other, column)]
        if len(exits) != 1 or (start.arm != last and start.arm.lo < last.hi - _ALIGN):
            return None
        end = exits[0]
        u = (start.leg.axis + end.leg.axis) / 2
        points.extend([[u, last.axis], [u, end.arm.axis]])
        used.update((start, end))
        last = end.arm
    if not used or abs(last.axis - right.axis) > _ALIGN or last.hi > right.lo + _ALIGN:
        return None
    # Вторая ветвь или неполный угол на тех же линиях делает выбор спорным.
    if any(
        c not in used and any(abs(c.arm.axis - v) <= _ALIGN for _, v in points)
        for c in inside
    ):
        return None
    return points + [[right.mid, last.axis]], used


def stepped(
    plan: Mapping[str, object], name: str, horizontal: bool
) -> list[list[list[float]]]:
    """По центрам крайних штрихов, в порядке возрастания X либо Y, в pt."""
    pts, bars = plan.get("pts"), plan.get("bars")
    if not isinstance(pts, (tuple, list)) or not isinstance(bars, (tuple, list)):
        return []
    labels = _labels(pts, name, horizontal)
    if len(labels) < 2:
        return []
    arms, legs = _bars(bars, horizontal)
    corners = _corners(arms, legs)
    if not corners:
        return []
    inner = {c.arm for c in corners}
    ends = []
    for arm in arms:
        if arm in inner or arm.length < 6 * arm.thickness:
            continue
        hits = [
            p
            for p in labels
            if abs(p.u - arm.mid) < 1.9 * arm.length
            and 3 < abs(p.v - arm.axis) < 1.6 * arm.length
        ]
        if len(hits) == 1:
            ends.append((arm, hits[0]))
    paths = []
    for (left, a), (right, b) in combinations(ends, 2):
        if (
            a == b
            or (a.ref and b.ref and a.ref != b.ref)
            or (a.v - left.axis) * (b.v - right.axis) <= 0
            or abs(left.length - right.length) >= 1
            or not _same_pen(left, right)
            or right.mid - left.mid <= 5 * max(left.length, right.length)
        ):
            continue
        if chain := _chain(left, right, corners):
            points, used = chain
            paths.append((a, b, points, used))
    # Даже при разных ссылках две пары стрелок не могут делить один перелом.
    counts = Counter(p for a, b, _, _ in paths for p in (a, b))
    bends = Counter(c for _, _, _, used in paths for c in used)
    return [
        points if horizontal else [[v, u] for u, v in points]
        for a, b, points, used in paths
        if counts[a] == counts[b] == 1 and all(bends[c] == 1 for c in used)
    ]


def projected_intervals(
    polygons: Sequence[Sequence[Sequence[Sequence[float]]]],
    trace: Sequence[Sequence[float]],
    rot: Sequence[float],
    horizontal: bool,
) -> list[list[float]]:
    """Проекции внутренних частей сечений в pt. Соседние ступени не склеиваем."""
    a, b, c, d, e, f = rot
    i = 0 if horizontal else 1
    runs = [
        LineString((p, q))
        for p, q in pairwise(trace)
        if p[1 - i] == q[1 - i] and p[i] != q[i]
    ]
    intervals: list[list[float]] = []
    for outer, *holes in polygons:
        shape = affine_transform(Polygon(outer, holes), [a, c, b, d, e, f])
        if not shape.is_valid:
            raise ValueError("Некорректный контур")
        for run in runs:
            # Даже при пересечении внутренности часть линии может идти по границе.
            section = run.intersection(shape).difference(shape.boundary)
            for part in get_parts(section):
                if isinstance(part, LineString) and part.length > 0:
                    intervals.append([part.bounds[i], part.bounds[i + 2]])
    result: list[list[float]] = []
    for lo, hi in sorted(intervals):
        if result and lo < result[-1][1]:
            result[-1][1] = max(result[-1][1], hi)
        else:
            result.append([lo, hi])
    return result
