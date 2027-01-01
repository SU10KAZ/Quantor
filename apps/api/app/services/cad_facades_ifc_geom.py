"""Привязка и вырезы фасада в плоскости (u, z), в мм на сетке STEP."""

from __future__ import annotations

import math
from collections.abc import Iterator, Sequence
from dataclasses import replace
from itertools import pairwise
from typing import Self

from pydantic import BaseModel, ConfigDict, model_validator

from app.contracts.cad_facades_v2 import FacadeElementV2
from app.services import model_ifc as ifc
from app.services.cad_underground_geometry import Cut, cut_off_rings
from app.services.model_ifc import ModelSolid, Point, Ring


class Segment(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)
    edge_id: str
    start_mm: Point
    end_mm: Point
    normal: Point
    c0_mm: float
    c1_mm: float
    z_bottom_mm: int
    z_top_mm: int | None
    a: float
    b: float

    @property
    def direction(self) -> complex:
        return (complex(*self.end_mm) - complex(*self.start_mm)) / (self.c1_mm - self.c0_mm)

    @property
    def sign(self) -> int:
        return 1 if abs(-1j * self.direction - complex(*self.normal)) < 1e-6 else -1

    @model_validator(mode="after")
    def check_frame(self) -> Self:
        normal = complex(*self.normal)
        if (
            self.c1_mm <= self.c0_mm
            or not self.a
            or not math.isclose(abs(normal), 1.0)
            or not math.isclose(abs(-1j * self.direction * self.sign - normal), 0, abs_tol=1e-6)
        ):
            raise ValueError("Неверная длина или нормаль грани фасада")
        return self


def rect(x: float, y: float, right: float, top: float) -> Ring:
    return ((x, y), (right, y), (right, top), (x, top))


def bounds(ring: Ring) -> tuple[float, float, float, float]:
    xs, ys = zip(*ring, strict=True)
    return min(xs), min(ys), max(xs), max(ys)


def _levels(e: FacadeElementV2) -> tuple[float | None, float | None]:
    lo, hi = e.z_bottom_mm, e.z_top_mm
    if e.height_mm is not None and e.height_mm > 0:
        if hi is None and lo is not None:
            hi = lo + e.height_mm
        if lo is None and hi is not None:
            lo = hi - e.height_mm
    return lo, hi


def _span(e: FacadeElementV2, s: Segment) -> tuple[float | None, float | None]:
    if e.polygon:
        x, _, right, _ = bounds(e.polygon)
    elif e.bbox:
        x, _, right, _ = e.bbox
    else:
        return e.u0_mm, e.u1_mm
    return s.a * x + s.b, s.a * right + s.b


def profile(e: FacadeElementV2, s: Segment) -> Ring:
    lo, hi = _levels(e)
    x, right = _span(e, s)
    if lo is None or hi is None or hi <= lo or x is None or right is None or x == right:
        return ()
    if e.polygon:
        _, low, _, high = bounds(e.polygon)
        if low == high or len(e.polygon) < 3:
            return ()
        return [
            (s.a * u + s.b, round(hi - (y - low) * (hi - lo) / (high - low), 3))
            for u, y in e.polygon
        ]
    return rect(x, lo, right, hi)


def cutouts(
    shell: Ring, openings: Sequence[FacadeElementV2], segment: Segment
) -> tuple[list[Ring], bool]:
    """Неизвестный размер безопасен лишь при доказанном отсутствии пересечения."""
    x, z, right, top = bounds(shell)
    holes: list[Ring] = []
    complete = True
    for opening in openings:
        a, c = _span(opening, segment)
        b, d = _levels(opening)
        if (
            (a is not None and c is not None and (max(a, c) <= x or min(a, c) >= right))
            or (d is not None and d <= z)
            or (b is not None and b >= top)
        ):
            continue
        if opening.status == "candidate" or not (hole := profile(opening, segment)):
            complete = False
        elif hole not in holes:
            holes.append(hole)
    return holes, complete


def strips(low: float, high: float, bands: Sequence[Point]) -> Iterator[tuple[float, float, bool]]:
    prev = low
    for a, b in sorted(bands):
        if not prev < low + a < low + b < high:
            raise ValueError("Неверные границы сетки витража")
        yield prev, low + a, False
        yield low + a, low + b, True
        prev = low + b
    yield prev, high, False


class FacadeGeometryError(Exception):
    """Код отказа для одного элемента, до записи его геометрии."""


def _subtract(solid: ModelSolid) -> ModelSolid:
    # Касания и пересечения недопустимы для InnerCurves. Последовательно
    # вычитаем прямоугольники, используя точность и порог 1 мм² из prepare_solid.
    outer = ifc.prepare_solid(replace(solid, holes=()), 0)
    pieces = [outer.profiles[0][0]]
    for hole in solid.holes:
        opening = ifc._usable(hole)
        if opening is None:
            raise FacadeGeometryError("facade_opening_degenerate")
        box = rect(*bounds(opening.points))
        if len(opening.points) != 4 or set(box) != set(opening.points):
            raise FacadeGeometryError("facade_nonrectangular_cut")
        cuts = [Cut(a, b, 1) for a, b in pairwise([*box, box[0]])]
        # Не дробим удалённые части продолжениями сторон очередного выреза.
        x, z, right, top = bounds(box)
        remaining: list[Ring] = []
        for ring in pieces:
            a, b, c, d = bounds(ring)
            if c <= x or a >= right or d <= z or b >= top:
                remaining.append(ring)
                continue
            for part in cut_off_rings(ring, cuts):
                if (usable := ifc._usable(part)) is not None:
                    remaining.append(usable.points)
        pieces = remaining
        if not pieces:
            raise FacadeGeometryError("facade_no_remaining_area")
    rest = [(part, ()) for part in pieces[1:]]
    return replace(solid, shell=pieces[0], holes=(), extra_profiles=rest)


type Prepared = tuple[ModelSolid, ifc._SolidGeometry]


def prepare(solid: ModelSolid) -> Prepared:
    """Исходный профиль для GrossArea и проверенные тела для STEP и чистых количеств."""
    try:
        try:
            return solid, ifc.prepare_solid(solid, 0)
        except ValueError:
            if not solid.holes:
                raise
            return solid, ifc.prepare_solid(_subtract(solid), 0)
    except ValueError as error:
        raise FacadeGeometryError("facade_invalid_geometry") from error
