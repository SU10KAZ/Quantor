"""Геометрия мокрых помещений: длина завода, ручной контур и пересечение помещений (ADR-0072).

Чистый Python, без Shapely. Ручной контур хранится в нормализованных координатах; площадь и длины
считаются теми же функциями, что обмер, и переводятся в мм масштабом подтверждённого кадра вида.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from app.contracts.cad_waterproofing import (
    CadWetManualEdge,
    MmLine,
    WallsRoom,
    WallsRoomOpenEdge,
    WallsRoomOpening,
)
from app.errors import DomainError, ErrorCode
from app.services.cad_finishes import FinishFrame
from app.services.cad_roof_geometry import Point, Ring, norm_to_mm
from app.services.geometry.transform import (
    NormalizedPoint,
    PageGeometryValue,
    polygon_area_pdf_points2,
    polyline_length_pdf_points,
)
from app.services.geometry.validity import validate_polygon

# Проёмы длиннее периметра на величину округления - это ноль, а не ошибка данных.
LENGTH_ROUNDING_MM: Final = 1.0
SCANLINES: Final = 256


def _length_left(boundary_mm: float, gaps_mm: float) -> float | None:
    """Граница без проёмов; отрицательная - данные противоречат себе, длина не определена."""
    left = boundary_mm - gaps_mm
    return None if left < -LENGTH_ROUNDING_MM else max(left, 0.0)


def upstand_length_mm(room: WallsRoom) -> float | None:
    """Завод идёт по стенам и по отверстиям (колонны, короба); под дверью, в проёме и по открытой
    границе его нет."""
    gaps = sum(opening.width_mm for opening in room.openings)
    gaps += sum(edge.length_mm for edge in room.open_edges)
    return _length_left(room.perimeter_mm + room.holes_perimeter_mm, gaps)


@dataclass(frozen=True, slots=True)
class ManualMeasure:
    """Ручной контур в мм вида."""

    shell: list[Point]
    area_mm2: float
    perimeter_mm: float
    upstand_length_mm: float | None
    openings: list[WallsRoomOpening]
    open_edges: list[WallsRoomOpenEdge]


def check_contour(contour: Sequence[Sequence[float]]) -> None:
    """Самопересечение и вырожденный контур - отказ: молча чинить чужую геометрию нельзя."""
    issue = validate_polygon(contour)
    if issue is not None:
        raise DomainError(ErrorCode.GEOMETRY_INVALID, issue.message, issue=issue.as_payload())


def measure_contour(
    contour: Sequence[Sequence[float]], edges: Sequence[CadWetManualEdge], frame: FinishFrame
) -> ManualMeasure:
    page = PageGeometryValue(frame.page_width_pt, frame.page_height_pt)
    points = [NormalizedPoint(point[0], point[1]) for point in contour]
    scale = frame.mm_per_pdf_point
    shell = [norm_to_mm(point, frame) for point in points]
    openings: list[WallsRoomOpening] = []
    open_edges: list[WallsRoomOpenEdge] = []
    for edge in edges:
        after = (edge.index + 1) % len(points)
        length = polyline_length_pdf_points([points[edge.index], points[after]], page) * scale
        line: MmLine = (shell[edge.index], shell[after])
        if edge.kind == "door":
            openings.append(WallsRoomOpening(kind="door", width_mm=length, line=line))
        else:
            open_edges.append(WallsRoomOpenEdge(line=line, length_mm=length))
    perimeter = polyline_length_pdf_points([*points, points[0]], page) * scale
    gaps = sum(item.width_mm for item in openings) + sum(item.length_mm for item in open_edges)
    return ManualMeasure(
        shell=shell,
        area_mm2=polygon_area_pdf_points2(points, page) * scale * scale,
        perimeter_mm=perimeter,
        upstand_length_mm=_length_left(perimeter, gaps),
        openings=openings,
        open_edges=open_edges,
    )


def _spans(rings: Sequence[Ring], y: float) -> list[tuple[float, float]]:
    """Отрезки горизонтали внутри контура с отверстиями (чётно-нечётное правило)."""
    crossings = sorted(
        a[0] + (y - a[1]) / (b[1] - a[1]) * (b[0] - a[0])
        for ring in rings
        for a, b in zip(ring, [*ring[1:], ring[0]], strict=True)
        if (a[1] > y) != (b[1] > y)
    )
    return list(zip(crossings[::2], crossings[1::2], strict=False))


def _bounds(ring: Ring) -> tuple[float, float, float, float]:
    xs, ys = [point[0] for point in ring], [point[1] for point in ring]
    return min(xs), min(ys), max(xs), max(ys)


def _net_area(rings: Sequence[Ring]) -> float:
    areas = [
        abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, [*ring[1:], ring[0]], strict=True)))
        / 2
        for ring in rings
    ]
    return areas[0] - sum(areas[1:])


def overlap_share(first: Sequence[Ring], second: Sequence[Ring]) -> float:
    """Доля пересечения от меньшего из контуров. Единицы любые, лишь бы у обоих одни."""
    smaller = min(_net_area(first), _net_area(second))
    return overlap_mm2(first, second) / smaller if smaller > 0 else 0.0


def overlap_mm2(first: Sequence[Ring], second: Sequence[Ring]) -> float:
    """Площадь пересечения двух контуров (первое кольцо - внешнее, остальные - отверстия).

    Считается по горизонталям: нужна, чтобы отличить «то же место» от соседнего, а не для итога.
    """
    a, b = _bounds(first[0]), _bounds(second[0])
    low, high = max(a[1], b[1]), min(a[3], b[3])
    if high <= low or min(a[2], b[2]) <= max(a[0], b[0]):
        return 0.0
    step = (high - low) / SCANLINES
    length = 0.0
    for line in range(SCANLINES):
        y = low + (line + 0.5) * step
        others = _spans(second, y)
        for left, right in _spans(first, y):
            length += sum(max(0.0, min(right, r) - max(left, x)) for x, r in others)
    return length * step
