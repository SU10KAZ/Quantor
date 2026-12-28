"""Cross-check registered profiles in mm. Never infer approval from plan views."""

from math import hypot, isfinite

from shapely import Polygon
from shapely.affinity import translate


def classify(lower, upper, following, *, residual_mm):
    out = {
        "accepted": False,
        "mode": "unknown",
        "match": None,
        "delta_mm": None,
        "evidence": {},
    }

    def valid(p):
        return isinstance(p, Polygon) and p.is_valid and not p.is_empty and p.area > 0

    if (
        not isfinite(residual_mm)
        or not 0 <= residual_mm <= 5
        or not all(valid(p) for p in (lower, upper, *following.values()))
    ):
        return out
    tol = 2 + 2 * residual_mm

    def shift(a, b):
        return b.centroid.x - a.centroid.x, b.centroid.y - a.centroid.y

    def close(a, b):
        return a.hausdorff_distance(b) <= tol and a.symmetric_difference(
            b
        ).area <= tol * min(a.length, b.length)

    x, y = shift(lower, upper)
    d = hypot(x, y)
    out["delta_mm"] = [x, y]
    if d <= 4 * tol or not close(translate(lower, x, y), upper):
        return out
    next_p = translate(upper, x, y)
    hull = lower.union(next_p).convex_hull
    hits = [k for k, p in sorted(following.items()) if p.intersection(hull).area > 0]
    out["evidence"]["hits"] = hits
    if len(hits) != 1:
        if hits:
            out["mode"] = "ambiguous"
        return out
    k = hits[0]
    p = following[k]
    u, v = shift(upper, p)
    along = (x * u + y * v) / d
    cross = abs(x * v - y * u) / d
    out["evidence"].update(
        next_mm=[u, v], cross_mm=cross, ratio=along / d, tolerance_mm=tol
    )
    for mode, candidate in [
        ("return", lower),
        ("persistent", upper),
        ("progressive", next_p),
    ]:
        if close(candidate, p):
            return dict(out, match=k, mode=mode)
    if 2 * tol < along < d - tol and cross <= tol and close(translate(upper, u, v), p):
        return dict(out, match=k, mode="continued")
    return out
