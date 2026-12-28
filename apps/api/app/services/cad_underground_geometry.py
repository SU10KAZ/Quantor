"""Геометрия подземной гидроизоляции: стык листов, отметки вдоль участка, скосы (ADR-0073).

Чистый Python, без Shapely и базы. Длину и площадь обводки измеряет `quantity`; здесь - только то,
чего там нет: часть за линией стыка, интеграл высоты между отметками, прибавка скосов и перевод
точек между листами. Плоские точки листа в мм - комплексные числа: связь двух листов - поворот и
сдвиг, то есть `z * turn + shift`.
"""

from __future__ import annotations

import math
from bisect import bisect_left
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import pairwise

from app.contracts.cad_underground_params import SlopeRow

Point = tuple[float, float]
Interval = tuple[float, float]


# --------------------------------------------------------------------------- линия стыка


@dataclass(frozen=True, slots=True)
class Cut:
    """Линия стыка листа: считается сторона, где `side` положительна."""

    a: Point
    b: Point
    sign: int

    def side(self, point: Point) -> float:
        return self.sign * cross(self.a, self.b, point)

    def beyond(self) -> Cut:
        return Cut(self.a, self.b, -self.sign)


def cross(a: Point, b: Point, point: Point) -> float:
    return (b[0] - a[0]) * (point[1] - a[1]) - (b[1] - a[1]) * (point[0] - a[0])


def _between(p: Point, q: Point, share: float) -> Point:
    return p[0] + (q[0] - p[0]) * share, p[1] + (q[1] - p[1]) * share


def clip_ring(ring: Sequence[Point], cuts: Sequence[Cut]) -> list[Point]:
    """Контур по считаемую сторону всех линий. У невыпуклого контура куски соединены отрезком по
    самой линии: на площадь он не влияет."""
    kept = list(ring)
    for cut in cuts:
        result: list[Point] = []
        for p, q in zip(kept, [*kept[1:], *kept[:1]], strict=True):
            at_p, at_q = cut.side(p), cut.side(q)
            if at_p >= 0:
                result.append(p)
            if (at_p > 0 > at_q) or (at_p < 0 < at_q):
                result.append(_between(p, q, at_p / (at_p - at_q)))
        kept = result
    return kept


def cut_off_rings(ring: Sequence[Point], cuts: Sequence[Cut]) -> list[list[Point]]:
    """Отрезанные куски контура, без повторов: за первой линией, затем за второй из остатка."""
    pieces = [clip_ring(ring, [*cuts[:number], cut.beyond()]) for number, cut in enumerate(cuts)]
    return [piece for piece in pieces if len(piece) > 2]


def kept_share(p: Point, q: Point, cuts: Sequence[Cut]) -> Interval | None:
    """Доли отрезка от `p` до `q`, между которыми он лежит по считаемую сторону всех линий."""
    low, high = 0.0, 1.0
    for cut in cuts:
        at_p, at_q = cut.side(p), cut.side(q)
        if at_p < 0 and at_q < 0:
            return None
        if at_p < 0 < at_q:
            low = max(low, at_p / (at_p - at_q))
        elif at_q < 0 < at_p:
            high = min(high, at_p / (at_p - at_q))
        elif at_p < 0 or at_q < 0:
            # Отрезок лишь касается линии концом.
            return None
    return (low, high) if low < high else None


# --------------------------------------------------------------------------- отметки


@dataclass(frozen=True, slots=True)
class Mark:
    """Высота в точке участка - для счёта: пределов ввода у неё нет."""

    at_mm: float
    elevation_mm: float


def value_at(marks: Sequence[Mark], at: float) -> float:
    """Отметка в точке участка: между соседними - линейно, за крайней - как у крайней."""
    after = bisect_left(marks, at, key=lambda mark: mark.at_mm)
    if after == 0:
        return marks[0].elevation_mm
    if after == len(marks):
        return marks[-1].elevation_mm
    low, high = marks[after - 1], marks[after]
    share = (at - low.at_mm) / (high.at_mm - low.at_mm)
    return low.elevation_mm + (high.elevation_mm - low.elevation_mm) * share


