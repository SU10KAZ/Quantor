"""Одиночные полосы внутри заливки. Ни цвет, ни изоляция не доказывают проём."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field

import numpy as np
from numpy.typing import NDArray
from shapely import STRtree, box
from shapely.geometry import Polygon

FILL = 1
INK = 2
Bounds = tuple[int, int, int, int]
MAX_RUNS = 300_000
MAX_LONG_RUNS = 50_000
MAX_CONTEXT_PIXELS = 100_000_000


@dataclass
class StrokeSurvey:
    aligned: int = 0
    crowded: int = 0
    clipped: int = 0
    isolated: list[Bounds] = field(default_factory=list)


def _strips(codes: NDArray[np.uint8], kernel: int) -> Iterator[Bounds]:
    """По одному разу на прямоугольник, включая пересечение границы полос чтения."""
    h, w = codes.shape
    rows = max(1, 262_144 // w)
    remaining = MAX_RUNS
    long_runs = MAX_LONG_RUNS
    for top in range(0, h, rows):
        ink = codes[top : top + rows] == INK
        edge = np.diff(np.pad(ink.view(np.int8), ((0, 0), (1, 1))), axis=1)
        # По краям каждой строки есть пустота: ненулевые переходы образуют
        # пары начала и конца. Координаты нужны только для длинных интервалов.
        remaining -= int(np.count_nonzero(edge)) // 2
        if remaining < 0:
            raise ValueError("stroke_run_budget")
        xs, ends = np.flatnonzero(edge).reshape(-1, 2).T
        selected = np.flatnonzero(ends - xs >= max(8, 2 * kernel + 1))
        long_runs -= len(selected)
        if long_runs < 0:
            raise ValueError("stroke_scan_budget")
        for i in selected:
            row, x = divmod(int(xs[i]), w + 1)
            y, u = top + row, int(ends[i]) % (w + 1)
            if not (0 < x and u < w and y > 0 and codes[y - 1, x] == FILL):
                continue
            v = y + 1
            while v < h and v - y < kernel and codes[v, x] == INK:
                v += 1
            if v >= h or v - y >= kernel or u - x < 8 * (v - y):
                continue
            if (
                np.all(codes[y - 1, x - 1 : u + 1] == FILL)
                and np.all(codes[v, x - 1 : u + 1] == FILL)
                and np.all(codes[y:v, x - 1] == FILL)
                and np.all(codes[y:v, u] == FILL)
                and np.all(codes[y:v, x:u] == INK)
            ):
                yield x, y, u, v


def survey(codes: NDArray[np.uint8], kernel: int, limit: int) -> StrokeSurvey:
    """Разделить узкие штрихи по окружению, не меняя ни одного отсчёта."""
    result = StrokeSurvey()
    budget = MAX_CONTEXT_PIXELS
    for turn, image in enumerate((codes, codes.T)):
        h, w = image.shape
        for x, y, u, v in _strips(image, kernel):
            length = u - x
            end = (length + 1) // 2
            side = max(kernel, (length + 3) // 4)
            if x < end or u + end > w or y < side or v + side > h:
                result.clipped += 1
                continue
            # В пунктире разрыв до соседа может быть больше половины штриха.
            # Совпадение полосы с другой краской лишь снимает признак изоляции.
            if np.any(image[y:v, max(0, x - 2 * length) : x] == INK) or np.any(
                image[y:v, u : u + 2 * length] == INK
            ):
                result.aligned += 1
                continue
            context = image[y - side : v + side, x - end : u + end]
            budget -= context.size
            if budget < 0:
                raise ValueError("stroke_context_budget")
            rows = max(1, 262_144 // context.shape[1])
            filled = sum(
                int(np.count_nonzero(context[i : i + rows] == FILL))
                for i in range(0, len(context), rows)
            )
            if context.size - filled != length * (v - y):
                result.crowded += 1
                continue
            if len(result.isolated) >= limit:
                raise ValueError("stroke_review_budget")
            result.isolated.append((y, x, v, u) if turn else (x, y, u, v))
    result.isolated.sort()
    return result


def owners(parts: list[Polygon], strips: list[Bounds]) -> list[int]:
    """Привязать каждый альтернативный вырез к одной части исходной гипотезы."""
    if not strips:
        return []
    tree = STRtree(parts)
    indices = []
    for bounds in strips:
        rect = box(*bounds)
        matches = tree.query(rect, predicate="within")
        if len(matches) != 1 or not parts[int(matches[0])].contains_properly(rect):
            raise ValueError("stroke_owner_mismatch")
        indices.append(int(matches[0]))
    return indices
