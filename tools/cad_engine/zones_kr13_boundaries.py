"""Offline target-only room faces. All coordinates are visual PDF points."""

from __future__ import annotations

import itertools
from dataclasses import dataclass
from math import dist, isfinite
from typing import TypedDict

import shapely as geo
from shapely.geometry import LineString, Point, Polygon
from shapely.geometry.base import BaseGeometry

from .zones_kr13 import XY, Row, Sheet, area_issue, hits, overlap


@dataclass(frozen=True)
class Ink:
    lines: tuple[LineString, ...] = ()
    arcs: tuple[LineString, ...] = ()
    furniture_like: tuple[LineString, ...] = ()
    dimensions: tuple[Point, ...] = ()


@dataclass(frozen=True)
class Plan:
    scale: float
    walls: tuple[Polygon, ...]
    doors: tuple[Polygon, ...]
    gaps: tuple[Polygon, ...]
    unresolved: tuple[Point, ...]
    ink: Ink


def quarter_arc(points: list[XY], scale: float) -> bool:
    """Conservative polyline quarter swing, not a way to close a wall."""
    if len(points) < 6:
        return False
    (x, y), (u, v) = points[0], points[-1]
    radius = (abs(x - u) + abs(y - v)) / 2
    if not 400 <= radius * scale <= 2000:
        return False
    if abs(LineString(points).length / radius - 1.571) > 0.05:
        return False
    return any(
        all(abs(dist(pt, center) - radius) < 0.025 * radius for pt in points)
        for center in [(x, v), (u, y)]
    )


def frame_check(walls: tuple[Polygon, ...], ink: Ink) -> tuple[int, int]:
    """Check independent long wall edges against parallel strokes in the source PDF."""
    tree = geo.STRtree(ink.lines)
    good = total = 0
    axes = set()
    for wall in walls:
        coords = list(wall.exterior.coords)
        for a, b in itertools.pairwise(coords):
            length = dist(a, b)
            if length < 15:
                continue
            total += 1
            mid = LineString([a, b]).centroid
            for idx in tree.query(mid, predicate="dwithin", distance=0.35):
                line = ink.lines[idx]
                c, d = line.coords
                if line.length < 3:
                    continue
                sine = abs(
                    (a[0] - b[0]) * (c[1] - d[1]) - (a[1] - b[1]) * (c[0] - d[0])
                ) / (length * line.length)
                if sine < 0.02:
                    good += 1
                    axes.add(abs(a[0] - b[0]) > abs(a[1] - b[1]))
                    break
    if total < 20 or good < 0.9 * total or len(axes) < 2:
        raise ValueError(f"unverified target frame: {good}/{total}")
    return good, total


def iou(a: Polygon, b: Polygon) -> float:
    return float(a.intersection(b).area / a.union(b).area)


