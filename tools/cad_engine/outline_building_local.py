"""Автономная проверка XY в общей системе мм. Связей по высоте не создаёт."""

import math
from dataclasses import dataclass

from shapely import MultiPolygon, Polygon
from shapely.geometry.base import BaseGeometry


@dataclass(frozen=True)
class Material:
    outer_mm2: float
    holes_mm2: float
    net_mm2: float


def _parts(shape: BaseGeometry) -> tuple[Polygon, ...]:
    if not isinstance(shape, Polygon | MultiPolygon) or not shape.is_valid or shape.has_z:
        raise ValueError("invalid_xy")
    parts = (shape,) if isinstance(shape, Polygon) else tuple(shape.geoms)
    if not parts or not all(0 < part.area < math.inf for part in parts):
        raise ValueError("empty_material")
    return parts


def material(
    plate: Polygon,
    holes: tuple[Polygon, ...],
    notches: tuple[Polygon, ...],
) -> Material:
    """Сверить аннотации с материалом. Внешний контур уже содержит выемки."""
    _parts(plate)
    outer = Polygon(plate.exterior)
    rings = [Polygon(ring) for ring in plate.interiors]
    removed = math.fsum(ring.area for ring in rings)
    for hole in holes:
        _parts(hole)
        matches = [i for i, ring in enumerate(rings) if ring.equals(hole)]
        if len(matches) != 1:
            raise ValueError("unmatched_hole")
        rings.pop(matches[0])
    if rings:
        raise ValueError("missing_hole")
    for i, notch in enumerate(notches):
        _parts(notch)
        if (
            outer.distance(notch) != 0
            or outer.intersection(notch).area > 1e-8 * notch.area
            or any(notch.equals(other) for other in notches[:i])
        ):
            raise ValueError("unmatched_notch")
    if not math.isclose(outer.area - removed, plate.area, rel_tol=1e-8):
        raise ValueError("area_mismatch")
    return Material(outer.area, removed, plate.area)


@dataclass(frozen=True)
class Projection:
    exact: bool
    positive: bool
    within_edge: bool
    intersection_mm2: float
    outside_mm2: float
    margin_mm: float


def project(foot: BaseGeometry, plate: BaseGeometry) -> Projection:
    """Каждая часть обязана пересечь материал по площади до проверки края."""
    feet = _parts(foot)
    _parts(plate)
    contacts = [part.intersection(plate).area for part in feet]
    positive = all(area > 0 for area in contacts)
    exact = positive and plate.covers(foot)
    # Как в cad_floor_contact: PostGIS ST_Buffer(..., 0.025 м), 8 сегментов на квадрант.
    edge = positive and (exact or plate.buffer(25, quad_segs=8).covers(foot))
    return Projection(
        exact,
        positive,
        edge,
        math.fsum(contacts),
        foot.difference(plate).area,
        foot.distance(plate.boundary) if exact else 0.0,
    )
