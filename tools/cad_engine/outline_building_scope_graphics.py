"""Локальные доказательства: штрих от марки и раздельно записанные половины засечек."""

from __future__ import annotations

import math
from collections import defaultdict
from itertools import pairwise
from statistics import median

from outline_building_scope import Axis, Bounds, Point, Section, inside, touches

Segment = tuple[Point, Point]
Bubble = tuple[str, float, float, float]
Stroke = tuple[Point, Point, float]


def axis_witness(
    label: str,
    expected: float,
    dimension: int,
    across: tuple[float, ...],
    marks: list[Bubble],
    strokes: list[Stroke],
    frame: Bounds,
    blocked: tuple[Bounds, ...],
) -> float | None:
    """Сначала все одноимённые марки в рамке, только затем сверка с координатой."""
    if dimension not in (0, 1) or len(across) < 2 or not math.isfinite(expected):
        return None
    along = 1 - dimension
    ends: dict[int, tuple[float, set[tuple[float, tuple[tuple[float, float], ...]]]]] = {}
    for text, x, y, r in marks:
        rect = (x - r, y - r, x + r, y + r)
        if text != label or not touches(rect, frame):
            continue
        if not inside(rect, frame) or any(touches(rect, e) for e in blocked):
            return None
        loc = (x, y)[dimension]
        start = (x, y)[along]
        if min(across) <= start <= max(across):
            return None
        sign = 1 if start < min(across) else -1
        if sign in ends:
            return None
        anchor = sign * start + r
        stop = max(sign * t for t in across)
        tracks: dict[float, list[tuple[float, float]]] = defaultdict(list)
        for a, b, width in strokes:
            if a[dimension] != b[dimension] or abs(a[dimension] - loc) > 0.1 or width > 0.45:
                continue
            lo, hi = sorted((sign * a[along], sign * b[along]))
            if (
                hi - lo > 8
                and lo >= anchor - 0.3
                and hi <= max(sign * frame[along], sign * frame[along + 2])
            ):
                path = (min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1]))
                if any(touches(path, e) for e in blocked):
                    return None
                tracks[width].append((lo, hi))
        proof = {
            (
                width,
                tuple(sorted((min(sign * a, sign * b), max(sign * a, sign * b)) for a, b in parts)),
            )
            for width, parts in tracks.items()
            if dashed(parts, anchor, stop)
        }
        if len(proof) != 1:
            return None
        ends[sign] = (loc, proof)
    if not ends or any(abs(pos - expected) >= 0.8 for pos, _ in ends.values()):
        return None
    if len(ends) == 2 and (abs(ends[1][0] - ends[-1][0]) > 0.1 or ends[1][1] != ends[-1][1]):
        return None
    return ends[min(ends)][0]


LocalAxes = tuple[str, str, str, str, str]


def key_plan(
    x: Axis,
    y: Axis,
    rings: list[tuple[str, float, float, float]],
    regions: list[tuple[str, Bounds]],
    lines: list[Segment],
    blocked: tuple[Bounds, ...],
    *,
    diagnostic: list[LocalAxes] | None = None,
) -> tuple[Section, ...]:
    """Малая схема: выноски до контуров, без масштабирования миниатюры."""
    if diagnostic is not None:
        diagnostic.clear()
    xs: dict[str, float] = {}
    ys: dict[str, dict[str, float]] = {label: {} for label, _ in regions}
    if len(ys) != len(regions):
        return ()
    if len(x) < 2 or len(y) < 2 or not regions or len(dict((*x, *y))) != len(x) + len(y):
        return ()
    if any(touches(a, b) for i, (_, a) in enumerate(regions) for _, b in regions[:i]):
        return ()
    for label, u, v, r in rings:
        if label in xs or r <= 0 or any(touches((u - r, v - r, u + r, v + r), e) for e in blocked):
            return ()
        if label in dict(x):
            xs[label] = u
            start = (u, v - r)
            targets = [box for _, box in regions if min(abs(box[i] - u) for i in (0, 2)) < 0.3]
            if len(targets) != 1:
                return ()
        elif label in dict(y):
            start = (u + r, v)
            targets = [
                box
                for _, box in regions
                if box[1] - 0.1 <= v <= box[3] + 0.1 and min(abs(box[i] - v) for i in (1, 3)) < r
            ]
        else:
            return ()
        hits = [
            (a, b)
            for line in lines
            for a, b in (line, line[::-1])
            if math.dist(a, start) < 0.2
            and math.dist(a, b) > r
            and (
                abs(a[0] - b[0]) < 0.1
                and b[1] < a[1]
                and any(0 <= box[3] - b[1] + 0.1 < r for box in targets)
                if label in xs
                else abs(a[1] - b[1]) < 0.1
                and b[0] > a[0]
                and any(abs(b[0] - box[0]) < 0.2 for box in targets)
            )
            and not any(
                touches(
                    (
                        min(a[0], b[0]),
                        min(a[1], b[1]),
                        max(a[0], b[0]),
                        max(a[1], b[1]),
                    ),
                    e,
                )
                for e in blocked
            )
        ]
        if len(hits) != 1:
            return ()
        if label in dict(y):
            endpoint = hits[0][1]
            attached = [
                name for name, box in regions if box in targets and abs(endpoint[0] - box[0]) < 0.2
            ]
            if len(attached) != 1 or label in ys[attached[0]]:
                return ()
            ys[attached[0]][label] = v
    if len(xs) < 2:
        return ()
    top, bottom = y[-1][0], y[0][0]
    order = sorted(xs, key=xs.__getitem__)
    if order != [s for s, _ in x if s in xs] or (order[0], order[-1]) != (x[0][0], x[-1][0]):
        return ()
    result = []
    seen: set[str] = set()
    for label, box in sorted(regions, key=lambda item: item[1][0]):
        edges = [[s for s, t in xs.items() if abs(t - box[i]) < 0.3] for i in (0, 2)]
        if (
            any(len(edge) != 1 for edge in edges)
            or any(touches(box, e) for e in blocked)
            or not set(ys[label]) <= {top, bottom}
            or any(
                abs(box[i] - ys[label][key]) >= 6
                for i, key in ((1, top), (3, bottom))
                if key in ys[label]
            )
            or not label
            or box[0] >= box[2]
            or box[1] >= box[3]
        ):
            return ()
        left, right = edges[0][0], edges[1][0]
        if left == right or seen.intersection((left, right)):
            return ()
        seen.update((left, right))
        if len(ys[label]) == 2:
            if ys[label][top] >= ys[label][bottom]:
                return ()
            result.append(Section(label, left, right, bottom, top))
    if seen != set(xs):
        return ()
    if len(result) != len(regions):
        if diagnostic is not None:
            diagnostic.extend((s.label, s.left, s.right, s.bottom, s.top) for s in result)
        return ()
    return tuple(result)


