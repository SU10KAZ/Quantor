"""Исходный контур в системе видимой страницы. Масштаб IFC здесь не нужен."""

import math

from shapely import Polygon
from shapely.affinity import affine_transform


def outline(tag, page, rotation, size, tolerance=0.12):
    view, eid, part = tag.split(":")
    if view.split(".")[0] != str(page["page"]):
        raise ValueError("Чужая страница")
    entries = [r for r in page["elements"] if r["id"] == eid]
    if len(entries) != 1:
        return None
    rings = entries[0].get("polygons_pt") or []
    if not part.isdigit() or not 1 <= int(part) <= len(rings):
        return None
    outer, *holes = rings[int(part) - 1]
    a, b, c, d, e, f = rotation
    w, h = size
    if (
        not all(math.isfinite(x) for x in [a, b, c, d, e, f, w, h])
        or min(w, h) <= 0
        or a * d - b * c != 1
    ):
        raise ValueError("Некорректная рамка")
    geometry = affine_transform(Polygon(outer, holes), [a, c, b, d, e, f])
    if geometry.is_empty:
        return None
    x, y, r, t = geometry.bounds
    if x < -0.1 or y < -0.1 or r > w + 0.1 or t > h + 0.1:
        raise ValueError("Контур вышел за пределы листа")
    simple = geometry.simplify(tolerance, preserve_topology=True)
    if simple.geom_type != "Polygon" or len(simple.interiors) != len(holes):
        simple = geometry
    return {
        "rings": [
            [[round(i, 3), round(j, 3)] for i, j in ring.coords]
            for ring in [simple.exterior, *simple.interiors]
        ],
        "bounds": [x, y, r, t],
        "raw_valid": geometry.is_valid,
    }
