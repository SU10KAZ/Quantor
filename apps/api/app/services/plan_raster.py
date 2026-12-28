"""Площади сечений этажа по месту: контуры в строках битов, без Shapely.

Строка - целое число, бит - клетка `STEP_MM` × `STEP_MM`, центр которой внутри контура. Пересечение,
объединение и запас на неточность - операции над целыми: этаж сравнивается за десятки миллисекунд.
Клетки отвечают на вопрос «где бетон стоит, а где нет»; сама площадь контура - `area_mm2`, точная.
План больше предела не растрируется: `PlanSizeError`.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Final

Point = tuple[float, float]
Ring = Sequence[Point]
# Наружное кольцо и отверстия, все открытые.
Shape = Sequence[Ring]

# Стены этажа - от 80 мм: шаг в десять раз меньше самой тонкой держит долю в пределах процентов.
STEP_MM: Final = 10.0
_CELL_M2: Final = STEP_MM * STEP_MM / 1e6
# Предел габарита. Строка занимает память по всей ширине плана, поэтому одна вершина в 10 км от
# здания стоила бы гигабайта. Башня - до 2 тыс. м², план в 20 тыс. м² - 25 МБ на маску.
MAX_SIDE_M: Final = 500.0
MAX_BOX_M2: Final = 20_000.0


class PlanSizeError(ValueError):
    """Габарит плана не похож на здание: битая вершина или чужие единицы."""


def check_size(x0: float, y0: float, x1: float, y1: float, every: float = 0.0) -> None:
    """Габарит в мм; больше предела или не число (`every` - сумма вершин) - `PlanSizeError`."""
    width, height = (x1 - x0) / 1000, (y1 - y0) / 1000
    if not all(map(math.isfinite, (width, height, every))):
        raise PlanSizeError("Габарит контуров не определён: в вершинах не числа")
    if max(width, height) > MAX_SIDE_M or width * height > MAX_BOX_M2:
        raise PlanSizeError(
            f"Габарит контуров {width:.0f} × {height:.0f} м больше предела сверки "
            f"({MAX_SIDE_M:.0f} м и {MAX_BOX_M2:.0f} м²)"
        )


def area_mm2(shape: Shape) -> float:
    """Площадь контура без отверстий."""
    rings = [
        abs(
            math.fsum(
                x0 * y1 - x1 * y0
                for (x0, y0), (x1, y1) in zip(ring, (*ring[1:], ring[0]), strict=True)
            )
        )
        / 2
        for ring in shape
        if len(ring) >= 3
    ]
    return max(0.0, rings[0] - math.fsum(rings[1:])) if rings else 0.0


# Отрезок клеток: строка, первый столбец и столбец за последним.
_Run = tuple[int, int, int]


def _wide(row: int, n: int) -> int:
    """Биты с запасом `n` в обе стороны; нулевой бит ответа на `n` столбцов левее."""
    done = 0
    while done < 2 * n:
        step = min(done + 1, 2 * n - done)
        row |= row << step
        done += step
    return row


@dataclass(frozen=True, slots=True)
class Spot:
    """Связный участок клеток: площадь и точка на нём самом, мм."""

    m2: float
    x: float
    y: float


@dataclass(slots=True)
class Mask:
    """Клетки плана: номер строки -> биты столбцов от `left`."""

    left: int
    rows: dict[int, int] = field(default_factory=dict)

    @property
    def area_m2(self) -> float:
        return sum(row.bit_count() for row in self.rows.values()) * _CELL_M2

    def _aligned(self, row: int, left: int) -> int:
        shift = self.left - left
        return row << shift if shift >= 0 else row >> -shift

    def common(self, other: Mask) -> Mask:
        few, many = (self, other) if len(self.rows) <= len(other.rows) else (other, self)
        return Mask(
            few.left,
            {
                y: both
                for y, row in few.rows.items()
                if (theirs := many.rows.get(y)) and (both := row & many._aligned(theirs, few.left))
            },
        )

    def without(self, other: Mask) -> Mask:
        return Mask(
            self.left,
            {
                y: rest
                for y, row in self.rows.items()
                if (rest := row & ~other._aligned(other.rows.get(y, 0), self.left))
            },
        )

    def beyond(self, other: Mask, by_mm: float) -> Mask:
        """Клетки, от которых до `other` дальше `by_mm` - одинаково во все стороны: у повёрнутого
        здания допуск тот же."""
        n = round(by_mm / STEP_MM)
        shift = other.left - n - self.left
        circle: dict[int, list[int]] = {}
        for up in range(-n, n + 1):
            circle.setdefault(int(math.sqrt((n + 0.5) ** 2 - up**2)), []).append(up)
        rows: dict[int, int] = {}
        for y, row in self.rows.items():
            near = 0
            for half, ups in circle.items():
                found = 0
                for up in ups:
                    found |= other.rows.get(y + up, 0)
                if found:
                    near |= _wide(found, half) << (n - half)
            if rest := row & ~(near << shift if shift >= 0 else near >> -shift):
                rows[y] = rest
        return Mask(self.left, rows)

    def outside(self, box: tuple[float, float, float, float], by_mm: float) -> Mask:
        """Клетки за прямоугольником, раздвинутым на `by_mm`."""
        x0, y0, x1, y1 = box[0] - by_mm, box[1] - by_mm, box[2] + by_mm, box[3] + by_mm
        first, last = (max(0, round(x / STEP_MM) - self.left) for x in (x0, x1))
        inner = (1 << last) - (1 << first) if last > first else 0
        rows = {
            y: rest
            for y, row in self.rows.items()
            if (rest := row & ~inner if y0 <= y * STEP_MM < y1 else row)
        }
        return Mask(self.left, rows)

    def _runs(self, y: int) -> list[_Run]:
        """Отрезки строки подряд."""
        row, at = self.rows[y], self.left
        runs: list[_Run] = []
        while row:
            skip = (row & -row).bit_length() - 1
            row >>= skip
            size = (~row & (row + 1)).bit_length() - 1
            row >>= size
            runs.append((y, at + skip, at + skip + size))
            at += skip + size
        return runs

    def spots(self) -> list[Spot]:
        """Связные участки (соседство и по углу), крупные - первыми."""
        runs: list[_Run] = []
        parent: list[int] = []

        def root(i: int) -> int:
            while parent[i] != i:
                parent[i] = i = parent[parent[i]]
            return i

        above = range(0)
        for y in sorted(self.rows):
            row = self._runs(y)
            here = range(len(runs), len(runs) + len(row))
            runs += row
            parent += here
            if above and runs[above[0]][0] == y - 1:
                i, j = here.start, above.start
                while i < here.stop and j < above.stop:
                    (_, start, end), (_, start_above, end_above) = runs[i], runs[j]
                    if start <= end_above and start_above <= end:
                        parent[root(i)] = root(j)
                    if end < end_above:
                        i += 1
                    else:
                        j += 1
            above = here
        found: dict[int, list[_Run]] = {}
        for i, run in enumerate(runs):
            found.setdefault(root(i), []).append(run)
        spots: list[Spot] = []
        for own in found.values():
            y, start, end = own[len(own) // 2]
            cells = sum(b - a for _y, a, b in own)
            spots.append(Spot(cells * _CELL_M2, (start + end) / 2 * STEP_MM, (y + 0.5) * STEP_MM))
        return sorted(spots, key=lambda spot: (-spot.m2, spot.x, spot.y))

    @property
    def box(self) -> tuple[float, float, float, float] | None:
        """Габарит клеток, мм."""
        if not self.rows:
            return None
        every = 0
        for row in self.rows.values():
            every |= row
        low = (every & -every).bit_length() - 1
        return (
            (self.left + low) * STEP_MM,
            min(self.rows) * STEP_MM,
            (self.left + every.bit_length()) * STEP_MM,
            (max(self.rows) + 1) * STEP_MM,
        )


def _fill(shape: Shape) -> Mask | None:
    """Клетки одного контура: правило чётности, отверстия вычитаются сами."""
    points = [p for ring in shape for p in ring]
    if not points:
        return None
    xs, ys = [x for x, _y in points], [y for _x, y in points]
    # Сумма ловит и NaN в середине списка: `min` и `max` его пропускают.
    check_size(min(xs), min(ys), max(xs), max(ys), sum(xs) + sum(ys))
    left = math.floor(min(xs) / STEP_MM)
    rows: dict[int, int] = {}
    for ring in shape:
        for (x0, y0), (x1, y1) in zip(ring, (*ring[1:], ring[0]), strict=True):
            if y0 == y1:
                continue
            if y0 > y1:
                x0, y0, x1, y1 = x1, y1, x0, y0
            slope = (x1 - x0) / (y1 - y0)
            # Все клетки левее пересечения меняют чётность; у вертикального ребра они одни и те же.
            edge = (1 << (math.ceil(x0 / STEP_MM - 0.5) - left)) - 1
            # Строки, центр которых в полуинтервале [y0, y1).
            for y in range(math.ceil(y0 / STEP_MM - 0.5), math.ceil(y1 / STEP_MM - 0.5)):
                if slope:
                    x = x0 + ((y + 0.5) * STEP_MM - y0) * slope
                    edge = (1 << (math.ceil(x / STEP_MM - 0.5) - left)) - 1
                rows[y] = rows.get(y, 0) ^ edge
    return Mask(left, {y: row for y, row in rows.items() if row})


def fill(shapes: Iterable[Shape]) -> Mask:
    """Объединение контуров: накрытое дважды считается один раз."""
    return merged([mask for shape in shapes if (mask := _fill(shape)) is not None])


def merged(masks: Sequence[Mask]) -> Mask:
    """Объединение масок; разлетевшиеся части вместе больше предела - `PlanSizeError`."""
    boxes = [box for mask in masks if (box := mask.box) is not None]
    if len(boxes) > 1:
        x0, y0, x1, y1 = zip(*boxes, strict=True)
        check_size(min(x0), min(y0), max(x1), max(y1))
    left = min((mask.left for mask in masks if mask.rows), default=0)
    rows: dict[int, int] = {}
    for mask in masks:
        shift = mask.left - left
        if mask.rows:
            for y, row in mask.rows.items():
                rows[y] = rows.get(y, 0) | (row << shift)
    return Mask(left, rows)
