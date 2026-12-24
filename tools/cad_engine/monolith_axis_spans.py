"""Выносы осей общего плана для сверки с PDF. Не сетка расчёта или масштаба."""

from __future__ import annotations

import re
from collections import defaultdict
from itertools import pairwise
from statistics import median
from typing import TYPE_CHECKING, cast

import pymupdf
from cad_monolith import axis_markers, page_cache
from cad_monolith.axes import GOST_AXIS_LETTERS, Window, words

if TYPE_CHECKING:
    from monolith_view_masks import Grid

_TOL = 0.25  # pt, округление координат штрихов и центров окружностей


def _run(
    segments: set[tuple[float, float]], start: float, radius: float
) -> float | None:
    """Конец непрерывного ряда длинных штрихов от марки, без продления через разрыв."""
    if len(segments) < 8:
        return None
    typical = median(length for _, length in segments)
    starts = sorted(a for a, length in segments if abs(length - typical) <= _TOL)
    if len(starts) < 8:
        return None
    pitch = median(b - a for a, b in pairwise(starts))
    if not typical + _TOL < pitch <= 3 * typical:
        return None
    for i, (a, b) in enumerate(pairwise(starts)):
        if abs(b - a - pitch) > _TOL:
            starts = starts[: i + 1]
            break
    if len(starts) < 8:
        return None
    # Крайний штрих может быть длиннее: проверяем касание окружности
    # и тот же пробел до ряда, не увеличивая допуск между штрихами.
    gap = pitch - typical
    if starts[0] - start > radius + pitch:
        terminals = [
            a
            for a, length in segments
            if abs(a - start - radius) <= _TOL
            and abs(starts[0] - a - length - gap) <= _TOL
        ]
        if len(terminals) != 1:
            return None
    ends = [a + length for a, length in segments if abs(a - starts[-1] - pitch) <= _TOL]
    return ends[0] if len(ends) == 1 else starts[-1] + typical