class Target:
    """No peer polygon, table area or original zone is used to build these cells."""

    def __init__(self, plan: Plan) -> None:
        if not isfinite(plan.scale) or plan.scale <= 0:
            raise ValueError("invalid scale")
        for p in (*plan.walls, *plan.doors, *plan.gaps):
            if not p.is_valid or p.is_empty:
                raise ValueError("invalid barrier")
        self.plan = plan
        self.tol = 50 / plan.scale
        self.walls = geo.union_all(plan.walls)
        self.doors = geo.union_all(plan.doors)
        self.gaps = geo.union_all(plan.gaps)
        self.solid = geo.union_all([self.walls, self.doors])
        self.seams = self.solid.buffer(0.15 / plan.scale)
        self.wall_band = (
            self.walls.boundary.buffer(self.tol) if plan.walls else Polygon()
        )
        self.door_band = self.doors.buffer(self.tol)
        self.arc_band = geo.union_all(plan.ink.arcs).buffer(self.tol)
        self.furniture = geo.STRtree(plan.ink.furniture_like)
        self.dims = geo.STRtree(plan.ink.dimensions)
        # Numerical seam cleanup only. Never close an unknown opening with its lintel.
        eps = 5 / plan.scale
        closed = self.solid.buffer(eps, join_style="mitre").buffer(
            -eps, join_style="mitre"
        )
        self.faces: list[Polygon] = []
        for shell in geo.get_parts(closed):
            for ring in shell.interiors:
                free = Polygon(ring).difference(closed)
                for part in geo.get_parts(free):
                    if (
                        isinstance(part, Polygon)
                        and part.is_valid
                        and not part.is_empty
                    ):
                        self.faces.append(part)

    def face(self, pt: XY) -> Polygon | None:
        found = [p for p in self.faces if p.contains(Point(pt))]
        return found[0] if len(found) == 1 else None

    def apertures(self, region: BaseGeometry) -> list[Polygon]:
        return [p for p in self.plan.doors if p.distance(region) <= self.tol]

    def evidence(self, p: Polygon) -> dict[str, float]:
        """Length fractions on the target, not a confidence score."""
        line = p.boundary
        no_wall = line.difference(self.wall_band)
        rest = no_wall.difference(self.door_band)
        furniture = self.furniture.query(rest, predicate="dwithin", distance=self.tol)
        dims = self.dims.query(rest, predicate="dwithin", distance=10)
        return {
            "wall": 1 - no_wall.length / line.length,
            "door": (no_wall.length - rest.length) / line.length,
            "unsupported": rest.length / line.length,
            "arc_like": rest.intersection(self.arc_band).length / line.length,
            "furniture_like_near": len(furniture),
            "dimension_text_near": len(dims),
            "gap_contacts": sum(p.distance(g) <= self.tol for g in self.plan.gaps),
            "unresolved_doors": sum(
                p.distance(q) < 2000 / self.plan.scale for q in self.plan.unresolved
            ),
            "wall_intrusion": p.intersection(self.walls).area / p.area,
        }

    def problems(self, s: Sheet, cell: Polygon, key: str, pt: XY) -> set[str]:
        problems = set()
        circles = hits(cell, s.circles)
        if (
            len(circles) != 1
            or circles[0][0] != key.rpartition("/")[2]
            or dist(circles[0][1], pt) > 1
        ):
            problems.add("ambiguous_mark")
        if hits(cell, s.mop + s.explicit):
            problems.add("foreign_label")
        if any(overlap(cell, z.poly) > 0.01 for z in s.zones):
            problems.add("foreign_zone")
        if any(z.source != "auto" for z in s.zones):
            problems.add("protected")
        if cell.boundary.distance(Point(pt)) <= 1:
            problems.add("boundary_anchor")
        if cell.interiors:
            problems.add("internal_obstacle")
        if not self.apertures(cell.boundary):
            problems.add("no_confirmed_access")
        if any(cell.distance(g) <= self.tol for g in self.plan.gaps):
            problems.add("gap")
        if any(cell.distance(q) < 2000 / self.plan.scale for q in self.plan.unresolved):
            problems.add("unresolved_door")
        if cell.boundary.difference(self.seams).length > 1 / self.plan.scale:
            problems.add("open_seam")
        return problems


@dataclass(frozen=True)
class Witness:
    page: int
    key: str
    poly: Polygon
    target: Target


def same_doors(left: list[Polygon], right: list[Polygon], tol: float) -> bool:
    return len(left) == len(right) and all(
        sum(a.hausdorff_distance(b) <= tol for b in others) == 1
        for items, others in [(left, right), (right, left)]
        for a in items
    )


class Decision(TypedDict):
    reasons: list[str]
    supports: list[dict[str, object]]
    target_only: dict[str, float] | None


def verify(
    target: Target, s: Sheet, row: Row, pt: XY, peers: list[Witness]
) -> tuple[Polygon | None, Decision]:
    """A missing cell cannot be replaced with a peer's outline, even on unanimous votes."""
    cell = target.face(pt)
    reasons = set()
    if len({p.page for p in peers if p.page != s.page}) < 2:
        reasons.add("insufficient_peers")
    if len({p.page for p in peers}) != len(peers) or any(
        p.page == s.page
        or not p.poly.contains(Point(pt))
        or p.key.rpartition("/")[2] != row.key.rpartition("/")[2]
        for p in peers
    ):
        reasons.add("ambiguous_assignment")
    if any(z.source != "auto" for z in s.zones):
        reasons.add("protected")
    if cell is None:
        reasons.add("no_closed_cell")
    else:
        reasons.update(target.problems(s, cell, row.key, pt))
        if issue := area_issue(s, row, cell, False):
            reasons.add(issue)
    comparisons: list[dict[str, object]] = []
    for peer in peers:
        poly = peer.poly
        metrics = target.evidence(poly)
        score = iou(cell, poly) if cell is not None else None
        if score is not None and score < 0.90:
            reasons.add("peer_disagreement")
        region = (
            poly.boundary
            if cell is None
            else geo.union_all([poly.boundary, cell.boundary])
        )
        local = target.apertures(region)
        other = peer.target.apertures(region)
        same = same_doors(local, other, target.tol)
        if not same:
            reasons.add("opening_changed")
        if any(overlap(poly, z.poly) > 0.01 for z in s.zones):
            reasons.add("peer_foreign_zone")
        comparisons.append(
            {
                "page": peer.page,
                "key": peer.key,
                "target_iou": score,
                "same_doors": same,
                "local_lintels": [p.bounds for p in local],
                "peer_lintels": [p.bounds for p in other],
                **metrics,
            }
        )
    return cell, {
        "reasons": sorted(reasons),
        "supports": comparisons,
        "target_only": target.evidence(cell) if cell is not None else None,
    }