@dataclass(frozen=True, slots=True)
class HeightProfile:
    """Высота вдоль участка: площадь, наименьшая и наибольшая высота."""

    area_mm2: float
    low_mm: float
    high_mm: float


def height_profile(
    top: Sequence[Mark],
    bottom: Sequence[Mark],
    raise_mm: float,
    intervals: Sequence[Interval],
) -> HeightProfile:
    """Точный интеграл (верх + заведение - низ): обе линии ломаные, изломы - только в отметках."""
    area = 0.0
    heights: list[float] = []
    for start, end in intervals:
        inside = {mark.at_mm for mark in (*top, *bottom) if start < mark.at_mm < end}
        stops = [start, *sorted(inside), end]
        values = [value_at(top, at) + raise_mm - value_at(bottom, at) for at in stops]
        heights += values
        area += sum(
            (b - a) * (h + g) / 2
            for a, b, h, g in zip(stops, stops[1:], values, values[1:], strict=False)
        )
    return HeightProfile(area, min(heights), max(heights))


def mark_gap(marks: Sequence[Mark], intervals: Sequence[Interval]) -> float:
    """Наибольшее расстояние вдоль участка до ближайшей отметки."""
    positions = [mark.at_mm for mark in marks]
    middles = [(a + b) / 2 for a, b in pairwise(positions)]
    return max(
        min(abs(at - position) for position in positions)
        for start, end in intervals
        for at in (start, end, *(m for m in middles if start < m < end))
    )


# --------------------------------------------------------------------------- скосы


def narrow_size(row: SlopeRow) -> tuple[float, float] | None:
    """Размеры узкой стороны `rect`; не положительные - на такой глубине скосы сошлись бы раньше."""
    if row.width_mm is None:
        return None
    if row.size_at == "narrow":
        return row.length_mm, row.width_mm
    double = 2 * _run(row)
    return row.length_mm - double, row.width_mm - double


def _run(row: SlopeRow) -> float:
    """Заложение: ширина скоса в плане."""
    return 0.0 if row.angle_deg == 90 else row.depth_mm / math.tan(math.radians(row.angle_deg))


def slope_extra_mm2(row: SlopeRow) -> float:
    """Прибавка к площади в плане: наклонная грань минус её проекция, у отвесной - вся грань."""
    size = narrow_size(row)
    vertical = row.angle_deg == 90
    if size is None:
        base = row.length_mm * (row.depth_mm if vertical else _run(row))
    elif vertical:
        base = 2 * (size[0] + size[1]) * row.depth_mm
    else:
        double = 2 * _run(row)
        base = (size[0] + double) * (size[1] + double) - size[0] * size[1]
    share = 1.0 if vertical else 1 / math.cos(math.radians(row.angle_deg)) - 1
    return base * share * row.count


# --------------------------------------------------------------------------- система двух листов


@dataclass(frozen=True, slots=True)
class Motion:
    """Перевод точек листа (мм) в общую систему: поворот и сдвиг."""

    turn: complex = 1 + 0j
    shift: complex = 0j

    def __call__(self, point: complex) -> complex:
        return point * self.turn + self.shift

    def after(self, inner: Motion) -> Motion:
        return Motion(self.turn * inner.turn, self.turn * inner.shift + self.shift)

    def inverse(self) -> Motion:
        back = self.turn.conjugate()
        return Motion(back, -self.shift * back)


def motion_between(source: tuple[complex, complex], target: tuple[complex, complex]) -> Motion:
    """Точки `source` в точки `target`; разная длина отрезков делится пополам от середины."""
    turn = (target[1] - target[0]) / (source[1] - source[0])
    turn /= abs(turn)
    return Motion(turn, (target[0] + target[1]) / 2 - (source[0] + source[1]) / 2 * turn)
