"""Independent visual-pt vector hypotheses for review. No CAD construction input."""

from __future__ import annotations

from dataclasses import dataclass
from itertools import pairwise
from math import dist

import pymupdf
import shapely as geo
from shapely.geometry import LineString, Polygon, box

from .zones_kr13 import XY
from .zones_kr13_boundaries import quarter_arc


@dataclass(frozen=True)
class Bar:
    axis: int  # 0 along x, 1 along y
    lo: float
    hi: float
    at: float

    @property
    def length(self) -> float:
        return self.hi - self.lo

    def line(self) -> LineString:
        if self.axis:
            return LineString([(self.at, self.lo), (self.at, self.hi)])
        return LineString([(self.lo, self.at), (self.hi, self.at)])


@dataclass(frozen=True)
class Strokes:
    heavy: tuple[Bar, ...]
    light: tuple[Bar, ...]
    arcs: tuple[tuple[XY, ...], ...]


@dataclass(frozen=True)
class Local:
    walls: tuple[Polygon, ...]
    glass: tuple[Polygon, ...]
    doors: tuple[Polygon, ...]


def strokes(page: pymupdf.Page, scale: float) -> Strokes:
    if page.rotation:
        raise ValueError("unregistered PDF rotation")
    heavy: set[Bar] = set()
    light: set[Bar] = set()
    arcs = []
    for path in page.get_cdrawings():
        if path["type"] not in ("s", "fs") or max(path.get("color") or (1,)) > 0.25:
            continue
        items = path["items"]
        if (
            len(items) >= 5
            and all(i[0] == "l" for i in items)
            and all(dist(a[2], b[1]) < 0.05 for a, b in pairwise(items))
        ):
            pts = [i[1] for i in items] + [items[-1][2]]
            if quarter_arc(pts, scale):
                arcs.append(tuple(pts))
                continue
        for item in items:
            if item[0] != "l":
                continue
            a, b = item[1:3]
            axis = int(abs(a[0] - b[0]) < 0.02)
            if abs(a[1 - axis] - b[1 - axis]) > 0.02:
                continue
            lo, hi = sorted((a[axis], b[axis]))
            if (hi - lo) * scale < 10:
                continue
            bar = Bar(axis, lo, hi, (a[1 - axis] + b[1 - axis]) / 2)
            (heavy if path["width"] >= 0.4 else light).add(bar)
    return Strokes(
        tuple(sorted(heavy, key=repr)), tuple(sorted(light, key=repr)), tuple(arcs)
    )


def band(axis: int, a: float, b: float, c: float, d: float) -> Polygon:
    return box(c, a, d, b) if axis else box(a, c, b, d)


def faces(data: Strokes, scale: float) -> tuple[Polygon, ...]:
    """Closed heavy linework, thin in plan, with substantial opposing long edges."""
    if not data.heavy:
        return ()
    grid = 1 / scale
    network = geo.union_all([b.line() for b in data.heavy], grid_size=grid)
    cells = geo.get_parts(geo.polygonize(geo.get_parts(network)))
    result = []
    for cell in cells:
        if (
            cell.interiors
            or cell.area * scale**2 < 65 * 250
            or cell.length * scale < 600
        ):
            continue
        if not cell.buffer(-225 / scale).is_empty:
            continue
        edges = []
        for a, b in pairwise(cell.exterior.coords):
            axis = int(abs(a[0] - b[0]) < grid / 2)
            lo, hi = sorted((a[axis], b[axis]))
            edges.append(Bar(axis, lo, hi, a[1 - axis]))
        if any(
            a.axis == b.axis
            and 65 <= abs(a.at - b.at) * scale <= 400
            and (min(a.hi, b.hi) - max(a.lo, b.lo)) * scale >= 250
            for i, a in enumerate(edges)
            for b in edges[:i]
        ):
            result.append(cell)
    return tuple(result)


