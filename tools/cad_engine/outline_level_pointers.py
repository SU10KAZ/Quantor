"""Offline local section pointer hypotheses, never a surface assignment."""

from collections import defaultdict
from dataclasses import dataclass
from math import isfinite
from typing import NamedTuple

Point = tuple[float, float]
Box = tuple[float, float, float, float]
Scope = tuple[str, int, str, str]  # PDF digest, page, view, local area


class Segment(NamedTuple):
    address: str
    a: Point
    b: Point
    width: float
    fill: str = ""

    @property
    def horizontal(self) -> bool:
        return self.a[1] == self.b[1] and self.a[0] != self.b[0]

    @property
    def span(self) -> tuple[float, float]:
        return min(self.a[0], self.b[0]), max(self.a[0], self.b[0])


class Mark(NamedTuple):
    address: str
    box: Box


class Face(NamedTuple):
    body: str
    role: str
    edge: str
    outline: str


@dataclass(frozen=True)
class Trace:
    scope: Scope
    label: Mark
    path: tuple[str, ...]
    pointer_hold: str
    face_hold: str
    faces: tuple[Face, ...]
    visibility_hold: str


def _overlap(a: Segment, b: Segment) -> float:
    return min(a.span[1], b.span[1]) - max(a.span[0], b.span[0])


def _profile(edges: list[Segment]) -> dict[str, str]:
    """Single flat top and continuous monotone soffit, optionally with one downstep bay."""
    if len(edges) not in (4, 8):
        return {}
    horizontal = [s for s in edges if s.horizontal]
    if len(horizontal) != len(edges) // 2:
        return {}
    vertical = [s for s in edges if s.a[0] == s.b[0] and s.a != s.b]
    top = min(horizontal, key=lambda s: s.a[1])
    lower = sorted((s for s in horizontal if s != top), key=lambda s: s.span)
    if len(vertical) != len(horizontal) or any(s.a[1] <= top.a[1] for s in lower):
        return {}
    # Each break is a real vertical edge. No snapping, bridging or inferred closure.
    x, y = top.span[0], top.a[1]
    joins = []
    for edge in lower:
        if edge.span[0] != x:
            return {}
        joins.append({(x, y), (x, edge.a[1])})
        x, y = edge.span[1], edge.a[1]
    joins.append({(x, y), (x, top.a[1])})
    if x != top.span[1] or any(j not in [{s.a, s.b} for s in vertical] for j in joins):
        return {}
    roles = {top.address: "top", lower[0].address: "local_bottom"}
    if len(lower) == 3:
        a, b, c = lower
        if not a.a[1] == c.a[1] < b.a[1]:
            return {}
        roles.update({a.address: "regular", b.address: "thickening", c.address: "regular"})
    return roles


def _aligned(mark: Mark, shelf: Segment) -> bool:
    x, y, r, b = mark.box
    h = b - y
    left, right = shelf.span
    return (
        shelf.horizontal
        and left <= x < r <= right
        and right - left <= 2 * (r - x)
        and 0.3 * h <= abs(shelf.a[1] - (b + y) / 2) <= h
    )


