"""Размерный слой КР. Координаты исходного PDF, до поворота страницы."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from itertools import pairwise

import numpy as np
import pymupdf
from cad_monolith import page_cache
from cad_monolith.axes import Window
from cad_monolith.dimension_ticks import Control
from monolith_axis_scale import REL_AGREE_TOL
from shapely import Polygon, box


def _coverage_edge(strip: np.ndarray, low: int, high: int) -> float | None:
    """Шесть пикселей поперёк грани, с двух сторон стабильные тона."""
    if not np.all(strip == strip[0, :, :]) or not np.all(strip == strip[:, :, :1]):
        return None
    tones = strip[0, :, 0].astype(int)
    if tones[0] != tones[1] or tones[-1] != tones[-2]:
        return None
    if max(tones[0], tones[-1]) != 255 or not low <= min(tones[0], tones[-1]) <= high:
        return None
    if tones[0] > tones[-1]:
        tones = tones[::-1]
        sign = -1
    else:
        sign = 1
    if np.any(np.diff(tones) < 0) or (tones[2] != tones[0] and tones[3] != 255):
        return None
    return float(sign * ((510 - tones[2] - tones[3]) / (255 - tones[0]) - 1))


def coverage_outline(
    page: pymupdf.Page, win: Window, shape: Polygon, rate: float, low: int, high: int
) -> dict[str, object] | None:
    """Кандидат по доле заливки, без подмены маски. Только нативная сетка одного изображения."""
    images = page_cache.images(page, xrefs=True)
    if len(images) != 1 or rate <= 0:
        return None
    info = images[0]
    a, b, c, d, x, y = info["transform"]
    w, h = info["width"], info["height"]
    if (
        not info["xref"]
        or b
        or c
        or w * h > 16_000_000
        or abs(a * rate - w) > 0.001
        or abs(d * rate - h) > 0.001
        or any(
            abs(u - round(u)) > 0.001
            for u in ((x - win[0]) * rate, (y - win[1]) * rate)
        )
        or any(item[1] for item in page.get_images())
    ):
        return None
    pix = pymupdf.Pixmap(page.parent, info["xref"])
    if (
        pix.alpha
        or pix.colorspace is None
        or pix.n not in (1, 3)
        or (pix.width, pix.height) != (w, h)
    ):
        return None
    pixels = np.frombuffer(pix.samples_mv, dtype=np.uint8).reshape(h, w, pix.n)
    paths = []
    shifts: list[float] = []
    fill: int | None = None
    for ring in [shape.exterior, *shape.interiors]:
        raw = (np.asarray(ring.coords) - (x, y)) * rate
        coords = np.rint(raw).astype(int)
        if np.max(np.abs(raw - coords)) > 0.001 or len(shifts) + len(raw) > 4096:
            return None
        lines: list[tuple[int, float]] = []
        short = 0
        for (u, v), (s, t) in pairwise(coords):
            if min(u, s, v, t) < 3 or max(u, s) > w - 3 or max(v, t) > h - 3:
                return None
            if u == s and abs(t - v) >= 8:
                strip = pixels[min(v, t) + 2 : max(v, t) - 2, u - 3 : u + 3]
                axis = 0
            elif v == t and abs(s - u) >= 8:
                strip = pixels[v - 3 : v + 3, min(u, s) + 2 : max(u, s) - 2].swapaxes(
                    0, 1
                )
                axis = 1
            elif abs(t - v) + abs(s - u) == 1 and short < 2:
                # Ступенька в углу допустима лишь после проверки площадей
                # всех соседних пикселей по пересечению восстановленных граней.
                short += 1
                continue
            else:
                return None
            short = 0
            delta = _coverage_edge(strip, low, high)
            if delta is None or abs(delta) >= 1:
                return None
            tone = int(min(strip[0, 0, 0], strip[0, -1, 0]))
            if fill is not None and tone != fill:
                return None
            fill = tone
            lines.append((axis, float((u, v)[axis]) + delta))
            shifts.append(delta)
        if len(lines) < 4 or len(shifts) > 256:
            return None
        corners = []
        for (i, p), (j, q) in pairwise([lines[-1], *lines]):
            if i == j:
                return None
            corners.append((p, q) if i == 0 else (q, p))
        paths.append(corners)
    if fill is None or not any(shifts):
        return None
    candidate = Polygon(paths[0], paths[1:])
    if not candidate.is_valid or candidate.is_empty or candidate.minimum_clearance < 1:
        return None
    for path in paths:
        for px, py in path:
            for col in range(round(px) - 2, round(px) + 2):
                for row in range(round(py) - 2, round(py) + 2):
                    area = candidate.intersection(box(col, row, col + 1, row + 1)).area
                    if (
                        np.max(
                            np.abs(
                                pixels[row, col].astype(float)
                                - (255 - (255 - fill) * area)
                            )
                        )
                        > 1.5
                    ):
                        return None
    return {
        "rings_pt": [
            (np.asarray([*path, path[0]]) / rate + (x, y)).tolist() for path in paths
        ],
        "offsets_px": shifts,
        "px_per_pt": rate,
        "accepted": False,
    }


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
