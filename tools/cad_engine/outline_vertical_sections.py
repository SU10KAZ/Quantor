"""Review-only local sections. All coordinates are displayed page points, not raster pixels."""

import math
import re
from collections import Counter
from dataclasses import dataclass
from itertools import combinations
from typing import NamedTuple

_TITLE = re.compile(r"(?:Сечение|Разрез)\s+(\d+\.\d+)\s*[-–—]\s*\1", re.I)
_DEPTH = re.compile(r"h\s*=\s*(\d{2,4})\s*мм", re.I)
_MARK = re.compile(r"[+−-]\d{1,3}[.,]\d{3}")


class Label(NamedTuple):
    text: str
    x: float
    y: float


class Tick(NamedTuple):
    x: float
    y: float
    width: float
    height: float


class Profile(NamedTuple):
    left: float
    right: float
    top: float
    soffit: float
    drop: float
    column_left: float
    column_right: float


class Cut(NamedTuple):
    name: str
    left: Tick
    right: Tick
    caption: Label
    labels: tuple[Label, ...]
    profile: Profile | None


@dataclass(frozen=True)
class Footprint:
    key: str
    left: float
    top: float
    right: float
    bottom: float


@dataclass(frozen=True)
class Review:
    cut: Cut
    trace: str | None
    axis: Label | None
    depth: Label | None
    marks: tuple[Label, ...]
    holds: tuple[str, ...]


def _owner(word: Label, titles: list[Label]) -> Label | None:
    # A row ends at the next caption. Never share a label across two cells.
    possible = [t for t in titles if 20 < word.y - t.y < 260 and abs(word.x - t.x) < 150]
    if not possible:
        return None
    row = max(t.y for t in possible)
    ranked = sorted((abs(t.x - word.x), t) for t in possible if row - t.y < 24)
    if len(ranked) > 1 and ranked[1][0] - ranked[0][0] < 6:
        return None
    return ranked[0][1]


def profiles(strokes: list[Tick]) -> list[Profile]:
    """Closed step on both sides, plus two column sides starting at its underside."""
    horizontal = {s for s in strokes if s.height == 0 and s.width > 8}
    vertical = {s for s in strokes if s.width == 0 and s.height > 3}
    result = []
    for base in horizontal:
        left, right = base.x - base.width / 2, base.x + base.width / 2
        uprights = sorted(
            s.x for s in vertical if left < s.x < right and abs(s.y - s.height / 2 - base.y) < 0.25
        )
        if len(uprights) != 2:
            continue
        shoulders = [
            s
            for s in vertical
            if abs(s.y + s.height / 2 - base.y) < 0.25
            and min(abs(s.x - left), abs(s.x - right)) < 0.25
        ]
        if len(shoulders) != 2:
            continue
        a, b = sorted(shoulders)
        if abs(a.x - left) > 0.25 or abs(b.x - right) > 0.25 or abs(a.height - b.height) > 0.25:
            continue
        soffit = base.y - a.height
        for top in horizontal:
            x0, x1 = top.x - top.width / 2, top.x + top.width / 2
            if not (x0 < left and right < x1 and 3 < soffit - top.y < 40):
                continue
            if all(
                any(
                    abs(s.y - soffit) < 0.25
                    and abs(s.x - s.width / 2 - u) < 0.25
                    and abs(s.x + s.width / 2 - v) < 0.25
                    for s in horizontal
                )
                for u, v in ((x0, left), (right, x1))
            ):
                result.append(Profile(x0, x1, top.y, soffit, base.y, *uprights))
    return sorted(result)


def cuts(
    lines: list[Label], words: list[Label], fills: list[Tick], strokes: list[Tick]
) -> list[Cut]:
    """Horizontal paired bars only. Reprints of the same word aren't another endpoint."""
    titles = [line for line in lines if _TITLE.fullmatch(line.text)]
    names = [match[1] for t in titles if (match := _TITLE.fullmatch(t.text))]
    bars = sorted({b for b in fills if 10 <= b.width <= 24 and 1.5 <= b.height <= 3})
    result: list[Cut] = []
    shapes = profiles(strokes)
    for title, name in zip(titles, names, strict=True):
        if names.count(name) != 1:
            continue
        ends = {w for w in words if w.text == name}
        candidates = [
            (a, b)
            for a, b in combinations(bars, 2)
            if 35 < b.x - a.x < 300
            and abs(a.y - b.y) <= 0.5
            and abs(a.width - b.width) <= 0.5
            and any(
                4 < a.x - start.x < 30
                and 4 < r.x - b.x < 30
                and abs(start.y - r.y) < 2
                and abs(start.y - a.y) < 20
                for start in ends
                for r in ends
            )
        ]
        matches = [
            s
            for s in shapes
            if _owner(Label("", (s.column_left + s.column_right) / 2, s.top), titles) == title
        ]
        shape = matches[0] if len(matches) == 1 else None
        local = tuple(
            sorted(
                {
                    w
                    for w in words
                    if (
                        shape.left < w.x < shape.right and shape.top - 25 < w.y < shape.drop + 100
                        if shape
                        else _owner(w, titles) == title
                    )
                }
            )
        )
        for a, b in candidates:
            result.append(Cut(name, a, b, title, local, shape))
    uses = Counter(t for c in result for t in (c.left, c.right))
    return [c for c in result if uses[c.left] == uses[c.right] == 1]


def _depths(foot: Footprint, words: list[Label]) -> set[Label]:
    return {
        w
        for w in words
        if _DEPTH.fullmatch(w.text)
        and foot.left < w.x < foot.right
        and foot.top - 32 < w.y < foot.bottom + 32
    }


