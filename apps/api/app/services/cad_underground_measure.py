"""Площадь одной части подземной гидроизоляции (ADR-0073).

Чистые функции: часть, настройки объекта, геометрия и калибровка листа, линии стыка на нём. Площадь
контура и длину участка считает `quantity` (`area.v1`, `length.v1`), здесь они умножаются на
введённые размеры и отметки. Чего-то не хватает - площади нет и названа причина; нуля вместо
неизвестного нет.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from itertools import pairwise
from typing import Final

from app.contracts.cad_underground import CadUndergroundSettings, PartDecision, PartReason
from app.contracts.cad_underground_params import (
    DeckStepParams,
    DoorRow,
    EdgeParams,
    ElevationMark,
    PartKind,
    PartParams,
    ShelfParams,
    SlopeParams,
    StepParams,
    WallParams,
    YardWallParams,
    is_absent,
)
from app.domain import GeometryType, QuantityState
from app.models import Measurement
from app.services import quantity
from app.services.cad_underground_geometry import (
    Cut,
    HeightProfile,
    Interval,
    Mark,
    Point,
    clip_ring,
    cut_off_rings,
    height_profile,
    kept_share,
    mark_gap,
    slope_extra_mm2,
    value_at,
)
from app.services.cad_underground_tracks import Span
from app.services.cad_zones import PageScale
from app.services.geometry.transform import (
    NormalizedPoint,
    PageGeometryValue,
    polygon_area_pdf_points2,
    polyline_length_pdf_points,
)

SheetKey = tuple[uuid.UUID, int]
NO_SCALE: Final = PageScale(None, None)

# Участок не доведён до стыка или перешёл его меньше чем на столько - это неточность обводки.
CUT_ROUNDING_MM: Final = 300.0
LEVEL_ROUNDING_MM: Final = 0.5


@dataclass(frozen=True, slots=True)
class UndergroundPart:
    """Введённое человеком; `calibration_id` - калибровка листа, при которой часть сохранили."""

    id: uuid.UUID
    name: str
    source_note: str
    assumption: bool
    decision: PartDecision | None
    template_id: uuid.UUID | None
    sheet: SheetKey | None
    points: tuple[Point, ...]
    params: PartParams
    calibration_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime

    @property
    def kind(self) -> PartKind:
        return self.params.kind

    @property
    def absent(self) -> bool:
        return is_absent(self.params)


@dataclass(slots=True)
class PartMeasure:
    """Величины части в мм; `spans` - её линия на листе (у плиты - контур без стыка)."""

    reasons: list[PartReason] = field(default_factory=list)
    area_mm2: float | None = None
    length_mm: float | None = None
    height: HeightProfile | None = None
    doors_mm2: float | None = None
    raise_mm2: float | None = None
    rows_mm2: list[float] = field(default_factory=list)
    ground_gap_mm: float | None = None
    cut_mm2: float | None = None
    cut_mm: float | None = None
    spans: list[Span] = field(default_factory=list)
    # Контур плиты по считаемую сторону стыка, мм листа.
    ring: list[Point] = field(default_factory=list)
    # То, что отрезал стык: куски линии и куски контура плиты.
    cut_spans: list[Span] = field(default_factory=list)
    cut_rings: list[list[Point]] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class SheetScale:
    """Лист с калибровкой: нормализованные точки в мм листа."""

    page: PageGeometryValue
    mm_per_pt: float

    @classmethod
    def of(cls, scale: PageScale) -> SheetScale | None:
        if scale.geometry is None or scale.calibration is None:
            return None
        geometry = scale.geometry
        page = PageGeometryValue.from_decimal(geometry.display_width_pt, geometry.display_height_pt)
        return cls(page, float(scale.calibration.mm_per_pt))

    def mm(self, point: Point) -> Point:
        return (
            point[0] * self.page.display_width_pt * self.mm_per_pt,
            point[1] * self.page.display_height_pt * self.mm_per_pt,
        )

    def length(self, p: Point, q: Point) -> float:
        ends = [NormalizedPoint(*p), NormalizedPoint(*q)]
        return polyline_length_pdf_points(ends, self.page) * self.mm_per_pt

    def area(self, ring: Sequence[Point]) -> float:
        if len(ring) < 3:
            return 0.0
        # Пересечение с линией стыка может выйти за край листа на ошибку округления.
        points = [NormalizedPoint(_on_page(x), _on_page(y)) for x, y in ring]
        return polygon_area_pdf_points2(points, self.page) * self.mm_per_pt * self.mm_per_pt


def _on_page(value: float) -> float:
    return min(1.0, max(0.0, value))


_STATE_REASONS: Final[dict[QuantityState, PartReason]] = {
    QuantityState.UNAVAILABLE_NO_GEOMETRY: "geometry_missing",
    QuantityState.UNAVAILABLE_NO_SCALE: "calibration_missing",
    QuantityState.INVALID_GEOMETRY: "geometry_invalid",
}


def _drawn_mm(part: UndergroundPart, scale: PageScale, found: PartMeasure) -> float | None:
    """Площадь контура (мм²) или длина ломаной (мм) целиком, по правилам обмера."""
    measurement = Measurement(
        geometry_type=GeometryType.POLYGON if part.kind == "slab" else GeometryType.POLYLINE,
        points=[[x, y] for x, y in part.points],
        holes=[],
    )
    result = quantity.compute(measurement, geometry=scale.geometry, calibration=scale.calibration)
    if result.canonical_value is None:
        found.reasons.append(_STATE_REASONS[result.state])
        return None
    if scale.calibration is not None and scale.calibration.id != part.calibration_id:
        found.reasons.append("calibration_changed")
    return float(result.canonical_value)


def _spans(
    points: Sequence[Point], sheet: SheetScale, cuts: Sequence[Cut]
) -> tuple[list[Span], list[Span]]:
    """Прямые куски линии по считаемую сторону стыка и за ним; расстояния - от начала линии."""
    kept: list[Span] = []
    beyond: list[Span] = []
    at = 0.0
    for p, q in pairwise(points):
        length = sheet.length(p, q)
        if length > 0:
            a, b = complex(*sheet.mm(p)), complex(*sheet.mm(q))
            share = kept_share(p, q, cuts)
            low, high = share or (1.0, 1.0)
            for start, end, target in ((0.0, low, beyond), (low, high, kept), (high, 1.0, beyond)):
                if end > start:
                    ends = a + (b - a) * start, a + (b - a) * end
                    target.append(Span(at + start * length, at + end * length, *ends))
        at += length
    return kept, beyond


def _slab(
    part: UndergroundPart, area: float, sheet: SheetScale, cuts: Sequence[Cut], found: PartMeasure
) -> None:
    ring = clip_ring(part.points, cuts) if cuts else list(part.points)
    found.spans, _ = _spans([*part.points, part.points[0]], sheet, cuts)
    found.ring = [sheet.mm(point) for point in ring]
    if not cuts:
        found.area_mm2 = area
        return
    found.cut_rings = [
        [sheet.mm(point) for point in piece] for piece in cut_off_rings(part.points, cuts)
    ]
    kept = sheet.area(ring)
    found.cut_mm2 = area - kept
    if kept > 0:
        found.area_mm2 = kept
    else:
        found.reasons.append("outside_joint")


def _slope(params: SlopeParams, found: PartMeasure) -> None:
    if not params.rows:
        found.reasons.append("rows_missing")
        return
    found.rows_mm2 = [slope_extra_mm2(row) for row in params.rows]
    found.area_mm2 = sum(found.rows_mm2)


def _marks(marks: Sequence[ElevationMark]) -> list[Mark]:
    return [Mark(mark.at_mm, mark.elevation_mm) for mark in marks]


def _flat(elevation: float) -> list[Mark]:
    return [Mark(0.0, elevation)]


def to_ground(params: WallParams | YardWallParams) -> bool:
    return isinstance(params, YardWallParams) or params.location == "facade"


def wall_lines(
    params: WallParams | YardWallParams, settings: CadUndergroundSettings, reasons: list[PartReason]
) -> tuple[list[Mark], list[Mark], float] | None:
    """Верх, низ и что прибавить к верху (заведение минус отметка нуля). Чего-то нет - `None`."""
    shift = 0.0
    if isinstance(params, YardWallParams) or params.location == "facade":
        top = _marks(params.ground)
        missing: list[tuple[PartReason, bool]] = [
            ("zero_missing", settings.zero_abs_mm is None),
            ("raise_missing", settings.raise_mm is None),
            ("ground_missing", not top),
        ]
        shift = (settings.raise_mm or 0.0) - (settings.zero_abs_mm or 0.0)
    else:
        top = _marks(params.top)
        missing = [("top_missing", not top)]
    if isinstance(params, YardWallParams):
        bottom = _marks(params.deck)
        missing.append(("bottom_missing", not bottom))
    else:
        level = settings.slab_top_mm if params.bottom_mm is None else params.bottom_mm
        bottom = [] if level is None else _flat(level)
        missing.append(("bottom_missing", level is None))
    lacking = [reason for reason, is_missing in missing if is_missing]
    reasons += lacking
    return None if lacking else (top, bottom, shift)


@dataclass(frozen=True, slots=True)
class Levels:
    """Верх стены (вместе с заведением) и её низ вдоль участка, мм от нуля."""

    top: list[Mark]
    bottom: list[Mark]
    shift: float
    lowest: float
    highest: float

    @classmethod
    def of(cls, params: PartParams, settings: CadUndergroundSettings) -> Levels | None:
        # Где стены нет, уровней нет: такое место спорит с любой стеной на нём.
        if not isinstance(params, WallParams | YardWallParams) or is_absent(params):
            return None
        lines = wall_lines(params, settings, [])
        if lines is None:
            return None
        top, bottom, shift = lines
        lowest = min(mark.elevation_mm for mark in bottom)
        return cls(top, bottom, shift, lowest, max(mark.elevation_mm for mark in top) + shift)

    def top_at(self, at: float) -> float:
        return value_at(self.top, at) + self.shift

    def bottom_at(self, at: float) -> float:
        return value_at(self.bottom, at)


def _doors_mm(
    doors: Sequence[DoorRow], full_mm: float, kept: Sequence[Interval], found: PartMeasure
) -> float | None:
    """Ширина дверей на считаемой части стены. Стык режет стену - нужно место каждой двери: иначе
    она вычлась бы и здесь, и на соседнем листе."""
    length = sum(end - start for start, end in kept)
    is_cut = full_mm - length > CUT_ROUNDING_MM
    width = 0.0
    for door in doors:
        if door.at_mm is None:
            if is_cut:
                found.reasons.append("door_place_missing")
                return None
            width += door.width_mm * door.count
            continue
        near, far = door.at_mm, door.at_mm + door.width_mm
        if far > full_mm + CUT_ROUNDING_MM:
            found.reasons.append("doors_too_wide")
            return None
        width += sum(max(0.0, min(far, end) - max(near, start)) for start, end in kept)
    if width > length:
        found.reasons.append("doors_too_wide")
        return None
    return width


def _wall(
    params: WallParams | YardWallParams,
    settings: CadUndergroundSettings,
    full_mm: float,
    kept: Sequence[Interval],
    found: PartMeasure,
) -> None:
    lines = wall_lines(params, settings, found.reasons)
    if lines is None:
        return
    top, bottom, shift = lines
    found.height = height_profile(top, bottom, shift, kept)
    if found.height.low_mm < 0 or found.height.high_mm <= 0:
        found.reasons.append("height_negative")
        return
    raised = 0.0
    if to_ground(params):
        raised = settings.raise_mm or 0.0
        found.ground_gap_mm = mark_gap(top, kept)
        # Стены в грунте там нет, а заведение посчиталось бы по воздуху - и вычлось у дверей.
        if found.height.low_mm < raised - LEVEL_ROUNDING_MM:
            found.reasons.append("ground_below_bottom")
            return
    doors = 0.0
    if isinstance(params, YardWallParams):
        width = _doors_mm(params.doors, full_mm, kept, found)
        if width is None:
            return
        doors = width
        found.doors_mm2 = doors * raised
    length = sum(end - start for start, end in kept)
    found.raise_mm2 = (length - doors) * raised
    found.area_mm2 = found.height.area_mm2 - doors * raised


def _line(
    part: UndergroundPart,
    settings: CadUndergroundSettings,
    full_mm: float,
    sheet: SheetScale,
    cuts: Sequence[Cut],
    found: PartMeasure,
) -> None:
    found.spans, found.cut_spans = _spans(part.points, sheet, cuts)
    # Без стыка длина - ровно `length.v1`, а не сумма кусков.
    kept = [(span.start, span.end) for span in found.spans] if cuts else [(0.0, full_mm)]
    length = sum(end - start for start, end in kept) if cuts else full_mm
    found.length_mm = length
    if cuts:
        found.cut_mm = full_mm - length
    if length <= 0:
        found.reasons.append("outside_joint")
        return
    if part.absent:
        found.area_mm2 = 0.0
        return
    params = part.params
    if isinstance(params, WallParams | YardWallParams):
        _wall(params, settings, full_mm, kept, found)
        return
    size = _size(params, full_mm)
    if size is None:
        found.reasons.append("size_missing")
        return
    profile = height_profile(size, _flat(0.0), 0.0, kept)
    found.area_mm2 = profile.area_mm2
    if not isinstance(params, ShelfParams):
        found.height = profile


def _size(params: PartParams, full_mm: float) -> list[Mark] | None:
    """Высота или ширина вдоль участка."""
    if isinstance(params, DeckStepParams):
        start, end = params.height_start_mm, params.height_end_mm
        if start is None or end is None:
            return None
        return [Mark(0.0, start), Mark(full_mm, end)]
    value: float | None = None
    if isinstance(params, StepParams | EdgeParams):
        value = params.height_mm
    elif isinstance(params, ShelfParams):
        value = params.width_mm
    return None if value is None else _flat(value)


def measure_part(
    part: UndergroundPart,
    settings: CadUndergroundSettings,
    scale: PageScale = NO_SCALE,
    cuts: Sequence[Cut] = (),
) -> PartMeasure:
    found = PartMeasure()
    if not part.source_note:
        found.reasons.append("source_missing")
    if isinstance(part.params, SlopeParams):
        _slope(part.params, found)
    else:
        drawn = _drawn_mm(part, scale, found)
        sheet = SheetScale.of(scale)
        if drawn is not None and sheet is not None:
            if part.kind == "slab":
                _slab(part, drawn, sheet, cuts, found)
            else:
                _line(part, settings, drawn, sheet, cuts, found)
    # Без источника число проверить нельзя: оно не показывается, как и при нехватке отметок.
    if "source_missing" in found.reasons:
        found.area_mm2 = None
        found.rows_mm2 = []
    return found
