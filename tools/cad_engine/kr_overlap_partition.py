"""Разделение пересечений горизонтальных экструзий на непересекающиеся части, всё в мм.

Владельца общей области не назначает: в части перечислены все исходные тела, которые её занимают.
"""

from itertools import combinations, pairwise
from math import fsum, isfinite

import shapely
from shapely.errors import GEOSException

# Допустимый сдвиг границы от округления узлов, мм. Умножается на длину контуров слоя.
_EDGE_SHIFT = 1e-5


def partition(rows, shapes):
    """Делит одну группу тел на части с полным списком владельцев. Входные данные не меняет.

    При отказе объёмы равны None, а parts пуст: неизвестный объём не выдаётся за ноль.
    """
    code, bodies = _read(rows, shapes)
    if code:
        return _failed(code)
    try:
        parts = _split(bodies)
    except GEOSException:
        return _failed("geometry_failed")
    if parts is None:
        return _failed("partition_mismatch")
    volumes = [part["shape"].area * (part["z1"] - part["z0"]) for part in parts]
    excess = fsum(
        volume * (len(part["gids"]) - 1)
        for part, volume in zip(parts, volumes, strict=True)
    )
    return {
        "accepted": False,
        "code": "partitioned"
        if any(len(part["gids"]) > 1 for part in parts)
        else "no_overlap",
        "gross_mm3": fsum(shape.area * (z1 - z0) for _, z0, z1, shape in bodies),
        "union_mm3": fsum(volumes),
        "excess_mm3": excess,
        "parts": parts,
    }


def _failed(code):
    return {
        "accepted": False,
        "code": code,
        "gross_mm3": None,
        "union_mm3": None,
        "excess_mm3": None,
        "parts": [],
    }


def _read(rows, shapes):
    """Код отказа или тела (gid, z0, z1, контур) в порядке gid."""
    if not rows:
        return "empty_rows", []
    bodies = {}
    for row in rows:
        if not isinstance(row, dict):
            return "invalid_row", []
        gid, z0, z1 = row.get("gid"), row.get("z0"), row.get("z1")
        if not isinstance(gid, str) or not gid or not isinstance(row.get("kind"), str):
            return "invalid_row", []
        if type(z0) is not int or type(z1) is not int or z0 >= z1:
            return "invalid_height", []
        if gid in bodies:
            return "duplicate_gid", []
        if gid not in shapes:
            return "missing_shape", []
        shape = shapes[gid]
        if not _polygonal(shape):
            return "invalid_shape", []
        bodies[gid] = (gid, z0, z1, shapely.force_2d(shape))
    return None, [bodies[gid] for gid in sorted(bodies)]


def _polygonal(shape):
    return (
        isinstance(shape, shapely.Polygon | shapely.MultiPolygon)
        and not shape.is_empty
        and shape.is_valid
        and isfinite(shape.area)
        and shape.area > 0
    )


def _split(bodies):
    """Части по слоям между соседними отметками. None — слой не сошёлся с исходными телами."""
    crossing = {
        (a[0], b[0])
        for a, b in combinations(bodies, 2)
        if max(a[1], b[1]) < min(a[2], b[2])
        and shapely.relate_pattern(a[3], b[3], "T********")
    }
    parts = []
    previous = {}
    for low, high in pairwise(sorted({z for _, z0, z1, _ in bodies for z in (z0, z1)})):
        active = {
            gid: shape for gid, z0, z1, shape in bodies if z0 <= low and z1 >= high
        }
        shared = {
            gid
            for pair in crossing
            if pair[0] in active and pair[1] in active
            for gid in pair
        }
        # Тело без общего объёма в этом слое сохраняет исходный контур, касание его не дробит.
        cells = {(gid,): shape for gid, shape in active.items() if gid not in shared}
        if shared:
            slab = {gid: shape for gid, shape in active.items() if gid in shared}
            found = _cells(slab)
            if not _matches(slab, found):
                return None
            cells.update(found)
        current = {}
        for gids, shape in sorted(cells.items()):
            part = previous.get(gids)
            if part is not None and part["shape"].equals(shape):
                part["z1"] = high
            else:
                part = {"gids": list(gids), "z0": low, "z1": high, "shape": shape}
                parts.append(part)
            current[gids] = part
        previous = current
    return sorted(parts, key=lambda part: (part["z0"], part["z1"], part["gids"]))


def _cells(slab):
    """Грани общей сетки контуров, собранные по набору владельцев.

    Сетка одна на слой, поэтому граница соседних частей общая, без щелей и нахлёстов.
    """
    lines = shapely.union_all([shape.boundary for shape in slab.values()])
    faces = shapely.get_parts(shapely.polygonize(shapely.get_parts(lines)))
    points = shapely.point_on_surface(faces)
    xs, ys = shapely.get_x(points), shapely.get_y(points)
    inside = {gid: shapely.contains_xy(shape, xs, ys) for gid, shape in slab.items()}
    found = {}
    for index, face in enumerate(faces):
        gids = tuple(gid for gid, hits in inside.items() if hits[index])
        if gids:
            found.setdefault(gids, []).append(face)
    merged = {gids: shapely.union_all(items) for gids, items in found.items()}
    # Грань, выродившаяся в линию, объёма не несёт. Потерю площади поймает сверка слоя.
    return {gids: shape for gids, shape in merged.items() if shape.area > 0}


def _matches(slab, cells):
    """Площадь объединения и площадь каждого тела должны сохраниться."""
    if not all(_polygonal(shape) for shape in cells.values()):
        return False
    limit = _EDGE_SHIFT * fsum(shape.length for shape in slab.values())
    union = shapely.union_all(list(slab.values())).area
    if abs(union - fsum(shape.area for shape in cells.values())) > limit:
        return False
    return all(
        abs(shape.area - fsum(cell.area for gids, cell in cells.items() if gid in gids))
        <= limit
        for gid, shape in slab.items()
    )
