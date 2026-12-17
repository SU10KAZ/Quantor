"""Зоны проверки на тайлах: знак разрыва и ряд ступеней. Не геометрия проёма."""

from __future__ import annotations

from collections.abc import Iterator
from itertools import pairwise
from math import ceil, floor
from statistics import median

import numpy as np
import pymupdf
from cad_monolith.axes import Window
from cad_monolith.raster_tiles import _assemble_clean_raster, _native_tile_px_per_pt
from numpy.typing import NDArray

Gray = NDArray[np.uint8]
Bounds = tuple[int, int, int, int]


def _runs(gray: Gray, low: float, high: float) -> Iterator[tuple[int, int, int]]:
    """Длинные непрерывные штрихи. Промежуточный буфер — полоса, не лист."""
    for top in range(0, len(gray), 64):
        ink = gray[top : top + 64] <= 128
        edge = np.diff(np.pad(ink.view(np.int8), ((0, 0), (1, 1))), axis=1)
        ys, a = np.nonzero(edge == 1)
        b = np.nonzero(edge == -1)[1]
        for i in np.flatnonzero((b - a >= low) & (b - a <= high)):
            yield top + int(ys[i]), int(a[i]), int(b[i])


def _zigzag(gray: Gray, x: int, y: int, end: int) -> bool:
    """По обе стороны засечки нужны встречные диагонали, а не крест сетки."""
    height = end - y
    if min(x, gray.shape[1] - x) < height * 0.4:
        return False
    for sign in (-1, 1):
        for direction in (-1, 1):
            hits = 0
            clear = 0
            for f in (0.15, 0.2, 0.25, 0.3, 0.35, 0.42):
                row = round((y + end - 1) / 2 + direction * (0.5 - f) * (height - 1))
                col = round(x + sign * direction * f * height * 0.58)
                other = 2 * x - col
                if gray[row, col - 1 : col + 2].min() <= 128:
                    hits += 1
                    if gray[row, other - 1 : other + 2].min() > 128:
                        clear += 1
            if hits < 4 or clear < 3:
                break
        else:
            return True
    return False


def _steps(gray: Gray, x: int, y: int, size: int) -> Bounds | None:
    left, top = max(0, x - 4 * size), max(0, y - 6 * size)
    crop = gray[top : y + 6 * size, left : x + 4 * size]
    runs = list(_runs(crop, 1.25 * size, 3.5 * size))
    if len(runs) > 512:
        return None
    choices: set[Bounds] = set()
    for a, b in {(u, v) for _, u, v in runs}:
        width = b - a
        offset = abs(left + (a + b) / 2 - x) / width
        if not (offset < 0.15 or 0.95 < offset < 1.6):
            continue
        seq = [t + top for t, u, v in runs if abs(u - a) <= 1 and abs(v - b) <= 1]
        rows = [t for i, t in enumerate(seq) if not i or t - seq[i - 1] > 1]
        if not 6 <= len(rows) <= 32:
            continue
        pitch = median(q - p for p, q in pairwise(rows))
        if (
            not 0.32 * size <= pitch <= 0.7 * size
            or not 2.5 * pitch <= width <= 7 * pitch
        ):
            continue
        if min(abs(y - t) for t in rows) > 2.1 * pitch:
            continue
        # Один штрих может пересечь ось. Не достраивать его и не считать ступени.
        gaps = [round((q - p) / pitch) for p, q in pairwise(rows)]
        if gaps.count(2) > 1 or any(
            n not in (1, 2) or abs(q - p - n * pitch) > max(1.5, 0.1 * pitch)
            for (p, q), n in zip(pairwise(rows), gaps, strict=True)
        ):
            continue
        choices.add(
            (
                min(left + a, x - width // 2),
                min(y, rows[0]),
                max(left + b, x + width // 2),
                max(y, rows[-1]) + 1,
            )
        )
    if not choices:
        return None
    # Две стороны одной лестницы могут дать разные охваты. Не склеивать
    # конкурирующие ряды по разные стороны от единственного разрыва.
    if max(c[0] for c in choices) - min(c[0] for c in choices) > 2 * size and (
        max(c[2] for c in choices) - min(c[2] for c in choices) > 2 * size
    ):
        return None
    return _bounds(choices)


def _bounds(group: set[Bounds]) -> Bounds:
    return (
        min(r[0] for r in group),
        min(r[1] for r in group),
        max(r[2] for r in group),
        max(r[3] for r in group),
    )


def stair_zones(gray: Gray) -> list[Bounds]:
    candidates: set[Bounds] = set()
    budget = 100_000
    signs = 256
    for turn, image in enumerate((gray, gray.T)):
        for x, y, end in _runs(image.T, 14, 100):
            budget -= 1
            if budget < 0:
                raise ValueError("stair_stroke_budget")
            if not _zigzag(image, x, y, end):
                continue
            signs -= 1
            if signs < 0:
                raise ValueError("stair_sign_budget")
            rect = _steps(image, x, (y + end) // 2, end - y)
            if rect:
                l, t, r, b = rect
                if 0 < l < r < image.shape[1] and 0 < t < b < image.shape[0]:
                    candidates.add((t, l, b, r) if turn else rect)
    # Две засечки вокруг разрыва — одна зона. При цепочке перекрытий отказ.
    groups: set[Bounds] = set()
    for a in candidates:
        peers = {
            b
            for b in candidates
            if min(a[2], b[2]) > max(a[0], b[0]) and min(a[3], b[3]) > max(a[1], b[1])
        }
        groups.add(_bounds(peers))
    return sorted(
        a
        for a in groups
        if not any(
            a != b
            and min(a[2], b[2]) > max(a[0], b[0])
            and min(a[3], b[3]) > max(a[1], b[1])
            for b in groups
        )
    )


def tile_stairs(
    pdf: pymupdf.Document,
    page: pymupdf.Page,
    win: Window,
    roi: int,
    exclude: tuple[Window, ...] = (),
) -> list[dict[str, object]]:
    rate = _native_tile_px_per_pt(page, win)
    if (win[2] - win[0]) * (win[3] - win[1]) * rate**2 > 100_000_000:
        raise ValueError("raster_budget")
    rgb, x, y, rate = _assemble_clean_raster(pdf, page, win, rate)
    # Только тёмная краска во всех трёх каналах, без копии RGB в float.
    gray = np.maximum(rgb[:, :, 0], rgb[:, :, 1])
    np.maximum(gray, rgb[:, :, 2], out=gray)
    del rgb
    blocked = [pymupdf.Rect(win) & pymupdf.Rect(e) for e in exclude]
    for rect in blocked:
        if not rect.is_empty:
            gray[
                floor((rect.y0 - y) * rate) : ceil((rect.y1 - y) * rate),
                floor((rect.x0 - x) * rate) : ceil((rect.x1 - x) * rate),
            ] = 255
    result = []
    for l, t, r, b in stair_zones(gray):
        bounds = x + l / rate, y + t / rate, x + r / rate, y + b / rate
        if pymupdf.Rect(win).contains(pymupdf.Rect(bounds)) and not any(
            pymupdf.Rect(bounds).intersects(e) for e in blocked
        ):
            result.append({"roi": roi, "bounds_pt": bounds})
    return result
