"""Невычтенные знаки проёмов и парные марши на проверенном линейном плане."""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from collections.abc import Collection
from itertools import pairwise
from typing import NotRequired, TypedDict

import pymupdf
from mask_inputs import OpeningLines, Shape, extra_openings, opening_lines
from monolith_stairs import StairHold, StairPair, stair_pair
from shapely import Geometry, Polygon, box, union_all


class Review(TypedDict):
    kind: str
    ring_pt: list[list[float]]
    strong_sides: int
    witnesses: int
    stair_hold: NotRequired[StairHold]


def review_id(review: Review) -> str:
    """Тот же идентификатор, что у зоны shaft_review в портале и outline_rank."""
    identity = {
        "kind": review["kind"],
        "ring_pt": [[float(x), float(y)] for x, y in review["ring_pt"]],
        "strong_sides": review["strong_sides"],
        "witnesses": review["witnesses"],
    }
    data = json.dumps(identity, separators=(",", ":"), allow_nan=False).encode()
    return f"opening-review-{hashlib.sha256(data).hexdigest()[:16]}"


def _flights(
    lines: OpeningLines,
    runs: list[Shape],
    scale: float,
    plate: Polygon,
    blocked: Geometry,
) -> list[tuple[Polygon, StairPair | StairHold]]:
    """По уже найденному маршу ищем соседний, в том числе с разрывом ступеней."""
    if not runs or len(runs) > 64:
        return []
    groups: dict[tuple[int, float, float, float], set[float]] = defaultdict(set)
    for (dim, pos), spans in lines.edges.items():
        for lo, hi, width in spans:
            if 750 <= (hi - lo) * scale <= 2400:
                key = 1 - dim, round(lo, 1), round(hi, 1), round(width, 2)
                groups[key].add(pos)
    result: dict[
        tuple[float, float, float, float], tuple[Polygon, StairPair | StairHold]
    ] = {}
    ambiguous: set[tuple[float, float, float, float]] = set()
    for run in runs:
        bounds = Polygon(run[0]).bounds
        options: set[tuple[float, float, float, float]] = set()
        for (axis, left, right, pen), steps in groups.items():
            if (left, right) != (bounds[1 - axis], bounds[3 - axis]):
                continue
            start, end = bounds[axis], bounds[axis + 2]
            row = sorted(t for t in steps if start - 0.1 <= t <= end + 0.1)
            if len(row) < 6 or abs(row[0] - start) > 0.1 or abs(row[-1] - end) > 0.1:
                continue
            pitch = (row[-1] - row[0]) / (len(row) - 1)
            if not 220 <= pitch * scale <= 360 or any(
                abs(b - a - pitch) * scale > 15 for a, b in pairwise(row)
            ):
                continue
            for (dim, lo, hi, width), other in groups.items():
                gap = max(lo - right, left - hi)
                if (
                    dim != axis
                    or width != pen
                    or not 0 <= gap <= (right - left) / 2
                    or abs(hi - lo - (right - left)) > (right - left) * 0.05
                ):
                    continue
                # Сохраняем видимые границы полос, не продолжаем их до стен.
                seq = sorted(
                    t for t in other if start - 2 * pitch <= t <= end + 2 * pitch
                )
                if (
                    len(seq) < 5
                    or seq[0] > start + pitch
                    or seq[-1] < end - pitch
                    or sum(abs(b - a - pitch) * scale <= 15 for a, b in pairwise(seq))
                    < 3
                ):
                    continue
                x, y = min(start, seq[0]), max(end, seq[-1])
                u, v = min(lo, left), max(hi, right)
                shape = box(x, u, y, v) if axis == 0 else box(u, x, v, y)
                # У краёв марша шаг может отличаться. Включаем и граничный
                # штрих, но не меняем охват прежней области проверки.
                complete, broken = [
                    sorted(
                        t
                        for t in ticks
                        if start - 2.5 * pitch <= t <= end + 2.5 * pitch
                    )
                    for ticks in (steps, other)
                ]
                pair = stair_pair(
                    lines,
                    axis,
                    (left, right),
                    (lo, hi),
                    complete,
                    broken,
                    pitch,
                    pen,
                    plate,
                    blocked,
                )
                options.add(shape.bounds)
                # Совпадение рамки ещё не означает согласия о площадке:
                # разные перья могут указывать на разные задние грани.
                previous = result.get(shape.bounds)
                if previous is not None and previous[1] != pair:
                    pair = "landing"
                result[shape.bounds] = shape, pair
        if len(options) > 1:
            ambiguous.update(options)
    return [value for key, value in result.items() if key not in ambiguous]


def openings(
    page: pymupdf.Page,
    slab: Shape,
    verticals: list[Shape],
    runs: list[Shape],
    scale: float,
    stairs: list[StairPair] | None = None,
    *,
    applied_ids: Collection[str] | None = None,
    split_stairs: bool = False,
) -> list[Review]:
    """Очередь ручной проверки; доказанные пары маршей дополняют `stairs`.

    `applied_ids` — `review_id` проёмов, уже вычтенных из плиты. Без такого
    подтверждения знак остаётся в очереди: иначе объём плиты будет завышен.
    `split_stairs` убирает из очереди зону пары, переданной в `stairs`. По
    умолчанию зона остаётся: по ней портал привязывает и проверяет пару.
    """
    plate = Polygon(slab[0], slab[1:])
    if plate.is_empty or not plate.is_valid or scale <= 0:
        return []
    known = [list(Polygon(ring).bounds) for ring in slab[1:]]
    if len(known) < 2 and not runs:
        return []
    lines = opening_lines(page, solid_only=True)
    signs = extra_openings(page, slab, verticals, known, solid_lines=lines)
    blocked = union_all([Polygon(p[0], p[1:]) for p in verticals])
    applied = frozenset(applied_ids or ())
    # В found — все объекты: убранный из очереди по-прежнему занимает своё
    # место в проверке пересечений и в бюджете.
    found: list[Review] = []
    queue: list[Review] = []
    for sign in signs:
        poly = Polygon(sign["ring"])
        if (
            not poly.is_valid
            or len(sign["ring"]) > 128
            or not plate.covers(poly)
            # Рамка округлена до 0,01 pt, сырые рёбра хранятся без округления.
            or poly.intersection(blocked).area > 0.00001 * poly.area
        ):
            continue
        mark = Review(
            kind="partial" if "incomplete_frame" in sign["reasons"] else "symbol",
            ring_pt=sign["ring"],
            strong_sides=sign["strong_sides"],
            witnesses=sign["witnesses"],
        )
        found.append(mark)
        if not applied or review_id(mark) not in applied:
            queue.append(mark)
    for shape, pair in _flights(lines, runs, scale, plate, blocked):
        if (
            not plate.covers(shape)
            or shape.intersection(blocked).area > 0.001 * shape.area
            or any(shape.intersection(Polygon(r["ring_pt"])).area > 0 for r in found)
        ):
            continue
        review = Review(
            kind="stairs",
            ring_pt=[list(p) for p in shape.exterior.coords],
            strong_sides=0,
            witnesses=2,
        )
        found.append(review)
        if isinstance(pair, str):
            review["stair_hold"] = pair
        elif stairs is not None:
            stairs.append(pair)
            if split_stairs:
                continue
        queue.append(review)
    if len(found) > 256:
        raise ValueError("opening_budget")
    return queue
