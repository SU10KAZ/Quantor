"""Offline review only: corroborate an unbound row on two co-registered floors."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from math import dist, isclose, isfinite

from shapely.geometry import Point, Polygon

XY = tuple[float, float]
Mark = tuple[str, XY]


@dataclass(frozen=True)
class Row:
    key: str
    name: str
    area: float | None


@dataclass(frozen=True)
class Zone:
    row: Row
    poly: Polygon  # visual PDF points
    apartment: str | None
    source: str = "unknown"
    status: str = "ok"


@dataclass(frozen=True)
class Sheet:
    revision: str
    page: int
    size: XY
    mm_pt: float
    leaders: tuple[Mark, ...]
    circles: tuple[Mark, ...]
    explicit: tuple[Mark, ...]
    mop: tuple[Mark, ...]
    zones: tuple[Zone, ...]
    missing: tuple[Row, ...]


@dataclass(frozen=True)
class Proposal:
    key: str
    center: XY
    outline: Polygon
    witnesses: tuple[tuple[int, str], ...]
    min_iou: float


def area_issue(sheet: Sheet, row: Row, poly: Polygon, mop: bool) -> str | None:
    if not row.area or not isfinite(row.area) or row.area <= 0:
        return "missing_area"
    if not isfinite(sheet.mm_pt) or sheet.mm_pt <= 0:
        return "invalid_scale"
    ratio = poly.area * (sheet.mm_pt / 1000) ** 2 / row.area
    wet = any(s in row.name.casefold() for s in ("с/у", "сануз", "ванн", "туалет"))
    if not 0.5 <= ratio <= 1.5:
        return "failed_area"
    if abs(ratio - 1) > (0.15 if wet or mop else 0.10) + 1e-9:
        return "review_area"
    return None


def hits(poly: Polygon, marks: tuple[Mark, ...]) -> list[Mark]:
    return [m for m in marks if poly.covers(Point(m[1]))]


def overlap(a: Polygon, b: Polygon) -> float:
    return float(a.intersection(b).area / min(a.area, b.area))


def audit(s: Sheet) -> list[set[str]]:
    flags: list[set[str]] = [set() for _ in s.zones]
    counts = Counter(k for z in s.zones for k in z.row.key.split("+"))
    counts.update(r.key for r in s.missing)
    for i, z in enumerate(s.zones):
        issues = flags[i]
        p = z.poly
        keys = z.row.key.split("+")
        if z.source != "auto":
            issues.add("protected")
        if z.status != "ok":
            issues.add("upstream_" + z.status)
        if len(keys) != 1:
            issues.add("merged")
        if any(counts[k] > 1 for k in keys):
            issues.add("duplicate_row")
        if (
            not p.is_valid
            or p.is_empty
            or not all(
                0 <= x <= s.size[0] and 0 <= y <= s.size[1]
                for x, y in p.exterior.coords
            )
        ):
            issues.add("invalid_geometry")
            continue
        if issue := area_issue(s, z.row, p, z.apartment is None):
            issues.add(issue)
        for j in range(i):
            other = s.zones[j].poly
            if "invalid_geometry" in flags[j] or not p.intersects(other):
                continue
            if overlap(p, other) > 0.01:
                reason = "duplicate_outline" if p.equals(other) else "overlap"
                issues.add(reason)
                flags[j].add(reason)
        digits = hits(p, s.circles)
        labels = hits(p, s.explicit)
        public = hits(p, s.mop)
        if any(
            p.boundary.distance(Point(pt)) <= 0.5 for _, pt in digits + labels + public
        ):
            issues.add("boundary")
        if z.apartment is None:
            if digits or labels:
                issues.add("foreign")
            if [m for m, _ in public] != keys:
                issues.add("mop_conflict")
        else:
            if any(k.partition("/")[0] != z.apartment or "/" not in k for k in keys):
                issues.add("owner_conflict")
            expected = Counter(k.rpartition("/")[2] for k in keys)
            actual = Counter(n for n, _ in digits)
            if (
                public
                or actual - expected
                or Counter(k for k, _ in labels) - Counter(keys)
            ):
                issues.add("foreign")
            if not labels and expected - actual:
                issues.add("missing_anchor")
            if labels and (digits or Counter(k for k, _ in labels) != Counter(keys)):
                issues.add("ambiguous_anchor")
    return flags


def leader(s: Sheet, apt: str) -> XY | None:
    pts = [pt for name, pt in s.leaders if name == apt]
    if len(pts) != 1 or sum(dist(pts[0], pt) <= 1 for _, pt in s.leaders) != 1:
        return None
    return pts[0]


def propose(s: Sheet, peers: list[Sheet]) -> tuple[list[Proposal], dict[str, str]]:
    """No registration by proximity, no cascading inference, no greedy tie breaking."""
    rejected: dict[str, str] = {}
    pending: list[Proposal] = []
    current = audit(s)
    if any("protected" in f or "invalid_geometry" in f for f in current):
        return [], {r.key: "sheet_locked" for r in s.missing}
    counts = Counter(k for z in s.zones for k in z.row.key.split("+"))
    counts.update(r.key for r in s.missing)
    if not s.missing:
        return [], {}
    sources = [
        (p, audit(p))
        for p in peers
        if p.page != s.page
        and p.revision == s.revision
        and s.revision
        and p.size == s.size
        and isclose(p.mm_pt, s.mm_pt, rel_tol=0.001)
    ]
    for r in s.missing:
        apt, _, digit = r.key.partition("/")
        anchor = leader(s, apt)
        if counts[r.key] != 1 or not digit.isdigit() or not r.name.strip():
            rejected[r.key] = "ambiguous_row"
            continue
        if anchor is None:
            rejected[r.key] = "no_unique_leader"
            continue
        votes: list[tuple[int, Zone, XY]] = []
        for peer, flags in sources:
            owners = [k for k, pt in peer.leaders if dist(pt, anchor) <= 1]
            if len(owners) != 1 or leader(peer, owners[0]) is None:
                continue
            for z, reasons in zip(peer.zones, flags, strict=True):
                if reasons or z.row != Row(owners[0] + "/" + digit, r.name, r.area):
                    continue
                inside = hits(z.poly, s.circles)
                if len(inside) != 1 or inside[0][0] != digit:
                    continue
                pt = inside[0][1]
                if (
                    area_issue(s, r, z.poly, False)
                    or z.poly.boundary.distance(Point(pt)) <= 1
                    or hits(z.poly, s.explicit + s.mop)
                    or any(
                        overlap(z.poly, old.poly) > 0.01 or old.poly.covers(Point(pt))
                        for old in s.zones
                    )
                ):
                    continue
                votes.append((peer.page, z, pt))
        if len({v[0] for v in votes}) < 2:
            rejected[r.key] = "insufficient_witnesses"
            continue
        votes.sort(key=lambda v: v[0])
        iou = min(
            a.poly.intersection(b.poly).area / a.poly.union(b.poly).area
            for i, (_, a, _) in enumerate(votes)
            for _, b, _ in votes[:i]
        )
        if iou < 0.90 or len({pt for _, _, pt in votes}) != 1:
            rejected[r.key] = "witness_conflict"
            continue
        pending.append(
            Proposal(
                r.key,
                votes[0][2],
                votes[0][1].poly,
                tuple((i, z.row.key) for i, z, _ in votes),
                iou,
            )
        )
    for a in pending:
        if any(
            b is not a
            and (a.center == b.center or overlap(a.outline, b.outline) > 0.01)
            for b in pending
        ):
            rejected[a.key] = "competing_rows"
    return [a for a in pending if a.key not in rejected], rejected
