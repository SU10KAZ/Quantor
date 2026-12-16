"""Пробная П-образная лестница: план, встречные стрелки и задняя грань площадки."""

from __future__ import annotations

from itertools import pairwise
from typing import TypedDict

from mask_inputs import OpeningLines
from shapely import Geometry, Polygon, box


class StairPair(TypedDict):
    axis: int
    lower_span_pt: tuple[float, float]
    upper_span_pt: tuple[float, float]
    lower_pt: list[float]
    upper_pt: list[float]
    inferred: list[int]
    back_pt: float


def _arrow(
    lines: OpeningLines,
    axis: int,
    span: tuple[float, float],
    row: list[float],
    pitch: float,
) -> int:
    """Два крыла в середине ширины марша. Противоречащие стрелки запрещают подъём."""
    center = sum(span) / 2
    directions = set()
    terminal = False
    for (x, y, _), ends in lines.joints.items():
        along, across = (x, y) if axis == 0 else (y, x)
        if (
            len(ends) != 2
            or abs(across - center) > pitch * 0.2
            or not row[0] - pitch * 0.15 <= along <= row[-1] + pitch * 0.15
        ):
            continue
        a, b = sorted(ends)
        u, v = along - a[axis], along - b[axis]
        l, r = a[1 - axis] - across, b[1 - axis] - across
        if (
            u * v <= 0
            or l * r >= 0
            or not 0.25 * pitch <= abs(u) <= 1.5 * pitch
            or not 0.15 <= abs(l / u) <= 0.75
            or max(abs(l + r), abs(u - v)) > pitch * 0.1
        ):
            continue
        directions.add(1 if u > 0 else -1)
        terminal |= abs(along - (row[-1] if u > 0 else row[0])) <= pitch * 0.15
    return directions.pop() if terminal and len(directions) == 1 else 0


def _stations(row: list[float], pitch: float) -> tuple[list[float], list[int]]:
    """Допустим один разрыв внутри ряда. Не достраиваем начало и конец марша."""
    marks: list[float] = [row[0]]
    inferred: list[int] = []
    for i, (a, b) in enumerate(pairwise(row)):
        if b - a < pitch * 0.1:
            continue
        steps = round((b - a) / pitch)
        tolerance = 0.2 if i in (0, len(row) - 2) else 0.08
        if not 1 <= steps <= 20 or abs((b - a) / pitch - steps) > tolerance:
            return [], []
        if steps > 1:
            if inferred or i == 0 or i == len(row) - 2:
                return [], []
            for n in range(1, steps):
                inferred.append(len(marks))
                marks.append(a + (b - a) * n / steps)
        marks.append(b)
    return marks, inferred


def stair_pair(
    lines: OpeningLines,
    axis: int,
    upper_span: tuple[float, float],
    lower_span: tuple[float, float],
    upper: list[float],
    lower: list[float],
    pitch: float,
    pen: float,
    plate: Polygon,
    blocked: Geometry,
) -> StairPair | None:
    upper, gaps = _stations(upper, pitch)
    lower, inferred = _stations(lower, pitch)
    if gaps or not inferred or not 6 <= len(upper) == len(lower) <= 32:
        return None
    if any(abs(a - b) > pitch * 0.25 for a, b in zip(lower, upper, strict=True)):
        return None
    direction = _arrow(lines, axis, lower_span, lower, pitch)
    if not direction or _arrow(lines, axis, upper_span, upper, pitch) != -direction:
        return None
    if direction < 0:
        lower.reverse()
        inferred = sorted(len(lower) - 1 - i for i in inferred)
    else:
        upper.reverse()
    start = min(lower_span[0], upper_span[0])
    end = max(lower_span[1], upper_span[1])
    turn = lower[-1]
    backs = {
        pos
        for (dim, pos), spans in lines.edges.items()
        if dim != axis and 2 * pitch <= (pos - turn) * direction <= end - start
        for a, b, width in spans
        if width >= pen and abs(a - start) <= 0.1 and abs(b - end) <= 0.1
    }
    if not backs:
        return None
    back = min(backs, key=lambda x: abs(x - turn))
    front = min((lower[0], upper[-1]), key=lambda x: direction * x)
    footprint = (
        box(front, start, back, end) if axis == 0 else box(start, front, end, back)
    )
    if (
        not plate.covers(footprint)
        or footprint.intersection(blocked).area > footprint.area * 0.001
    ):
        return None
    return StairPair(
        axis=axis,
        lower_span_pt=lower_span,
        upper_span_pt=upper_span,
        lower_pt=lower,
        upper_pt=upper,
        inferred=inferred,
        back_pt=back,
    )