def trace(
    scope: Scope,
    region: Box,
    label: Mark,
    marks: tuple[Mark, ...],
    segments: tuple[Segment, ...],
    *,
    visibility: str = "unknown",
) -> Trace:
    """Displayed coordinates (page rotation applied once); never filter competitors by ROI."""
    path: list[str] = []
    visible = "" if visibility == "clear" else "visibility:" + visibility

    def stop(reason: str) -> Trace:
        return Trace(scope, label, tuple(sorted(path)), reason, "face:not_reached", (), visible)

    if len(segments) > 20000 or len(marks) > 4096:
        return stop("input:budget")
    if (
        not all(scope)
        or not all(map(isfinite, region))
        or any(not all(map(isfinite, (*s.a, *s.b, s.width))) for s in segments)
        or any(not all(map(isfinite, m.box)) for m in marks)
        or len({s.address for s in segments}) != len(segments)
    ):
        return stop("input:invalid")
    left, up, right, down = region

    def inside(p: Point) -> bool:
        return left < p[0] < right and up < p[1] < down

    if marks.count(label) != 1 or not inside(label.box[:2]) or not inside(label.box[2:]):
        return stop("label:missing_repeated_or_clipped")
    lines = [s for s in segments if not s.fill and s.width > 0 and s.a != s.b]
    shelves = [s for s in lines if _aligned(label, s)]
    path.extend(s.address for s in shelves)
    if len(shelves) != 1:
        return stop("shelf:multiple" if shelves else "shelf:missing")
    shelf = shelves[0]
    if sum(_aligned(m, shelf) for m in marks) != 1:
        return stop("label:competing")
    stems = [
        (s, b)
        for s in lines
        if s.a[0] == s.b[0]
        for a, b in ((s.a, s.b), (s.b, s.a))
        if a in (shelf.a, shelf.b)
    ]
    path.extend(s.address for s, _ in stems)
    if len(stems) != 1:
        return stop("stem:multiple" if stems else "stem:missing")
    stem, tip = stems[0]
    x, y = tip
    dy = shelf.a[1] - y
    wings = [
        (s, b)
        for s in lines
        for a, b in ((s.a, s.b), (s.b, s.a))
        if a == tip and 0 < (b[1] - y) / dy < 1 and b[0] != x
    ]
    path.extend(s.address for s, _ in wings)
    if len(wings) != 2:
        return stop("tip:multiple" if len(wings) > 2 else "tip:incomplete")
    (_, p), (_, q) = wings
    if (
        (p[0] - x) * (q[0] - x) >= 0
        or abs(p[1] - q[1]) > 0.15 * abs(p[1] - y)
        or abs(p[0] + q[0] - 2 * x) > 0.15 * abs(p[0] - x)
        or any(not 0.75 <= abs((u - x) / (v - y)) <= 1.25 for u, v in (p, q))
    ):
        return stop("tip:shape")
    if not all(inside(a) for a in (shelf.a, shelf.b, tip, p, q)):
        return stop("tip:clipped")
    for s in lines:
        if s in (shelf, stem):
            continue
        for u, v in (s.a, s.b):
            if (v == shelf.a[1] and shelf.span[0] <= u <= shelf.span[1]) or (
                u == x and 0 < (v - y) / dy < 1
            ):
                return stop("stem:branch")
    # The short transverse stroke is independent of the heavy contour.
    row = [s for s in lines if s.horizontal and s.a[1] == y]
    bars = [s for s in row if s.width == stem.width and s.span[0] < x < s.span[1]]
    path.extend(s.address for s in bars)
    if not bars:
        return stop("line:missing")
    hold = "" if len(bars) == 1 else "line:multiple"
    if len(row) > 128:
        return stop("line:budget")
    # A centered crossbar plus a possible extension starting *at* the apex.
    # Do not chain arbitrary collinear overlaps (e.g. dimension ticks).
    if any(abs(sum(b.span) - 2 * x) > 0.1 * (b.span[1] - b.span[0]) for b in bars):
        hold = "line:off_center"
    connected = set(bars)
    extensions = [s for s in row if s.width == stem.width and s not in connected]
    cursor = tip
    direction = 0.0
    while True:
        following = [
            (s, b)
            for s in extensions
            for a, b in ((s.a, s.b), (s.b, s.a))
            if a == cursor and s not in connected
        ]
        if not following:
            break
        if len(following) != 1:
            return stop("line:branch")
        part, end = following[0]
        if direction * (end[0] - cursor[0]) < 0:
            return stop("line:reversal")
        direction = end[0] - cursor[0]
        cursor = end
        connected.add(part)
    if any(s not in connected and any(_overlap(s, b) > 0 for b in connected) for s in extensions):
        hold = "line:overlap"
    path.extend(s.address for s in connected if s not in bars)
    if any(not inside(a) for s in connected for a in (s.a, s.b)):
        hold = "line:clipped"
    bodies: dict[str, list[Segment]] = defaultdict(list)
    for s in segments:
        if s.fill:
            bodies[s.fill].append(s)
    contours = [
        s for s in row if s.width >= 2 * stem.width and any(_overlap(s, b) > 0 for b in connected)
    ]
    if len(contours) * len(segments) > 200000:
        return stop("face:budget")
    faces = []
    clipped = False
    for body, edges in bodies.items():
        roles = _profile(edges)
        for edge in edges:
            if edge.address not in roles or edge.a[1] != y:
                continue
            for contour in contours:
                if _overlap(edge, contour) <= 0 or not any(
                    _overlap(edge, b) > 0 for b in connected
                ):
                    continue
                faces.append(Face(body, roles[edge.address], edge.address, contour.address))
                clipped |= any(not inside(a) for s in (*edges, contour) for a in (s.a, s.b))
    reason = "" if len(faces) == len(contours) == 1 else "face:ambiguous"
    if not faces:
        reason = "face:no_supported_contact"
    if clipped:
        reason = "face:clipped"
    return Trace(scope, label, tuple(sorted(path)), hold, reason, tuple(sorted(faces)), visible)


def pair_hold(top: Trace, bottom: Trace) -> str:
    """Geometry only; visibility and pre-existing holds remain independent vetoes."""
    if top.scope != bottom.scope:
        return "pair:scope"
    for side, result in (("top", top), ("bottom", bottom)):
        if result.pointer_hold or result.face_hold:
            return side + ":" + (result.pointer_hold or result.face_hold)
    if top.label.address == bottom.label.address or set(top.path).intersection(bottom.path):
        return "pair:shared"
    a, b = top.faces[0], bottom.faces[0]
    if a.body != b.body:
        return "pair:foreign_body"
    if a.role != "top" or b.role not in ("regular", "local_bottom"):
        return "pair:wrong_face"
    return ""
