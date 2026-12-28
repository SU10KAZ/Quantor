"""Примыкание балки к существующим телам черновика. Все координаты в мм."""

from math import isclose

from kr_ifc_audit_contacts import Prism
from shapely import GeometryCollection, Polygon, union_all
from shapely.geometry.base import BaseGeometry

# Seat.ring округляет до мм. Как у участков плит, оба ограничения обязательны.
_EDGE_MM = 1.0
_LOSS = 0.001


def check_volume(actual: float, expected: float) -> None:
    if not isclose(actual, expected, rel_tol=0.001, abs_tol=0.0005):
        raise ValueError("volume_mismatch")


def _profile(raw: Polygon, clipped: BaseGeometry) -> Polygon:
    """Проверяем то, что останется в IFC после записи с тремя знаками."""
    if isinstance(clipped, GeometryCollection):
        # При касании к площади могут добавиться изолированные отрезки и точки.
        parts = [g for g in clipped.geoms if g.area > 0]
        if len(parts) == 1:
            clipped = parts[0]
    if not isinstance(clipped, Polygon) or clipped.is_empty:
        raise ValueError("split_profile")

    def ring(coords):
        return [(round(x, 3), round(y, 3)) for x, y in coords]

    result = Polygon(
        ring(clipped.exterior.coords), [ring(h.coords) for h in clipped.interiors]
    )
    if (
        not result.is_valid
        or result.area < 1
        or any(Polygon(h).area < 1 for h in result.interiors)
        or not raw.covers(result)
    ):
        raise ValueError("profile_precision")
    # Узкий разрез или новая дырка могут укладываться в допуск площади.
    if len(raw.interiors) != len(result.interiors) or any(
        not any(h.equals(other) for other in result.interiors) for h in raw.interiors
    ):
        raise ValueError("changed_holes")
    if not raw.equals(result) and (
        raw.area - result.area > _LOSS * raw.area
        or not raw.exterior.buffer(_EDGE_MM).covers(raw.difference(result))
        or not result.buffer(_EDGE_MM).covers(raw)
    ):
        raise ValueError("profile_loss")
    return result


def fit(
    raw: Polygon,
    host: Prism,
    near: list[Prism],
    lo: int,
    volume: float,
    row: dict[str, object],
) -> tuple[Polygon, list[int]]:
    """Обрезать по низу одной плиты и по боковым граням проверенных вертикалей."""
    hi = host.bottom
    depth = hi - lo
    original = raw.area * depth / 1e9
    row.update(raw_m3=original, shape_m3=original, trimmed_mm2=0.0)
    check_volume(original, volume)
    supported = raw if host.polygon.covers(raw) else raw.intersection(host.polygon)
    host_loss = raw.area - supported.area
    row.update(
        host_trim_mm2=host_loss,
        trimmed_mm2=host_loss,
        shape_m3=supported.area * depth / 1e9,
    )
    if host_loss > _LOSS * raw.area:
        raise ValueError("host_incomplete")

    sides = [p for p in near if p.bottom < hi and p.top > lo]
    cuts = []
    for p in sides:
        if not p.polygon.relate_pattern(supported, "2********"):
            continue
        # Частичная врезка по высоте не описывается одной призмой.
        if p.slab or not p.usable or p.bottom > lo or p.top < hi:
            raise ValueError("body_clash")
        cuts.append(p.polygon)
    clipped = supported.difference(union_all(cuts)) if cuts else supported
    row.update(
        body_trim_mm2=supported.area - clipped.area,
        trimmed_mm2=raw.area - clipped.area,
        shape_m3=clipped.area * depth / 1e9,
    )
    if supported.area - clipped.area > _LOSS * raw.area:
        raise ValueError("body_clash")
    shape = _profile(raw, clipped)
    actual = shape.area * depth / 1e9
    row.update(shape_m3=actual, trimmed_mm2=raw.area - shape.area)
    check_volume(actual, volume)
    if not host.polygon.covers(shape):
        raise ValueError("host_incomplete")
    if any(p.polygon.relate_pattern(shape, "2********") for p in sides):
        raise ValueError("body_clash")

    # Снизу учитываем площадь, сбоку — общую грань. Одна точка не даёт контакта.
    contacts = [
        p.index
        for p in near
        if not p.slab
        and p.usable
        and (
            (p.top == lo and p.polygon.relate_pattern(shape, "2********"))
            or (
                p.bottom < hi
                and p.top > lo
                and p.polygon.relate_pattern(shape, "****1****")
            )
        )
    ]
    return shape, contacts
