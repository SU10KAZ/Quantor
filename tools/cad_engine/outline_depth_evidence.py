"""Офлайн: локальные свидетельства для сверки парных марок, без назначения Z плите.

Две замкнутые ячейки в видимых pt. Для вынесенной марки нужна единственная
линия от разделителя к свободному концу. Полигоны масок остаются в MediaBox.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from itertools import pairwise

import pymupdf
from cad_monolith.plan_evidence import Line, Rect
from cad_monolith.slab_frames import _frames
from monolith_line_views import _DEPTH
from monolith_view_masks import _lines_of
from shapely import Point, Polygon, box

type XY = tuple[float, float]
type Segment = tuple[XY, XY]

# Допуск стыка двух тонких штрихов в pt. Не расширяет границы масок.
JOIN = 0.35


@dataclass(frozen=True)
class Mark:
    bounds_pt: Rect
    thickness_mm: int
    nearby: tuple[tuple[Rect, int], ...]
    rows: tuple[tuple[Rect, int], ...]


@dataclass(frozen=True)
class Evidence:
    reason: str
    cells_pt: Rect | None = None
    leader_pt: tuple[XY, ...] = ()
    slab_id: str | None = None


def _segments(page: pymupdf.Page) -> Iterator[tuple[Segment, float]]:
    matrix = page.rotation_matrix

    def visual(p: pymupdf.Point) -> XY:
        q = p * matrix
        return q.x, q.y

    for path in page.get_cdrawings():
        if (
            path["type"] not in ("s", "fs")
            or path["width"] < 0
            or path["stroke_opacity"] != 1
            or path["dashes"].replace(" ", "") != "[]0"
            or min(path["color"] or (1,)) > 0.5
        ):
            continue
        for item in path["items"]:
            if item[0] == "l":
                start = visual(pymupdf.Point(item[1]))
                end = visual(pymupdf.Point(item[2]))
                yield (start, end), path["width"]
            elif item[0] in ("qu", "re"):
                rect = (
                    pymupdf.Quad(item[1])
                    if item[0] == "qu"
                    else pymupdf.Rect(item[1]).quad
                )
                for edge in pairwise(
                    map(visual, (rect.ul, rect.ur, rect.lr, rect.ll, rect.ul))
                ):
                    yield edge, path["width"]


def _outgoing(
    origin: XY, strokes: set[Segment], previous: XY | None = None
) -> list[Segment]:
    return [
        (start, end)
        for start, end in strokes
        if math.dist(start, origin) <= JOIN and end != previous
    ]


def _branch(segment: Segment, strokes: set[Segment]) -> bool:
    """Конец постороннего штриха на середине выноски — возможная развилка."""
    (x, y), (u, v) = segment
    dx, dy = u - x, v - y
    length = math.hypot(dx, dy)
    for (a, b), _ in strokes:
        along = (a - x) * dx + (b - y) * dy
        if (
            JOIN * length < along < (length - JOIN) * length
            and abs((a - x) * dy - (b - y) * dx) <= JOIN * length
        ):
            return True
    return False


def _free_tip(prev: XY, end: XY, ink: set[Segment]) -> bool:
    """В пределах JOIN точка касается только последнего звена выноски."""
    x, y = end
    for a, b in ink:
        if (a == prev and b == end) or (a == end and b == prev):
            continue
        dx, dy = b[0] - a[0], b[1] - a[1]
        u, v = x - a[0], y - a[1]
        length_sq = dx * dx + dy * dy
        along = u * dx + v * dy
        if along <= 0:
            distance = math.dist(a, end)
        elif along >= length_sq:
            distance = math.dist(b, end)
        else:
            distance = abs(u * dy - v * dx) / math.sqrt(length_sq)
        if distance <= JOIN:
            return False
    return True


def _trace(
    rect: Rect, mid: float, strokes: set[Segment], ink: set[Segment]
) -> tuple[XY, ...] | None:
    """() — нет выноски; None — ветвление или неподдержанная геометрия."""
    left, top, right, bottom = rect
    starts = []
    for side in (left, right):
        origin = (side, mid)
        for start, end in _outgoing(origin, strokes):
            if any(
                math.dist(end, corner) <= JOIN
                for corner in ((side, top), (side, bottom), (left + right - side, mid))
            ):
                continue
            starts.append((start, end))
    if not starts:
        return ()
    if len(starts) != 1:
        return None
    start, tip = starts[0]
    direction = -1 if abs(start[0] - left) <= JOIN else 1
    if (tip[0] - start[0]) * direction <= JOIN or _branch((start, tip), strokes):
        return None
    path: tuple[XY, ...] = (start, tip)
    if abs(tip[1] - mid) <= JOIN:
        following = _outgoing(tip, strokes, start)
        if len(following) != 1:
            return None
        prev, end = following[0]
        if _branch((prev, end), strokes):
            return None
        path = (*path, end)
    else:
        prev, end = start, tip
    if (
        min(abs(end[0] - prev[0]), abs(end[1] - prev[1])) <= JOIN
        or math.dist(prev, end) < (bottom - top) / 2
        or box(*rect).covers(Point(end))
        or not _free_tip(prev, end, ink)
    ):
        return None
    return path


def inspect_marks(
    page: pymupdf.Page,
    marks: Sequence[Mark],
    slabs: dict[str, Polygon],
    competitors: Sequence[Polygon],
) -> list[Evidence]:
    """Порядок результата совпадает с depth_groups. Только одна пара t/Z."""
    if page.rotation not in (0, 90) or not 1 <= len(marks) <= 32:
        raise ValueError("unsupported_page")
    if any(p.is_empty or not p.is_valid for p in (*slabs.values(), *competitors)):
        raise ValueError("invalid_mask")
    lines = _lines_of(page)
    # Толстый контур тоже может проходить через наконечник, но выноску не образует.
    ink: set[Segment] = set()
    strokes: set[Segment] = set()
    for (a, b), width in _segments(page):
        if a != b:
            ink.add((a, b))
            if 0 < width <= 0.6:
                strokes.add((a, b))
    strokes.update({(b, a) for a, b in strokes})
    edges = {
        (min(x, u), min(y, v), max(x, u), max(y, v))
        for (x, y), (u, v) in strokes
        if abs(x - u) <= 0.01 or abs(y - v) <= 0.01
    }
    used = Counter(
        bounds
        for mark in marks
        for bounds in {mark.bounds_pt, *(r[0] for r in mark.rows + mark.nearby)}
    )
    inverse = page.derotation_matrix

    def inspect(mark: Mark) -> Evidence:
        if len(mark.nearby) != 1:
            return Evidence("ambiguous_nearby")
        z_bounds, z = mark.nearby[0]
        if len(mark.rows) > 1:
            return Evidence("multiple_rows")
        if mark.rows and mark.rows != mark.nearby:
            return Evidence("different_row")
        if used[z_bounds] != 1 or used[mark.bounds_pt] != 1:
            return Evidence("shared_text")
        lower = [s for s in lines if s.bounds == mark.bounds_pt]
        upper = [s for s in lines if s.bounds == z_bounds]
        if (
            len(lower) != 1
            or len(upper) != 1
            or not (m := _DEPTH.fullmatch(lower[0].text))
            or int(m[1]) != mark.thickness_mm
            or upper[0].z_mm != z
        ):
            return Evidence("source_mismatch")
        frames = _frames(lower[0], upper[0], edges)
        if len(frames) != 1:
            return Evidence("ambiguous_frame" if frames else "missing_frame")
        rect = frames.pop()
        x, y, u, v = rect
        if not (0 <= x < u <= page.rect.width and 0 <= y < v <= page.rect.height):
            return Evidence("off_page", rect)
        if sum(_center_inside(line, rect) for line in lines if line.text) != 2:
            return Evidence("extra_text", rect)
        leader = _trace(rect, (y + v) / 2, strokes, ink)
        if leader is None:
            return Evidence("ambiguous_leader", rect)
        footprint = box(*(pymupdf.Rect(rect) * inverse))
        target = Point(pymupdf.Point(leader[-1]) * inverse) if leader else footprint
        if leader and not page.rect.contains(pymupdf.Point(leader[-1])):
            return Evidence("off_page", rect, leader)
        owners = [key for key, p in slabs.items() if p.contains_properly(target)]
        if len(owners) != 1 or sum(p.intersects(target) for p in slabs.values()) != 1:
            return Evidence("ambiguous_slab" if owners else "outside", rect, leader)
        if any(p.intersects(target) for p in competitors):
            return Evidence("competing_mask", rect, leader)
        if leader and any(
            p.intersects(footprint) for key, p in slabs.items() if key != owners[0]
        ):
            return Evidence("different_slab", rect, leader)
        return Evidence("leader" if leader else "local_cells", rect, leader, owners[0])

    return [inspect(mark) for mark in marks]


def _center_inside(line: Line, bounds: Rect) -> bool:
    x, y, u, v = line.bounds
    a, b, c, d = bounds
    return a <= (x + u) / 2 <= c and b <= (y + v) / 2 <= d
