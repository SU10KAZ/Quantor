"""Offline PDF leader hypotheses. Coordinates are unrotated PyMuPDF points.

Only the returned straight strokes are proposed for inspection. No raster,
material, ring or text is modified. Path addresses refer to get_cdrawings().
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import combinations
from typing import Literal, NotRequired, Protocol, TypedDict

Point = tuple[float, float]
Bounds = tuple[float, float, float, float]
Kind = Literal["arrow", "arrow_shelf", "elbow", "circle_box"]
JOIN = 0.35
MAX_ITEMS = 100_000
MAX_LABELS = 16_384
MAX_CHECKS = 4_000_000


class _Span(TypedDict):
    text: str
    alpha: NotRequired[int]
    char_flags: NotRequired[int]


class _TextLine(TypedDict):
    spans: list[_Span]
    dir: Point
    bbox: Bounds


class _Block(TypedDict):
    number: int
    lines: NotRequired[list[_TextLine]]


class _Text(TypedDict):
    blocks: list[_Block]


_Item = (
    tuple[Literal["l"], Point, Point]
    | tuple[Literal["c"], Point, Point, Point, Point]
    | tuple[Literal["re"], Bounds, int]
    | tuple[Literal["qu"], object]
)


class _Drawing(TypedDict):
    seqno: int
    type: str
    items: list[_Item]
    rect: Bounds
    width: float
    stroke_opacity: float
    dashes: str


class VectorPage(Protocol):
    """Read-only subset of PyMuPDF Page; no document writer or raster access."""

    def get_text(self, option: Literal["dict"], /, *, flags: int) -> _Text: ...

    def get_cdrawings(self) -> list[_Drawing]: ...


@dataclass(frozen=True)
class Stroke:
    seqno: int
    item: int
    start_pt: Point
    end_pt: Point
    width_pt: float

    def other(self, p: Point) -> Point:
        return self.end_pt if math.dist(p, self.start_pt) <= JOIN else self.start_pt


@dataclass(frozen=True)
class Label:
    block: int
    line: int
    text: str
    bounds_pt: Bounds
    direction: Point


@dataclass(frozen=True)
class Leader:
    kind: Kind
    tip_pt: Point
    stem: Stroke
    shelf: Stroke | None
    wings: tuple[Stroke, ...]
    label: Label
    # Supporting circle and frame, never proposed as removable strokes.
    support_seqnos: tuple[int, ...] = ()
    support_bounds_pt: tuple[Bounds, ...] = ()

    @property
    def strokes(self) -> tuple[Stroke, ...]:
        return (self.stem, *(() if self.shelf is None else (self.shelf,)), *self.wings)


@dataclass(frozen=True)
class Hold:
    reason: str
    tip_pt: Point
    stem: Stroke
    labels: tuple[Label, ...]


@dataclass(frozen=True)
class Survey:
    candidates: tuple[Leader, ...]
    holds: tuple[Hold, ...]


def _unit(a: Point, b: Point) -> Point:
    length = math.dist(a, b)
    return (b[0] - a[0]) / length, (b[1] - a[1]) / length


def _project(u: Point, a: Point, b: Point) -> float:
    return (b[0] - a[0]) * u[0] + (b[1] - a[1]) * u[1]


def _box(raw: Bounds) -> Bounds:
    x, y, u, v = raw
    if not all(map(math.isfinite, raw)) or x >= u or y >= v:
        raise ValueError("invalid_leader_bounds")
    return x, y, u, v


def _inside(p: Point, rect: Bounds) -> bool:
    return rect[0] <= p[0] <= rect[2] and rect[1] <= p[1] <= rect[3]


def _center(r: Bounds) -> Point:
    return (r[0] + r[2]) / 2, (r[1] + r[3]) / 2


def _labels(page: VectorPage) -> list[Label]:
    result: list[Label] = []
    for block in page.get_text("dict", flags=0)["blocks"]:
        for i, line in enumerate(block.get("lines", [])):
            spans = line["spans"]
            if not spans or any(
                s.get("alpha", 255) == 0 or not s.get("char_flags", 16) & 24
                for s in spans
            ):
                continue
            text = "".join(s["text"] for s in spans).strip()
            if not any(c.isalnum() for c in text) or len(text) > 256:
                continue
            dx, dy = line["dir"]
            if not 0.99 <= math.hypot(dx, dy) <= 1.01:
                continue
            result.append(Label(block["number"], i, text, _box(line["bbox"]), (dx, dy)))
            if len(result) > MAX_LABELS:
                raise ValueError("leader_label_budget")
    return result


def _dimension_or_slope(text: str) -> bool:
    """Keep ambiguous sizes, radii and grades out of the callout list."""
    compact = "".join(text.casefold().split())
    return (
        any(c in compact for c in "%‰°")
        or re.fullmatch(r"[\d.,+−:/-]+", compact) is not None
        or re.fullmatch(
            r"(?:[ø⌀∅фrр]|(?:i|уклон)=?)?[+−-]?\d+(?:[.,]\d+)?"
            r"(?:[xх×*:/]\d+(?:[.,]\d+)?)*(?:mm|мм|cm|см|m|м)?",
            compact,
        )
        is not None
    )


def _aligned(label: Label, a: Point, b: Point, *, at_end: bool) -> bool:
    """A shelf under the label, or a short extension ending at the label."""
    u = _unit(a, b)
    dx, dy = label.direction
    if abs(u[0] * dy - u[1] * dx) > 0.035:
        return False
    x, y, r, s = label.bounds_pt
    # Use only cardinal text: an oblique axis-aligned bbox overstates label height.
    if min(abs(dx), abs(dy)) > 0.035:
        return False
    length, height = (r - x, s - y) if abs(dx) > abs(dy) else (s - y, r - x)
    center = _center(label.bounds_pt)
    along = _project(u, a, center)
    across = abs(_project((-u[1], u[0]), a, center))
    span = math.dist(a, b)
    if at_end:
        gap = along - length / 2 - span
        return -JOIN <= gap <= height * 0.55 and across <= height * 0.45
    return (
        0.35 * height <= across <= 1.25 * height
        and along - length / 2 >= -0.3 * height
        and along + length / 2 <= span + 0.3 * height
    )


def _arrow(tip: Point, end: Point, a: Stroke, b: Stroke) -> bool:
    u = _unit(tip, end)
    v = -u[1], u[0]
    left, right = a.other(tip), b.other(tip)
    p, q = _project(u, tip, left), _project(u, tip, right)
    h, k = _project(v, tip, left), _project(v, tip, right)
    return (
        1 <= min(p, q) <= max(p, q) <= min(16, 0.65 * math.dist(tip, end))
        and abs(p - q) <= 0.2 * max(p, q)
        and h * k < 0
        and 0.12 <= abs(h) / p <= 0.8
        and abs(h + k) <= 0.25 * max(abs(h), abs(k))
    )


def _round_path(path: _Drawing) -> bool:
    """A closed curve around a common centre, not just a square bounding box."""
    items = path["items"]
    x, y, r, s = path["rect"]
    if not (4 <= len(items) <= 8 and r - x >= 1 and abs(r - x - (s - y)) <= JOIN):
        return False
    if sum(item[0] == "c" for item in items) < 4:
        return False
    edges = [(i[1], i[-1]) for i in items if i[0] == "l" or i[0] == "c"]
    center = _center(path["rect"])
    return len(edges) == len(items) and all(
        math.dist(edges[i - 1][1], a) <= JOIN
        and abs(math.dist(a, center) - (r - x) / 2) <= JOIN
        for i, (a, _) in enumerate(edges)
    )


class _Page:
    def __init__(self, page: VectorPage) -> None:
        self.labels = _labels(page)
        self.remaining = MAX_CHECKS
        self.lines: list[Stroke] = []
        self.nodes: dict[tuple[int, int], list[Stroke]] = defaultdict(list)
        self.circles: list[tuple[int, Bounds]] = []
        self.bubbles: list[Bounds] = []
        self.frames: list[tuple[int, Bounds]] = []
        count = 0
        for path in page.get_cdrawings():
            items = path["items"]
            count += len(items)
            if count > MAX_ITEMS:
                raise ValueError("leader_path_budget")
            if (
                path["type"] != "s"
                or not 0 < path["width"] <= 1.5
                or path["stroke_opacity"] <= 0
                or not re.fullmatch(r"\[\s*\]\s*0(?:\.0+)?", path["dashes"])
            ):
                continue
            seq = path["seqno"]
            if any(item[0] == "c" for item in items):
                if _round_path(path):
                    rect = _box(path["rect"])
                    self.bubbles.append(rect)
                    if rect[2] - rect[0] <= 8:
                        self.circles.append((seq, rect))
                continue
            if len(items) == 1 and items[0][0] == "re":
                self.frames.append((seq, _box(items[0][1])))
                continue
            for i, item in enumerate(items):
                if item[0] != "l":
                    continue
                _, a, b = item
                if math.dist(a, b) <= 2 * JOIN:
                    continue
                stroke = Stroke(seq, i, a, b, path["width"])
                self.lines.append(stroke)
                for x, y in (a, b):
                    self.nodes[math.floor(x), math.floor(y)].append(stroke)

    def charge(self, n: int) -> None:
        self.remaining -= n
        if self.remaining < 0:
            raise ValueError("leader_search_budget")

    def near(self, p: Point) -> list[Stroke]:
        x, y = map(math.floor, p)
        found = []
        for i in range(x - 1, x + 2):
            for j in range(y - 1, y + 2):
                group = self.nodes.get((i, j), [])
                self.charge(len(group))
                for line in group:
                    distances = math.dist(p, line.start_pt), math.dist(p, line.end_pt)
                    if min(distances) <= JOIN:
                        found.append(line)
        return found

    def boxes(self, end: Point) -> list[tuple[Bounds, tuple[int, ...]]]:
        """Recover an actual closed frame whose side midpoint meets the stem."""
        self.charge(len(self.frames) + len(self.lines))
        result: list[tuple[Bounds, tuple[int, ...]]] = []
        for seq, rect in self.frames:
            x, y, r, s = rect
            u, v = _center(rect)
            if any(math.dist(end, p) <= JOIN for p in ((x, v), (r, v), (u, y), (u, s))):
                result.append((rect, (seq,)))
        for side in self.lines:
            a, b = side.start_pt, side.end_pt
            if (
                math.dist(end, _center((*a, *b))) > JOIN
                or min(abs(a[0] - b[0]), abs(a[1] - b[1])) > JOIN
            ):
                continue
            first = [s for s in self.near(a) if s != side]
            last = [s for s in self.near(b) if s != side]
            if len(first) != 1 or len(last) != 1:
                continue
            c, d = first[0].other(a), last[0].other(b)
            axis = _unit(a, b)
            if abs(_project(axis, a, c)) > JOIN or abs(_project(axis, b, d)) > JOIN:
                continue
            if math.dist((c[0] - a[0], c[1] - a[1]), (d[0] - b[0], d[1] - b[1])) > JOIN:
                continue
            for back in self.near(c):
                if math.dist(back.other(c), d) <= JOIN:
                    rect = (
                        min(a[0], d[0]),
                        min(a[1], d[1]),
                        max(a[0], d[0]),
                        max(a[1], d[1]),
                    )
                    sides = side.seqno, first[0].seqno, last[0].seqno, back.seqno
                    result.append((rect, sides))
        return result

    def branched(self, part: Stroke) -> bool:
        """A third path ending in the middle also makes a junction."""
        self.charge(2 * len(self.lines))
        a, b = part.start_pt, part.end_pt
        length = math.dist(a, b)
        u = _unit(a, b)
        v = -u[1], u[0]
        for line in self.lines:
            for p in (line.start_pt, line.end_pt):
                along = _project(u, a, p)
                if JOIN < along < length - JOIN and abs(_project(v, a, p)) <= JOIN:
                    return True
        return False


def survey(page: VectorPage, window_pt: Bounds | None = None) -> Survey:
    """Inspect a page, optionally requiring all evidence inside an unrotated ROI.

    Use a disposable read handle: PyMuPDF temporarily resets nonzero page rotation
    on extraction, which can mark a PDF dirty even after restoring its rotation.
    """
    window = _box(window_pt) if window_pt is not None else None
    data = _Page(page)
    proposals: list[tuple[Leader, bool]] = []
    holds: list[Hold] = []
    for stem in data.lines:
        if math.dist(stem.start_pt, stem.end_pt) < 6:
            continue
        for tip, end in ((stem.start_pt, stem.end_pt), (stem.end_pt, stem.start_pt)):
            head = [s for s in data.near(tip) if s != stem]
            tail = [s for s in data.near(end) if s != stem]
            data.charge(len(head) ** 2 + len(data.circles))
            pair = next(
                ((a, b) for a, b in combinations(head, 2) if _arrow(tip, end, a, b)),
                None,
            )
            circles = [
                (i, r) for i, r in data.circles if math.dist(tip, _center(r)) <= JOIN
            ]
            wings: tuple[Stroke, ...] = ()
            shelf = None
            support: tuple[int, ...] = ()
            bounds: list[Bounds] = []
            kind: Kind
            if circles:
                frames = data.boxes(end)
                if len(circles) != 1 or len(frames) != 1 or head or tail:
                    holds.append(Hold("ambiguous_marker", tip, stem, ()))
                    continue
                frame, sides = frames[0]
                if _inside(tip, frame):
                    continue
                bounds = [circles[0][1], frame]
                support = (circles[0][0], *sides)
                data.charge(len(data.labels))
                labels = [
                    t
                    for t in data.labels
                    if _inside(t.bounds_pt[:2], frame)
                    and _inside(t.bounds_pt[2:], frame)
                ]
                kind = "circle_box"
            else:
                if pair:
                    if len(head) != 2 or len(tail) > 1:
                        holds.append(Hold("branched_path", tip, stem, ()))
                        continue
                    wings = pair
                elif (
                    head
                    or len(tail) != 1
                    or min(abs(tip[0] - end[0]), abs(tip[1] - end[1])) <= JOIN
                ):
                    continue
                if tail:
                    shelf = tail[0]
                    far = shelf.other(end)
                    if math.dist(end, far) < 4 or len(data.near(far)) != 1:
                        if wings:
                            holds.append(Hold("branched_path", tip, stem, ()))
                        continue
                    u, v = _unit(tip, end), _unit(end, far)
                    if abs(u[0] * v[1] - u[1] * v[0]) < 0.2:
                        continue
                    kind = "arrow_shelf" if wings else "elbow"
                    a, b = end, far
                else:
                    kind = "arrow"
                    a, b = tip, end
                data.charge(len(data.labels))
                labels = [
                    t
                    for t in data.labels
                    if _aligned(t, a, b, at_end=False) or _aligned(t, a, b, at_end=True)
                ]
            if len(labels) != 1:
                if labels or kind != "elbow":
                    reason = "ambiguous_text" if labels else "missing_text"
                    holds.append(Hold(reason, tip, stem, tuple(labels)))
                continue
            label = labels[0]
            data.charge(len(data.bubbles))
            if any(_inside(_center(label.bounds_pt), r) for r in data.bubbles):
                holds.append(Hold("axis_bubble", tip, stem, (label,)))
                continue
            # Slope arrows and plain dimension numbers are not material callouts.
            if _dimension_or_slope(label.text):
                holds.append(Hold("numeric_or_slope", tip, stem, (label,)))
                continue
            if data.branched(stem) or (shelf and data.branched(shelf)):
                holds.append(Hold("branched_path", tip, stem, (label,)))
                continue
            candidate = Leader(
                kind, tip, stem, shelf, wings, label, support, tuple(bounds)
            )
            bounds.append(label.bounds_pt)
            points = [p for s in candidate.strokes for p in (s.start_pt, s.end_pt)]
            points.extend(p for rect in bounds for p in (rect[:2], rect[2:]))
            complete = window is None or all(_inside(p, window) for p in points)
            proposals.append((candidate, complete))

    # Cropping must never turn two competing targets into a single assignment.
    labels_used = Counter(c.label for c, _ in proposals)
    labels_used.update(label for hold in holds for label in hold.labels)
    strokes_used = Counter(s for c, _ in proposals for s in c.strokes)
    unique = []
    for c, complete in proposals:
        if labels_used[c.label] > 1 or any(strokes_used[s] > 1 for s in c.strokes):
            holds.append(Hold("ambiguous_target", c.tip_pt, c.stem, (c.label,)))
        elif not complete:
            holds.append(Hold("clipped_evidence", c.tip_pt, c.stem, (c.label,)))
        else:
            unique.append(c)
    if window:
        holds = [h for h in holds if _inside(h.tip_pt, window)]
    return Survey(tuple(unique), tuple(holds))