def dashed(intervals: list[tuple[float, float]], start: float, end: float) -> bool:
    """Направление от окружности к дальней контрольной оси. Не достраивать зазор."""
    ranges = sorted(set(intervals))
    if (
        len(ranges) < 6
        or not start < end
        or abs(ranges[0][0] - start) > 0.3
        or any(not a < b for a, b in ranges)
    ):
        return False
    step = median(b - a for a, b in ranges)
    if not 0 < step < end - start or ranges[-1][1] < end:
        return False
    gap = median(c - b for (_, b), (c, _) in pairwise(ranges))
    return (
        0 < gap < step
        and all(abs((b - a) - step) <= 0.25 for a, b in ranges[1:-1])
        and all(abs(c - b - gap) <= 0.25 for (_, b), (c, _) in pairwise(ranges))
    )


def split_ticks(lines: list[Segment]) -> set[Point]:
    """Две противоположные диагонали сходятся в одной вершине, без склейки на расстоянии."""
    rays: dict[Point, set[Point]] = defaultdict(set)
    for a, b in lines:
        dx, dy = b[0] - a[0], b[1] - a[1]
        if 1 <= abs(dx) <= 6 and abs(abs(dx) - abs(dy)) <= 0.05:
            rays[a].add((dx, dy))
            rays[b].add((-dx, -dy))
    return {
        p
        for p, vs in rays.items()
        if len(vs) == 2 and math.hypot(sum(x for x, _ in vs), sum(y for _, y in vs)) <= 0.05
    }


def dimension_chain(
    coordinates: tuple[float, ...],
    vertical: bool,
    lines: list[Segment],
    labels: list[tuple[Point, int]],
    exclusions: tuple[Bounds, ...],
) -> tuple[int, ...]:
    """Полная цепь: линия, обе засечки и единственное число для каждого пролёта."""
    if len(coordinates) < 3:
        return ()

    def uv(p: Point) -> Point:
        return (p[1], p[0]) if vertical else p

    ticks = [uv(p) for p in split_ticks(lines)]
    bars = [(uv(p), uv(q)) for p, q in lines if uv(p)[1] == uv(q)[1]]
    blocked = tuple((b, a, d, c) if vertical else (a, b, c, d) for a, b, c, d in exclusions)
    complete = set()
    for t in {t for x, t in ticks if abs(x - coordinates[0]) < 0.25}:
        if any(
            sum(abs(u - x) < 0.25 and abs(v - t) < 0.05 for u, v in ticks) != 1 for x in coordinates
        ):
            continue
        values = []
        for a, b in pairwise(coordinates):
            lo, hi = sorted((a, b))
            if not any(
                abs(v - t) < 0.05 and min(x, y) <= lo + 0.25 and max(x, y) >= hi - 0.25
                for (x, v), (y, _) in bars
            ):
                break
            matches = [
                (size, uv(p)[1])
                for p, size in labels
                if lo < uv(p)[0] < hi and abs(uv(p)[1] - t) < 12
            ]
            if len(matches) != 1:
                break
            value, track = matches[0]
            if any(touches((lo, min(track, t) - 3, hi, max(track, t) + 3), r) for r in blocked):
                break
            values.append(value)
        else:
            complete.add(tuple(values))
    return complete.pop() if len(complete) == 1 else ()
