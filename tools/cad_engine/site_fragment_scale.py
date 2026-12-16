"""Локальная сверка фрагмента по засечкам на округлённой сетке печати PDF."""

from __future__ import annotations

import math
import re
from collections import defaultdict
from dataclasses import asdict

import pymupdf
from cad_monolith import page_cache
from cad_monolith.dimension_ticks import controls
from cad_monolith.directed_dimensions import Dimension, fit_dimensions
from cad_monolith.params import load_params
from monolith_axis_scale import (
    MAX_K_MM_PER_PT,
    MIN_K_MM_PER_PT,
    MM_PER_INCH,
    PT_PER_INCH,
    REL_AGREE_TOL,
    Window,
    _matches_printed,
    local_printed,
)
from monolith_axis_series import inspect, scale_candidate

type Ticks = dict[tuple[int, int], list[tuple[complex, complex]]]


def _tick(a: complex, b: complex, ticks: Ticks) -> complex | None:
    """Координаты вдоль и поперёк линии. Длина берётся между центрами засечек."""
    unit = (b - a) / abs(b - a)
    i, j = math.floor(a.real / 5), math.floor(a.imag / 5)
    hits = set()
    for x in range(i - 1, i + 2):
        for y in range(j - 1, j + 2):
            for center, direction in ticks.get((x, y), []):
                offset = (center - a) / unit
                if (
                    -0.1 <= offset.real <= 4.5
                    and abs(offset.imag) < 0.15
                    and abs(abs((direction / unit).real) - math.sqrt(0.5)) < 0.04
                ):
                    hits.add(center)
    return hits.pop() if len(hits) == 1 else None


def _spans(page: pymupdf.Page, clip: pymupdf.Rect) -> set[tuple[complex, complex]]:
    halves: dict[complex, set[complex]] = defaultdict(set)
    segments = set()
    for path in page_cache.drawings(page, clip=clip):
        if path["type"] != "s" or path["width"] > 0.95:
            continue
        for item in path["items"]:
            if item[0] != "l" or item[1] not in clip or item[2] not in clip:
                continue
            a, b = complex(*item[1]), complex(*item[2])
            if 2.8 < abs(b - a) < 3.8 and path["width"] > 0.6:
                halves[a].add(b - a)
                halves[b].add(a - b)
            elif abs(b - a) > 30 and path["width"] <= 0.6:
                segments.add((a, b) if tuple(item[1]) < tuple(item[2]) else (b, a))
    ticks: Ticks = defaultdict(list)
    for center, vectors in halves.items():
        # На сетке 0,12 pt половины одной засечки могут отличаться на два шага.
        if len(vectors) != 2 or abs(sum(vectors)) > 0.24:
            continue
        key = math.floor(center.real / 5), math.floor(center.imag / 5)
        ticks[key].extend((center, v / abs(v)) for v in vectors)
    spans = set()
    for a, b in segments:
        start = _tick(a, b, ticks)
        if start is None:
            continue
        end = _tick(b, a, ticks)
        if end is not None and abs(end - start) > 30:
            spans.add((start, end))
    return spans


def _dimensions(page: pymupdf.Page, win: Window) -> set[Dimension]:
    clip = pymupdf.Rect(win)
    spans = _spans(page, clip)
    result = set()
    for block in page_cache.blocks(page, clip=clip, flags=0):
        for line in block.get("lines", []):
            text = "".join(s["text"] for s in line["spans"]).strip()
            if not re.fullmatch(r"[0-9]{4,6}", text) or not 1000 <= int(text) <= 200000:
                continue
            x, y, u, v = line["bbox"]
            direction = complex(*line["dir"])
            center = complex(x + u, y + v) / 2
            size = max(s["size"] for s in line["spans"])
            options = []
            for a, b in spans:
                offset = ((a + b) / 2 - center) * direction.conjugate()
                if (
                    abs(offset) <= 1.1 * size
                    and abs(offset.real) <= 1
                    and abs(((b - a) * direction.conjugate()).imag) < 0.01 * abs(b - a)
                ):
                    options.append(
                        Dimension((a.real, a.imag), (b.real, b.imag), int(text))
                    )
            if len(options) == 1:
                result.update(options)
    for t in controls(page, win, bold_ticks=True):
        start = (t.track, t.start) if t.vertical else (t.start, t.track)
        end = (t.track, t.end) if t.vertical else (t.end, t.track)
        result.add(Dimension(start, end, t.value))
    return result


def _fit(
    items: list[Dimension], axis: float | None, printed: list[int]
) -> float | None:
    k = fit_dimensions(items, REL_AGREE_TOL)
    if k is None or not MIN_K_MM_PER_PT <= k <= MAX_K_MM_PER_PT:
        return None
    if axis is not None and abs(axis / k - 1) > REL_AGREE_TOL:
        return None
    if any(
        _matches_printed(k * PT_PER_INCH / MM_PER_INCH, [d]) is not True
        for d in printed
    ):
        return None
    return k


def _overlaps(d: Dimension, other: Window) -> bool:
    x, y, u, v = other
    a, b = d.start
    c, e = d.end
    return min(a, c) <= u and max(a, c) >= x and min(b, e) <= v and max(b, e) >= y


def evidence(
    page: pymupdf.Page, win: Window, others: list[Window]
) -> dict[str, object]:
    series = inspect(page, [win])[0]
    printed = local_printed(page, win, load_params())
    axis = scale_candidate(series, printed)
    # Размер в пересечении двух ROI не может независимо обосновать ни один из видов.
    dims = sorted(
        d
        for d in _dimensions(page, win)
        if not any(_overlaps(d, other) for other in others)
    )
    k = _fit(dims, axis, printed)
    if k and any(
        abs(value / (b - a) / k - 1) > REL_AGREE_TOL
        for s in series
        for a, b, value in s.controls
    ):
        k = None
    return {
        "axis_candidate_mm_per_pt": axis,
        "printed": printed,
        "local_mm_per_pt": k,
        "dimensions_pt": [asdict(d) for d in dims],
    }