def door_bands(data: Strokes, scale: float) -> tuple[Polygon, ...]:
    """Two capped wall ends and the leaf rails at one hinge. Arc is never a barrier."""
    openings = []
    for pts in data.arcs:
        if not quarter_arc(list(pts), scale):
            continue
        options = set()
        for p, q in [(pts[0], pts[-1]), (pts[-1], pts[0])]:
            for axis in (0, 1):
                # p at strike, q at end of open leaf.
                u, v = p[axis], q[axis]
                y, z = p[1 - axis], q[1 - axis]
                sign = 1 if z > y else -1
                rails = {
                    round(b.at * scale)
                    for b in data.heavy
                    if b.axis != axis
                    and abs(b.at - v) * scale <= 55
                    and b.lo >= min(y, z) - 1 / scale
                    and b.hi <= max(y, z) + 1 / scale
                    and b.length > 0.65 * abs(z - y)
                }
                if len(rails) < 2 or not 25 <= max(rails) - min(rails) <= 65:
                    continue
                left, right = sorted((u, v))
                ends = [
                    b
                    for b in data.heavy
                    if b.axis != axis
                    and 65 <= b.length * scale <= 400
                    and abs((b.hi if sign > 0 else b.lo) - y) * scale < 3
                ]

                # A jamb must terminate two parallel wall lines, not just a symbol.
                def supported(j: Bar, side: int) -> bool:
                    return all(
                        any(
                            b.axis != j.axis
                            and abs(b.at - k) * scale < 3
                            and abs((b.hi if side < 0 else b.lo) - j.at) * scale < 3
                            and b.length * scale >= 200
                            for b in data.heavy
                        )
                        for k in (j.lo, j.hi)
                    )

                for a in ends:
                    if not 0 <= (left - a.at) * scale <= 130 or not supported(a, -1):
                        continue
                    for b in ends:
                        if (
                            0 <= (b.at - right) * scale <= 130
                            and abs(a.length - b.length) * scale < 3
                            and supported(b, 1)
                        ):
                            options.add(band(axis, a.at, b.at, a.lo, a.hi))
        if len(options) == 1:
            openings.append(options.pop())
    return tuple(dict.fromkeys(openings))


def glazing(
    data: Strokes, walls: tuple[Polygon, ...], scale: float
) -> tuple[Polygon, ...]:
    """Sash double rail, two transverse frame pairs and contact with opaque returns."""
    solid = geo.union_all(walls)
    result = []
    for rail in data.light:
        if not 600 <= rail.length * scale <= 4000:
            continue
        if not any(
            other.axis == rail.axis
            and abs(rail.lo - other.lo) * scale < 3
            and abs(rail.hi - other.hi) * scale < 3
            and 20 <= abs(other.at - rail.at) * scale <= 75
            for other in data.light
        ):
            continue
        frames = [
            b
            for b in data.heavy
            if b.axis != rail.axis
            and 100 <= b.length * scale <= 400
            and min(abs(rail.at - b.lo), abs(rail.at - b.hi)) * scale <= 3
        ]
        options = set()
        for a in frames:
            if not 0 <= (rail.lo - a.at) * scale <= 10:
                continue
            for b in frames:
                if (
                    not 0 <= (b.at - rail.hi) * scale <= 10
                    or max(abs(a.lo - b.lo), abs(a.hi - b.hi)) * scale > 3
                ):
                    continue

                # Both posts must have an outer stroke adjacent to a wall return.
                def post(j: Bar, side: int) -> list[float]:
                    return [
                        k.at
                        for k in data.heavy
                        if k.axis == j.axis
                        and 25 <= (k.at - j.at) * scale * side <= 100
                        and k.lo <= j.lo + 3 / scale
                        and k.hi >= j.hi - 3 / scale
                        and not solid.is_empty
                        and k.line().distance(solid) * scale <= 2
                    ]

                for l in post(a, -1):
                    for r in post(b, 1):
                        options.add(band(rail.axis, l, r, a.lo, a.hi))
        if len(options) == 1:
            result.append(options.pop())
    return tuple(dict.fromkeys(result))


def recover(data: Strokes, scale: float) -> Local:
    if not 0 < scale < float("inf"):
        raise ValueError("unverified scale")
    walls = faces(data, scale)
    glass = glazing(data, walls, scale)
    doors = door_bands(data, scale)
    # Do not use a disconnected heavy rectangle (furniture, schedule, border).
    # Connectivity is a filter only: no buffered geometry is returned.
    tree = geo.STRtree(walls)
    active: set[int] = set()
    todo = list(glass + doors)
    while todo:
        p = todo.pop()
        for i in tree.query(p, predicate="dwithin", distance=2 / scale):
            if i not in active:
                active.add(int(i))
                todo.append(walls[i])
    return Local(tuple(walls[i] for i in sorted(active)), glass, doors)
