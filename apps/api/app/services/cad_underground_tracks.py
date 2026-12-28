"""Одно и то же место на двух участках подземной части (ADR-0073): общие куски линий, контуров.

Чистый Python, без Shapely и базы. Точки - мм в общей системе листов: у линий комплексные числа, у
контуров пары. Участков сотни, поэтому сначала сравниваются габариты, а куски ищутся по одному:
вызывающий останавливается, как только ответ ясен.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from typing import Final

from app.services.cad_underground_geometry import Interval, Point

Box = tuple[float, float, float, float]
# Насколько могут разойтись в этой точке два листа, мм.
Slack = Callable[[complex], float]

# Синус угла, до которого два отрезка считаются идущими вдоль друг друга.
PARALLEL_SIN: Final = 0.2
SCANLINES: Final = 64


def no_slack(_point: complex) -> float:
    return 0.0


# --------------------------------------------------------------------------- линии


@dataclass(frozen=True, slots=True)
class Span:
    """Прямой кусок участка: расстояния от начала участка и концы, мм."""

    start: float
    end: float
    a: complex
    b: complex


@dataclass(frozen=True, slots=True)
class Track:
    """Линия участка с габаритами кусков; `box` пуст, когда линии нет."""

    spans: list[Span]
    boxes: list[Box]
    box: Box | None

    @classmethod
    def of(cls, spans: Sequence[Span]) -> Track:
        boxes = [
            (
                min(span.a.real, span.b.real),
                min(span.a.imag, span.b.imag),
                max(span.a.real, span.b.real),
                max(span.a.imag, span.b.imag),
            )
            for span in spans
        ]
        return cls(list(spans), boxes, _around(boxes))

    @property
    def length_mm(self) -> float:
        return sum(end - start for start, end in merged((s.start, s.end) for s in self.spans))


def _around(boxes: Sequence[Box]) -> Box | None:
    if not boxes:
        return None
    return (
        min(box[0] for box in boxes),
        min(box[1] for box in boxes),
        max(box[2] for box in boxes),
        max(box[3] for box in boxes),
    )


def _grown(box: Box, by: float) -> Box:
    return box[0] - by, box[1] - by, box[2] + by, box[3] + by


def _apart(a: Box, b: Box) -> bool:
    return a[2] < b[0] or b[2] < a[0] or a[3] < b[1] or b[3] < a[1]


@dataclass(frozen=True, slots=True)
class Shared:
    """Общий кусок двух участков: расстояния вдоль первого и соответствующие - вдоль второго."""

    first: Interval
    second: Interval


def _shared(p: Span, q: Span, aside_mm: float, extend_mm: float, slack: Slack) -> Shared | None:
    length, other = abs(p.b - p.a), abs(q.b - q.a)
    if length == 0 or other == 0:
        return None
    along = (p.b - p.a) / length
    # Концы второго отрезка в осях первого: вдоль и поперёк.
    c, d = (q.a - p.a) * along.conjugate(), (q.b - p.a) * along.conjugate()
    if abs(d.imag - c.imag) > PARALLEL_SIN * other:
        return None
    low = max(0.0, min(c.real, d.real) - extend_mm)
    high = min(length, max(c.real, d.real) + extend_mm)
    if high <= low:
        return None
    limit = aside_mm + max(slack(p.a + along * low), slack(p.a + along * high))
    slope = (d.imag - c.imag) / (d.real - c.real)
    if slope == 0:
        if abs(c.imag) > limit:
            return None
    else:
        # Отрезки расходятся: общее место - только там, где они ближе допуска.
        near, far = sorted(c.real + (side - c.imag) / slope for side in (-limit, limit))
        low, high = max(low, near), min(high, far)
        if high <= low:
            return None
    ends = [q.start + (q.end - q.start) * (at - c.real) / (d.real - c.real) for at in (low, high)]
    return Shared((p.start + low, p.start + high), (ends[0], ends[1]))


def shared_spans(
    first: Track,
    second: Track,
    *,
    aside_mm: float,
    extend_mm: float = 0.0,
    slack: Slack = no_slack,
) -> Iterator[Shared]:
    """Где первый участок идёт вдоль второго не дальше `aside_mm`. Касание концами не в счёт."""
    if first.box is None or second.box is None:
        return
    x0, y0, x1, y1 = first.box
    # Расхождение листов растёт от точек стыка: больше всего оно в углу габарита.
    corners = (complex(x0, y0), complex(x0, y1), complex(x1, y0), complex(x1, y1))
    reach = aside_mm + extend_mm + max(slack(corner) for corner in corners)
    around_first, around_second = _grown(first.box, reach), _grown(second.box, reach)
    if _apart(first.box, around_second):
        return
    others = sorted(
        (
            (box, span)
            for box, span in zip(second.boxes, second.spans, strict=True)
            if not _apart(box, around_first)
        ),
        key=lambda item: item[0][0],
    )
    if not others:
        return
    for box, p in zip(first.boxes, first.spans, strict=True):
        if _apart(box, around_second):
            continue
        left, top, right, bottom = _grown(box, reach)
        for other, q in others:
            if other[0] > right:
                break
            if other[2] < left or other[3] < top or other[1] > bottom:
                continue
            piece = _shared(p, q, aside_mm, extend_mm, slack)
            if piece is not None:
                yield piece


def merged(intervals: Iterable[Interval]) -> list[Interval]:
    result: list[Interval] = []
    for start, end in sorted(intervals):
        if result and start <= result[-1][1]:
            result[-1] = (result[-1][0], max(result[-1][1], end))
        else:
            result.append((start, end))
    return result


def gaps(whole: Sequence[Interval], covered: Sequence[Interval]) -> list[Interval]:
    """Чего не хватает до `whole`; `covered` - слитые интервалы по возрастанию."""
    result: list[Interval] = []
    for start, end in whole:
        at = start
        for low, high in covered:
            if high <= at or low >= end:
                continue
            if low > at:
                result.append((at, low))
            at = max(at, high)
        if at < end:
            result.append((at, end))
    return result


# --------------------------------------------------------------------------- контуры


def ring_box(ring: Sequence[Point]) -> Box:
    xs, ys = [point[0] for point in ring], [point[1] for point in ring]
    return min(xs), min(ys), max(xs), max(ys)


def ring_area(ring: Sequence[Point]) -> float:
    ahead = [*ring[1:], *ring[:1]]
    return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, ahead, strict=True))) / 2


def ring_perimeter(ring: Sequence[Point]) -> float:
    ahead = [*ring[1:], *ring[:1]]
    return sum(abs(complex(*b) - complex(*a)) for a, b in zip(ring, ahead, strict=True))


def _crossings(ring: Sequence[Point], low: float, step: float) -> list[list[float]]:
    """Точки, где контур пересекает каждую из горизонталей."""
    lines: list[list[float]] = [[] for _ in range(SCANLINES)]
    for a, b in zip(ring, [*ring[1:], *ring[:1]], strict=True):
        (x, y), (x1, y1) = (a, b) if a[1] < b[1] else (b, a)
        if y1 <= low or y == y1:
            continue
        slope = (x1 - x) / (y1 - y)
        number = max(0, int((y - low) / step - 0.5))
        while number < SCANLINES:
            at = low + (number + 0.5) * step
            if at >= y1:
                break
            if at >= y:
                lines[number].append(x + (at - y) * slope)
            number += 1
    for line in lines:
        line.sort()
    return lines


def ring_overlap_mm2(first: Sequence[Point], second: Sequence[Point]) -> float:
    """Площадь пересечения двух контуров по горизонталям: для проверки, а не для итога."""
    a, b = ring_box(first), ring_box(second)
    low, high = max(a[1], b[1]), min(a[3], b[3])
    if high <= low or min(a[2], b[2]) <= max(a[0], b[0]):
        return 0.0
    step = (high - low) / SCANLINES
    length = 0.0
    for mine, others in zip(
        _crossings(first, low, step), _crossings(second, low, step), strict=True
    ):
        for left, right in zip(mine[::2], mine[1::2], strict=False):
            for start, end in zip(others[::2], others[1::2], strict=False):
                length += max(0.0, min(right, end) - max(left, start))
    return length * step
