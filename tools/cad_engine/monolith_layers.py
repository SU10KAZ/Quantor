"""Размерный слой КР. Координаты исходного PDF, до поворота страницы."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass

import pymupdf
from cad_monolith import page_cache
from cad_monolith.axes import Window
from cad_monolith.dimension_ticks import Control
from monolith_axis_scale import REL_AGREE_TOL


@dataclass(frozen=True)
class Dimension:
    segment: Window  # x1, y1, x2, y2
    value: int

    def visual(self, matrix: pymupdf.Matrix) -> Dimension:
        x, y, u, v = self.segment
        a = pymupdf.Point(x, y) * matrix
        b = pymupdf.Point(u, v) * matrix
        return Dimension(
            (min(a.x, b.x), min(a.y, b.y), max(a.x, b.x), max(a.y, b.y)), self.value
        )


def dimensions(ticks: Iterable[Control], k: float) -> list[Dimension]:
    """Лишь однозначная подпись между засечками, согласная с масштабом вида."""
    labels: dict[Window, set[int]] = defaultdict(set)
    for tick in ticks:
        a, b, t = tick.start, tick.end, tick.track
        span = (t, a, t, b) if tick.vertical else (a, t, b, t)
        labels[span].add(tick.value)
    result = []
    for span, values in labels.items():
        if len(values) != 1:
            continue
        value = next(iter(values))
        x, y, u, v = span
        length = max(u - x, v - y) * k
        if max(value, length) <= min(value, length) * (1 + REL_AGREE_TOL):
            result.append(Dimension(span, value))
    return result


def dimension_edges(
    page: pymupdf.Page, win: Window, bars: list[Dimension], primitives: set[str]
) -> dict[str, list[Dimension]]:
    """Связываем размер с конкретным штрихом PrimitiveReview, а не с его bbox."""
    if not bars or not primitives:
        return {}
    tracks: dict[tuple[bool, float], list[Dimension]] = defaultdict(list)
    for bar in bars:
        x, y, u, _ = bar.segment
        tracks[x == u, x if x == u else y].append(bar)
    matches: dict[str, list[Dimension]] = {}
    for path in page_cache.drawings(page, clip=pymupdf.Rect(win)):
        if path["type"] != "s" or path["width"] > 0.6:
            continue
        for i, item in enumerate(path["items"]):
            if item[0] != "l":
                continue
            a, b = item[1:3]
            if a.x != b.x and a.y != b.y:
                continue
            vertical = a.x == b.x
            candidates = tracks.get((vertical, a.x if vertical else a.y))
            if not candidates:
                continue
            edge = f"{page.number + 1}:{path['seqno']}:{i}:0"
            if edge not in primitives:
                continue
            lo, hi = sorted((a.y, b.y) if vertical else (a.x, b.x))
            for bar in candidates:
                start, end = bar.segment[int(vertical) :: 2]
                if lo <= start + 0.15 and hi >= end - 0.15:
                    matches.setdefault(edge, []).append(bar)
    return matches
