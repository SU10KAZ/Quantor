"""Доля контура в координатах PDF, поддержанная параллельными штрихами."""

from itertools import pairwise
from math import hypot, isfinite

from shapely import LineString, Polygon, STRtree, box


def strokes(drawings):
    """Только явные отрезки, без домысливания кривых и заливок."""
    for drawing in drawings:
        if drawing.get("type") not in ("s", "fs") or not drawing.get(
            "stroke_opacity", 1
        ):
            continue
        for op in drawing["items"]:
            if op[0] == "l":
                yield LineString([tuple(op[1]), tuple(op[2])])
            if op[0] == "re":
                x, y, u, v = op[1]
                pts = [(x, y), (x, v), (u, v), (u, y), (x, y)]
                for a, b in pairwise(pts):
                    yield LineString([a, b])


def _segment(a, b, tree, tol):
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = hypot(dx, dy)
    if not length:
        return 0, 0
    intervals = []
    bounds = box(
        min(a[0], b[0]) - tol,
        min(a[1], b[1]) - tol,
        max(a[0], b[0]) + tol,
        max(a[1], b[1]) + tol,
    )
    for i in tree.query(bounds):
        s, t = tree.geometries[i].coords
        vx, vy = t[0] - s[0], t[1] - s[1]
        # Отклонение направления не более 0,01 рад.
        if abs(dx * vy - dy * vx) > 0.01 * length * hypot(vx, vy):
            continue
        if any(
            abs((p[0] - a[0]) * dy - (p[1] - a[1]) * dx) > tol * length for p in (s, t)
        ):
            continue
        lo, hi = sorted(
            ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length for p in (s, t)
        )
        if hi > 0 and lo < length:
            intervals.append((max(0.0, lo), min(length, hi)))
    done = covered = 0.0
    for lo, hi in sorted(intervals):
        covered += max(0.0, hi - max(lo, done))
        done = max(done, hi)
    return length, min(length, covered)


def coverage(parts, lines, tol_pt=0.1):
    """Совпадение с линиями чертежа не устанавливает их инженерный смысл."""
    if not parts or not isfinite(tol_pt) or tol_pt <= 0:
        raise ValueError("invalid_edge_input")
    tree = STRtree(list(lines))
    rings = []
    for part in parts:
        for index, ring in enumerate(part):
            poly = Polygon(ring)
            if poly.is_empty or not poly.is_valid or poly.area <= 0:
                raise ValueError("bad_ring")
            points = list(poly.exterior.coords)
            segments = [_segment(a, b, tree, tol_pt) for a, b in pairwise(points)]
            length = sum(v for v, _ in segments)
            supported = sum(v for _, v in segments)
            gaps = [
                {"a": a, "b": b, "uncovered_pt": n - m}
                for a, b, (n, m) in zip(points[:-1], points[1:], segments, strict=True)
                if n - m > 1e-5
            ]
            rings.append(
                {
                    "outer": index == 0,
                    "length_pt": length,
                    "supported_pt": supported,
                    "gaps": gaps,
                }
            )
    if not rings:
        raise ValueError("empty")
    return {"rings": rings, "tol_pt": tol_pt, "accepted": False}
