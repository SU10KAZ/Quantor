"""Геометрия участков кровли: точка в многоугольнике с отверстиями, внутренняя точка и перевод
между мм вида и нормализованными координатами страницы (ADR-0064). Чистый Python, без Shapely.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Final

from app.services.cad_facade_windows import point_in_ring
from app.services.cad_finishes import FinishFrame
from app.services.geometry.transform import (
    NormalizedPoint,
    PageGeometryValue,
    PdfDisplayPoint,
    normalized_to_pdf_display,
    pdf_display_to_normalized,
)

Point = tuple[float, float]
Ring = Sequence[Point]

SCANLINES: Final = 64


def point_in_area(point: Point, shell: Ring, holes: Sequence[Ring]) -> bool:
    x, y = point
    return point_in_ring(x, y, shell) and not any(point_in_ring(x, y, hole) for hole in holes)


def _edge_distance(point: Point, a: Point, b: Point) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    length2 = dx * dx + dy * dy
    t = 0.0
    if length2 > 0.0:
        t = max(0.0, min(1.0, ((point[0] - a[0]) * dx + (point[1] - a[1]) * dy) / length2))
    return math.hypot(point[0] - a[0] - t * dx, point[1] - a[1] - t * dy)


def representative_point(shell: Ring, holes: Sequence[Ring]) -> Point | None:
    """Точка внутри участка подальше от границ: лучшая из середин отрезков горизонталей.

    Подальше от границы - чтобы точка осталась внутри участка после сдвига контура новым
    прогоном. Вырожденный контур - `None`.
    """
    edges = [
        (ring[i], ring[(i + 1) % len(ring)]) for ring in (shell, *holes) for i in range(len(ring))
    ]
    low = min(y for _, y in shell)
    step = (max(y for _, y in shell) - low) / SCANLINES
    best: tuple[float, Point] | None = None
    for line in range(SCANLINES):
        y = low + (line + 0.5) * step
        xs = sorted(
            a[0] + (y - a[1]) / (b[1] - a[1]) * (b[0] - a[0])
            for a, b in edges
            if (a[1] > y) != (b[1] > y)
        )
        for left, right in zip(xs[::2], xs[1::2], strict=False):
            point = ((left + right) / 2.0, y)
            distance = min(_edge_distance(point, a, b) for a, b in edges)
            if distance > 0.0 and (best is None or distance > best[0]):
                best = (distance, point)
    return None if best is None else best[1]


def _page(frame: FinishFrame) -> PageGeometryValue:
    return PageGeometryValue(frame.page_width_pt, frame.page_height_pt)


def mm_to_norm(point: Point, frame: FinishFrame) -> NormalizedPoint:
    """Кадр вида: `pt = origin_pt + (x_mm, -y_mm) / mm_per_pdf_point`."""
    shown = PdfDisplayPoint(
        x=frame.origin_pt[0] + point[0] / frame.mm_per_pdf_point,
        y=frame.origin_pt[1] - point[1] / frame.mm_per_pdf_point,
    )
    return pdf_display_to_normalized(shown, _page(frame))


def norm_to_mm(point: NormalizedPoint, frame: FinishFrame) -> Point:
    shown = normalized_to_pdf_display(point, _page(frame))
    return (
        (shown.x - frame.origin_pt[0]) * frame.mm_per_pdf_point,
        -(shown.y - frame.origin_pt[1]) * frame.mm_per_pdf_point,
    )