def inspect_cut(
    cut: Cut,
    words: list[Label],
    axes: dict[str, float],
    footprints: list[Footprint],
    mm_per_pt: float,
    top_mm: int,
    thickness_mm: int,
) -> Review:
    """Screen an already registered plate. No inference of height or verified link."""
    marks = tuple(w for w in cut.labels if _MARK.fullmatch(w.text))
    holds: list[str] = []
    axes_here = [w for w in cut.labels if re.fullmatch(r"\d+/\d+", w.text)]
    axis = axes_here[0] if len(axes_here) == 1 else None
    x = axes.get(axis.text) if axis else None
    if x is None or not cut.left.x < x < cut.right.x:
        return Review(cut, None, axis, None, marks, ("axis_missing_or_outside",))
    y = (cut.left.y + cut.right.y) / 2
    nearby = [f for f in footprints if f.left < x < f.right and f.top - 32 < y < f.bottom + 32]
    if len(nearby) != 1:
        return Review(cut, None, axis, None, marks, ("trace_missing_or_ambiguous",))
    foot = nearby[0]
    if not foot.top < y < foot.bottom:
        holds.append("cut_offset")
    labels = _depths(foot, words)
    depth = next(iter(labels)) if len(labels) == 1 else None
    if depth is None or sum(depth in _depths(f, words) for f in footprints) != 1:
        return Review(cut, foot.key, axis, None, marks, (*holds, "depth_not_unique"))
    match = _DEPTH.fullmatch(depth.text)
    assert match is not None
    local_mm = int(match[1])
    dims = [int(w.text) for w in cut.labels if re.fullmatch(r"\d{2,4}", w.text)]
    if not math.isfinite(mm_per_pt) or mm_per_pt <= 0:
        raise ValueError("invalid_scale")
    widths = [d for d in dims if abs((foot.right - foot.left) * mm_per_pt - d) <= 25]
    if len(widths) != 1:
        holds.append("width_unmatched")
    shape = cut.profile
    if shape is None:
        holds.append("profile_missing")
    elif (
        axis is None
        or abs((shape.column_left + shape.column_right) / 2 - axis.x) > 2
        or abs((shape.soffit - shape.top) * local_mm - (shape.drop - shape.top) * thickness_mm)
        > 0.25 * local_mm
        or not any(
            abs((shape.column_right - shape.column_left) * local_mm - (shape.drop - shape.top) * d)
            <= 0.5 * local_mm
            for d in widths
        )
    ):
        holds.append("profile_conflict")
    if local_mm <= thickness_mm or thickness_mm <= 0 or not {local_mm, thickness_mm} <= set(dims):
        holds.append("depth_unmatched")
    levels = {int(w.text.translate(str.maketrans("−", "-", ".,"))): w for w in marks}
    expected = (top_mm, top_mm - thickness_mm, top_mm - local_mm)
    if set(expected) != levels.keys() or len(marks) != 3:
        holds.append("face_set_conflict")
    elif not levels[expected[0]].y < levels[expected[1]].y < levels[expected[2]].y:
        holds.append("face_order_conflict")
    elif shape is not None:
        above = shape.top - levels[expected[0]].y
        below = levels[expected[1]].y - shape.soffit
        drop = levels[expected[2]].y - shape.drop
        if not (8 < above < 16 and 8 < below < 16 and abs(below - drop) < 0.5):
            holds.append("face_alignment_conflict")
    return Review(cut, foot.key, axis, depth, marks, tuple(holds))


def proposals(reviews: list[Review]) -> dict[str, Review]:
    """One local hypothesis per trace, including offset cuts as explicitly held evidence."""
    counts = Counter(r.trace for r in reviews)
    return {
        r.trace: r
        for r in reviews
        if r.trace is not None and counts[r.trace] == 1 and not set(r.holds) - {"cut_offset"}
    }


class Contact(NamedTuple):
    page: int
    roi: int
    trace: str
    plate: tuple[int, int, str]


class Interval(NamedTuple):
    lower: Contact
    upper: Contact


def adjacent(
    supported: list[Interval],
    evidence: dict[Contact, tuple[int, Review]],
) -> dict[Interval, tuple[str, ...]]:
    """Single immutable snapshot. Preserve both directions of a shared intermediate floor.

    Every edge must already pass the caller's XY support checks. Never add a
    second column for the peer or a second plate for an alternative underside.
    """
    edges = sorted(set(supported))
    incoming = Counter(e.upper[:3] for e in edges)
    outgoing = Counter(e.lower[:3] for e in edges)
    alternatives = Counter(c[:3] for c in {contact for edge in edges for contact in edge})
    result: dict[Interval, tuple[str, ...]] = {}
    for edge in edges:
        a, b = edge
        holds = []
        if outgoing[a[:3]] > 1 or incoming[b[:3]] > 1:
            holds.append("branch")
        if alternatives[a[:3]] > 1 or alternatives[b[:3]] > 1:
            holds.append("competing_plate")
        if a not in evidence:
            holds.append("lower_section_missing")
        if b not in evidence:
            holds.append("upper_section_missing")
        if a in evidence and b in evidence:
            floor, low = evidence[a]
            next_floor, high = evidence[b]
            if a.page == b.page or next_floor != floor + 1:
                holds.append("not_adjacent")
            if not low.axis or not high.axis or low.axis.text != high.axis.text:
                holds.append("axis_conflict")
            if low.trace != a.trace or high.trace != b.trace:
                holds.append("trace_conflict")
            if set(low.holds + high.holds) - {"cut_offset"}:
                holds.append("local_conflict")
        result[edge] = tuple(holds)
    return result
