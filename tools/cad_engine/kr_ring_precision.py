"""Уточнение координат вырезов до округления. Вход и выход в миллиметрах."""

from math import hypot

from shapely import Polygon
from shapely.geometry.polygon import orient


def restore_rings(slab, originals):
    """Только однозначное восстановление существующей петли. Не добавляет отверстия."""
    if not isinstance(slab, Polygon) or not slab.is_valid or slab.is_empty:
        raise ValueError("bad_slab")
    shell = Polygon(slab.exterior)
    holes = [Polygon(r) for r in slab.interiors]
    options = {}
    reason = {}
    for key, p in originals.items():
        if (
            not isinstance(p, Polygon)
            or not p.is_valid
            or p.is_empty
            or p.interiors
            or p.area < 1
            or p.minimum_clearance < 0.05
        ):
            reason[key] = "degenerate"
            continue
        if not shell.contains_properly(p):
            reason[key] = "edge"
            continue
        # Каждая координата до округления может отличаться не более чем на 0,5 мм.
        rounded = Polygon([(round(x), round(y)) for x, y in p.exterior.coords])
        near = [
            j
            for j, h in enumerate(holes)
            if rounded.is_valid
            and rounded.equals(h)
            and h.hausdorff_distance(p) <= hypot(0.50001, 0.50001)
        ]
        if len(near) != 1:
            reason[key] = "no_unique_match"
            continue
        options.setdefault(near[0], []).append((key, p))
    result = slab
    for j in sorted(options):
        items = options[j]
        if len(items) != 1:
            reason.update({k: "ambiguous" for k, _ in items})
            continue
        key, p = items[0]
        if any(not q.disjoint(p) for k, q in enumerate(holes) if k != j):
            reason[key] = "neighbor"
            continue
        proposed = list(holes)
        proposed[j] = orient(p, sign=-1.0)
        candidate = Polygon(slab.exterior, [h.exterior for h in proposed])
        if not candidate.is_valid:
            reason[key] = "invalid"
            continue
        holes = proposed
        result = candidate
        reason[key] = "ok"
    return result, reason
