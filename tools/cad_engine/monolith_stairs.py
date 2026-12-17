"""Пробная П-образная лестница: план, встречные стрелки и задняя грань площадки."""

from __future__ import annotations

from heapq import nsmallest
from itertools import pairwise, product
from typing import Literal, TypedDict

from mask_inputs import OpeningLines
from shapely import Geometry, Polygon, box

StairHold = Literal[
    "pitch", "break", "count", "alignment", "arrows", "landing", "outside", "overlap"
]

_MAX_LANDING_CHECKS = 8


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


def _stations(
    row: list[float], pitch: float, *, right: bool = False
) -> tuple[list[float], list[int]]:
    """Допустим один разрыв внутри ряда. Не достраиваем начало и конец марша."""
    # Близкие штрихи — одна позиция. Цепочка малых сдвигов не должна
    # расширить её до нескольких позиций ни в одном направлении.
    groups = [(row[0], row[0])]
    for pos in row[1:]:
        first, last = groups[-1]
        if pos - last >= pitch * 0.1:
            groups.append((pos, pos))
        elif pos - first >= pitch * 0.1:
            return [], []
        else:
            groups[-1] = first, pos

    marks: list[float] = [groups[0][1] if right else groups[0][0]]
    inferred: list[int] = []
    for (first, a), (b, last) in pairwise(groups):
        # У исходного интервала сохраняем прежний допуск. У внешних
        # штрихов группы свой интервал: крайний шаг может отличаться.
        steps = round((b - a) / pitch)
        tolerance = 0.2 if a == row[0] or b == row[-1] else 0.08
        edge = first == row[0] or last == row[-1]
        if (
            not 1 <= steps <= 20
            or abs((b - a) / pitch - steps) > tolerance
            or abs((last - first) / pitch - steps) > (0.2 if edge else 0.08)
        ):
            return [], []
        if steps > 1:
            if inferred or edge:
                return [], []
            for n in range(1, steps):
                inferred.append(len(marks))
                marks.append(a + (b - a) * n / steps)
        marks.append(last if right else b)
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
) -> StairPair | StairHold:
    """Возвращает только первую непройденную проверку, не диагноз по чертежу."""
    upper_left, gaps = _stations(upper, pitch)
    lower_left, inferred = _stations(lower, pitch)
    if not upper_left or not lower_left:
        return "pitch"
    if gaps or not inferred:
        return "break"
    if not 6 <= len(upper_left) == len(lower_left) <= 32:
        return "count"
    # Отражение меняет местами края двойного штриха. Проверяем обе
    # границы каждого марша; при разногласии не выбираем удачную сторону.
    upper_right, _ = _stations(upper, pitch, right=True)
    lower_right, _ = _stations(lower, pitch, right=True)
    ups = [upper_left] if upper_left == upper_right else [upper_left, upper_right]
    downs = [lower_left] if lower_left == lower_right else [lower_left, lower_right]
    variants = [
        _landing(
            lines,
            axis,
            upper_span,
            lower_span,
            up,
            down,
            inferred,
            pitch,
            pen,
            plate,
            blocked,
        )
        for up, down in product(ups, downs)
    ]
    holds = {value for value in variants if isinstance(value, str)}
    if holds:
        return next(iter(holds)) if len(holds) == 1 else "landing"
    pairs = [value for value in variants if not isinstance(value, str)]
    if len({pair["back_pt"] for pair in pairs}) != 1:
        return "landing"
    # Из проверенных штрихов оставляем реальный край со стороны площадки.
    return pairs[0] if pairs[0]["lower_pt"][0] > pairs[0]["lower_pt"][-1] else pairs[-1]


def _landing(
    lines: OpeningLines,
    axis: int,
    upper_span: tuple[float, float],
    lower_span: tuple[float, float],
    upper: list[float],
    lower: list[float],
    inferred: list[int],
    pitch: float,
    pen: float,
    plate: Polygon,
    blocked: Geometry,
) -> StairPair | StairHold:
    if any(abs(a - b) > pitch * 0.25 for a, b in zip(lower, upper, strict=True)):
        return "alignment"
    direction = _arrow(lines, axis, lower_span, lower, pitch)
    if not direction or _arrow(lines, axis, upper_span, upper, pitch) != -direction:
        return "arrows"
    if direction < 0:
        lower = lower[::-1]
        inferred = sorted(len(lower) - 1 - i for i in inferred)
    else:
        upper = upper[::-1]
    start = min(lower_span[0], upper_span[0])
    end = max(lower_span[1], upper_span[1])
    turn = lower[-1]
    # Один ключ (dim, pos) — одна грань, даже при повторных штрихах.
    # Дополнительная позиция нужна только для обнаружения превышения лимита.
    candidates = (
        pos
        for (dim, pos), spans in lines.edges.items()
        if dim != axis and 2 * pitch <= (pos - turn) * direction <= end - start
        if any(
            width >= pen and abs(a - start) <= 0.1 and abs(b - end) <= 0.1
            for a, b, width in spans
        )
    )
    backs = nsmallest(_MAX_LANDING_CHECKS + 1, candidates, key=lambda x: abs(x - turn))
    if not backs:
        return "landing"
    front = min((lower[0], upper[-1]), key=lambda x: direction * x)

    def landing_hold(pos: float) -> StairHold | None:
        footprint = (
            box(front, start, pos, end) if axis == 0 else box(start, front, end, pos)
        )
        if not plate.covers(footprint):
            return "outside"
        if footprint.intersection(blocked).area > footprint.area * 0.001:
            return "overlap"
        return None

    # Дальняя грань не может компенсировать пересечение у ближайшей
    # увеличением площади. Остальные проверяем только на неоднозначность.
    back = backs[0]
    hold = landing_hold(back)
    if hold is not None:
        return hold
    if len(backs) > _MAX_LANDING_CHECKS or any(
        landing_hold(pos) is None for pos in backs[1:]
    ):
        return "landing"
    return StairPair(
        axis=axis,
        lower_span_pt=lower_span,
        upper_span_pt=upper_span,
        lower_pt=lower,
        upper_pt=upper,
        inferred=inferred,
        back_pt=back,
    )