def axis_spans(
    page: pymupdf.Page,
    roi: int,
    win: Window,
    grids: dict[str, Grid],
    exclude: tuple[Window, ...] = (),
) -> list[dict[str, object]]:
    """Одна область с несколькими корпусами и совпадающим направлением сеток."""
    rotations = {g["rotation_deg"] for g in grids.values()}
    if len(grids) < 2 or len(rotations) != 1 or not rotations <= {0, 90}:
        return []
    turned = rotations == {90}
    known: dict[str, tuple[bool, float]] = {}
    for grid in grids.values():
        for horizontal, row in ((turned, grid["x_pt"]), (not turned, grid["y_pt"])):
            for label, pos in row.items():
                if label in known or "/" not in label:
                    return []
                known[label] = horizontal, pos
    clip = pymupdf.Rect(win)
    blocked = [pymupdf.Rect(e) for e in exclude if clip.intersects(pymupdf.Rect(e))]
    paths = page_cache.drawings(page, clip=clip)
    circles = axis_markers.circles(paths)
    if not circles or len(circles) > 1024:
        return []
    marks: dict[str, list[axis_markers.Bubble]] = defaultdict(list)
    labels: dict[axis_markers.Bubble, list[str]] = defaultdict(list)
    text = words(page)
    if len(text) * len(circles) > 2_000_000:
        return []
    for x0, y0, x1, y1, label in text:
        x, y = (x0 + x1) / 2, (y0 + y1) / 2
        if (x, y) not in clip:
            continue
        owners = []
        for ring in circles:
            if (
                abs(x - ring.x) <= 0.45 * ring.radius
                and abs(y - ring.y) <= 0.45 * ring.radius
                and 0.4 * ring.radius <= max(x1 - x0, y1 - y0) <= 2.4 * ring.radius
            ):
                owners.append(ring)
        if len(owners) == 1:
            labels[owners[0]].append(label)
    for ring, texts in labels.items():
        x, y, r = ring.x, ring.y, ring.radius
        bubble = pymupdf.Rect(x - r, y - r, x + r, y + r)
        if (
            len(texts) == 1
            and clip.contains(bubble)
            and not any(bubble.intersects(e) for e in blocked)
        ):
            marks[texts[0]].append(ring)

    tracks: dict[tuple[bool, float, float], set[tuple[float, float]]] = defaultdict(set)
    for path in paths:
        if path["type"] != "s":
            continue
        for item in path["items"]:
            if item[0] != "l":
                continue
            a, b = item[1:]
            if a not in clip or b not in clip:
                continue
            if a.y == b.y:
                tracks[True, a.y, path["width"]].add((min(a.x, b.x), abs(b.x - a.x)))
            elif a.x == b.x:
                tracks[False, a.x, path["width"]].add((min(a.y, b.y), abs(b.y - a.y)))

    if len(tracks) * len(marks) > 2_000_000:
        return []
    result: list[dict[str, object]] = []
    for horizontal in (True, False):

        def point(
            r: axis_markers.Bubble, along_x: bool = horizontal
        ) -> tuple[float, float]:
            return (r.x, r.y) if along_x else (r.y, r.x)

        anchors = [
            point(r)[0]
            for label, (direction, pos) in known.items()
            if direction == horizontal
            for r in marks.get(label, [])
            if abs(point(r)[1] - pos) <= _TOL
        ]
        if len(anchors) < 4:
            continue
        lo, hi = min(anchors), max(anchors)
        if any(sum(abs(v - edge) <= _TOL for v in anchors) < 2 for edge in (lo, hi)):
            continue
        plain: list[tuple[int, float, dict[str, object]]] = []
        for label, rings in sorted(marks.items()):
            if label in known:
                if known[label][0] != horizontal:
                    continue
                pos = known[label][1]
            else:
                if len(rings) != 2:
                    continue
                if horizontal == turned:
                    if not re.fullmatch(r"[1-9]\d{0,2}", label):
                        continue
                    order = int(label)
                elif len(label) == 1 and label in GOST_AXIS_LETTERS:
                    order = GOST_AXIS_LETTERS.index(label)
                else:
                    continue
                pos = point(rings[0])[1]
                if any(
                    d == horizontal and abs(v - pos) <= _TOL for d, v in known.values()
                ):
                    continue
            if len(rings) > 2 or any(abs(point(r)[1] - pos) > _TOL for r in rings):
                continue
            along = sorted(point(r)[0] for r in rings)
            sign = 1 if abs(along[0] - lo) <= _TOL else -1
            if abs(along[0] - (lo if sign == 1 else hi)) > _TOL:
                continue
            radius = rings[0].radius
            if hi - lo < 12 * radius or (
                len(rings) == 2 and (sign != 1 or abs(along[1] - hi) > _TOL)
            ):
                continue
            start = sign * along[0]
            limit = hi if sign == 1 else -lo
            ends = []
            for (direction, coord, width), segments in tracks.items():
                if (
                    direction != horizontal
                    or abs(coord - pos) > _TOL
                    or width > radius / 5
                ):
                    continue
                oriented = {
                    (a if sign == 1 else -a - length, length)
                    for a, length in segments
                    if radius / 2 <= length <= radius * 3
                }
                end = _run(
                    {(a, n) for a, n in oriented if start <= a < limit}, start, radius
                )
                if end is not None and end <= limit:
                    ends.append(end)
            if len(ends) != 1 or (len(rings) == 2 and limit - ends[0] > 4 * radius):
                continue
            finish = along[1] if len(rings) == 2 else sign * ends[0]
            low, high = sorted((along[0], finish))
            line = (
                pymupdf.Rect(low, pos - _TOL, high, pos + _TOL)
                if horizontal
                else pymupdf.Rect(pos - _TOL, low, pos + _TOL, high)
            )
            if any(line.intersects(e) for e in blocked):
                continue
            coords = []
            for v in (along[0], finish):
                p = pymupdf.Point(v, pos) if horizontal else pymupdf.Point(pos, v)
                q = p * page.rotation_matrix
                coords.append((q.x / page.rect.width, q.y / page.rect.height))
            span: dict[str, object] = {
                "roi": roi,
                "label": label,
                "start": coords[0],
                "end": coords[1],
                "paired": len(rings) == 2,
            }
            if label in known:
                result.append(span)
            else:
                plain.append((order, pos, span))
        # Одиночная цифра в кружке может быть выноской. Нужен упорядоченный ряд.
        plain.sort()
        if (
            len(plain) >= 2
            and all(b[0] == a[0] + 1 for a, b in pairwise(plain))
            and (
                all(b[1] - a[1] > _TOL for a, b in pairwise(plain))
                or all(a[1] - b[1] > _TOL for a, b in pairwise(plain))
            )
        ):
            result.extend(span for _, _, span in plain)
    return result


def shared_axis_lines(
    page: pymupdf.Page, spans: list[dict[str, object]]
) -> tuple[list[float], list[float]] | None:
    """Позиции осей без суффикса корпуса на листе: постоянный x и постоянный y, pt.

    Берутся только оси, прочерченные между двумя марками. Без пары соседних осей
    хотя бы одного направления шага сетки нет, и опорой они не служат.
    """
    found: tuple[list[float], list[float]] = ([], [])
    for span in spans:
        if "/" in str(span["label"]) or not span["paired"]:
            continue
        ends = []
        for key in ("start", "end"):
            x, y = cast(tuple[float, float], span[key])
            point = pymupdf.Point(x * page.rect.width, y * page.rect.height)
            ends.append(point * page.derotation_matrix)
        a, b = ends
        if abs(a.x - b.x) <= _TOL:
            found[0].append(a.x)
        elif abs(a.y - b.y) <= _TOL:
            found[1].append(a.y)
    if max(map(len, found)) < 2:
        return None
    return sorted(found[0]), sorted(found[1])
