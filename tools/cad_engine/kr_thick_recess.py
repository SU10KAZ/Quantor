"""Пониженная плита иной толщины. Геометрия в мм, объём в м³."""

from kr_local_seat import _label
from shapely import Polygon, union_all


def recessed_zone(host, zone, details, lo, hi, feet, heads, crossing):
    if (
        not isinstance(zone, Polygon)
        or not _label(details)
        or not feet
        or not heads
        or not all(
            p.is_valid and not p.is_empty
            for p in (host, zone, *feet, *heads, *crossing)
        )
    ):
        return None
    d = details
    if not (
        d["closed_share"] == 1
        and d["plate_top_mm"] == hi
        and hi - lo == d["plate_mm"]
        and d["mm"] > hi - lo > 0
        and d["top_mm"] < lo
        and host.covers(zone)
    ):
        return None
    if not all(zone.covers(p) for p in [*heads, *feet]):
        return None
    # Сквозная вертикаль остаётся на месте. Строго сохраняем суммарную площадь
    # основания и не переносим участок на другую сторону сквозной стены.
    guard = union_all(crossing)
    for extra in (0.0, 0.1, 0.5):
        cut = zone.difference(
            guard.buffer(extra, join_style="mitre") if extra else guard
        )
        if (
            not isinstance(cut, Polygon)
            or cut.is_empty
            or not cut.is_valid
            or len(cut.interiors) != len(zone.interiors)
            or cut.relate_pattern(guard, "2********")
        ):
            continue
        # Отверстия в маске и исходной плите должны совпасть до переноса.
        if any(
            Polygon(r).intersection(host).area > 0
            or not any(Polygon(r).equals(Polygon(z)) for z in cut.interiors)
            for r in zone.interiors
        ):
            continue
        if not all(cut.covers(p) for p in [*feet, *heads]):
            continue
        rest = host.difference(cut)
        if (
            rest.is_empty
            or not rest.is_valid
            or not rest.union(cut).equals(host)
            or min(cut.minimum_clearance, rest.minimum_clearance) < 0.01
        ):
            continue
        if abs(rest.area + cut.area - host.area) > 0.001:
            continue
        return cut
    return None


def volume_delta(shape, detail):
    return shape.area * (detail["mm"] - detail["plate_mm"]) / 1e9
