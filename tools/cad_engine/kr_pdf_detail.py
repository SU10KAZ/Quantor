"""Measure plan feature transfer to actual IFC solids, independently of review status."""

from shapely import Polygon, STRtree, union_all
from shapely.errors import GEOSException

THRESHOLD = 0.95
KINDS = {
    "slab": ("floor_slab",),
    "foundation": ("foundation_slab",),
    "column": ("monolith_column",),
    "pillar": ("monolith_pylon",),
    "vertical": ("vertical",),
    "wall": ("monolith_wall",),
    "core": ("core",),
    "beam": ("beam",),
    "stairs": ("stairs",),
    "capital": ("capital",),
}


def similarity(a, b):
    if (
        a is None
        or b is None
        or not a.is_valid
        or not b.is_valid
        or min(a.area, b.area) <= 0
    ):
        return 0.0
    common = a.intersection(b).area
    return common / (a.area + b.area - common)


def parts(shape):
    if shape.geom_type == "Polygon":
        yield shape
    else:
        for s in getattr(shape, "geoms", ()):
            yield from parts(s)


def solid(layers):
    return union_all(
        [p for lo, hi, p in layers if hi > lo and p.area > 0 and p.is_valid]
    )


def compare(kind, rings, transform, layers):
    """One ID per source object, plus one per interior ring on a plate.
    No credit for unmatched objects. Compare outer boundaries independently of voids.
    """
    plate = kind in ("slab", "foundation")
    voids = [r for group in rings for r in group[1:]] if plate else []
    if not layers or not transform or not rings:
        return 0.0, [0.0] * len(voids)

    def poly(r):
        try:
            return Polygon([transform(p) for p in r])
        except (ValueError, GEOSException):
            return Polygon()

    source = [poly(group[0]) for group in rings if group]
    target = solid(layers)
    if (
        not source
        or not all(p.is_valid and p.area > 0 for p in source)
        or target.is_empty
    ):
        return 0.0, [0.0] * len(voids)
    if not plate:
        return similarity(union_all(source), target), []
    shells = [Polygon(p.exterior) for p in parts(target)]
    score = similarity(union_all(source), union_all(shells))
    holes = [Polygon(r) for p in parts(target) for r in p.interiors]
    tree = STRtree(holes)
    used = set()
    result = []
    for ring in voids:
        a = poly(ring)
        val, i = max(
            ((similarity(a, holes[j]), j) for j in tree.query(a) if j not in used),
            default=(0.0, -1),
        )
        if val >= THRESHOLD:
            used.add(i)
        result.append(val)
    return score, result
