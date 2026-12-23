"""Сверка внутренних колец с цветными штрихами PDF, без изменения материала."""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass

import numpy as np
import pymupdf
import shapely
from cad_monolith import page_cache
from cad_monolith.axes import Window
from numpy.typing import NDArray
from shapely import LineString, Polygon, STRtree, box
from shapely.errors import ShapelyError
from shapely.geometry.base import BaseGeometry

MAX_PATHS = 4096
MAX_PIXELS = 4_000_000
MAX_COMPARISONS = 2_000_000
MAX_RING_CELLS = 32_768
MAX_CLIP_EDGES = 256
COLOR_OVER_FILL = 2


@dataclass(frozen=True)
class _Paint:
    seqno: int
    kind: str
    shape: BaseGeometry
    radius: float = 0.0

    def bounds(self) -> Polygon:
        x, y, u, v = self.shape.bounds
        r = self.radius
        return box(x - r, y - r, u + r, v + r)


def _clip(record: page_cache.Record) -> Polygon | None:
    """Прямоугольник обрезки может содержать много пустого места вокруг стрелки."""
    items = record["items"]
    if len(items) == 1 and items[0][0] == "re":
        return box(*items[0][1])
    if len(items) == 1 and items[0][0] == "qu":
        quad = items[0][1]
        polygon = Polygon([tuple(p) for p in (quad.ul, quad.ur, quad.lr, quad.ll)])
        return polygon if polygon.is_valid and polygon.area > 0 else None
    if not 3 <= len(items) <= MAX_CLIP_EDGES:
        return None
    if not all(item[0] == "l" for item in items):
        return None
    if any(tuple(item[1]) != tuple(items[i - 1][2]) for i, item in enumerate(items)):
        return None
    polygon = Polygon([tuple(item[1]) for item in items])
    return polygon if polygon.is_valid and polygon.area > 0 else None


def _paint(path: page_cache.Record, parent: page_cache.Record | None) -> _Paint:
    items = path["items"]
    seqno = int(path["seqno"])
    width = float(path.get("width") or 0)
    if (
        path["type"] == "s"
        and path["level"] == 0
        and path["stroke_opacity"] == 1
        and len(items) == 1
        and items[0][0] == "l"
        and path["dashes"] == "[] 0"
        and not path["closePath"]
        and width > 0
    ):
        _, start, end = items[0]
        line = LineString([tuple(start), tuple(end)])
        if line.length > 0:
            if path["lineCap"] == (1, 1, 1):
                return _Paint(seqno, "stroke", line, width / 2)
            if path["lineCap"] == (0, 0, 0):
                return _Paint(seqno, "stroke", line.buffer(width / 2, cap_style="flat"))
    if (
        path["type"] == "f"
        and path["fill_opacity"] == 1
        and len(items) == 1
        and items[0][0] == "re"
    ):
        rect = box(*items[0][1])
        if path["level"] == 0:
            return _Paint(seqno, "fill", rect)
        if (
            path["level"] == 1
            and parent is not None
            and parent["type"] == "clip"
            and parent["level"] == 0
        ):
            clip = _clip(parent)
            if clip is not None:
                return _Paint(seqno, "clipped_fill", rect.intersection(clip))
    # Неизвестный путь не должен уступать место соседнему известному.
    raise ValueError("unsupported_color_path")


def _paints(page: pymupdf.Page) -> list[_Paint]:
    records = page_cache.drawings(page, extended=True)
    paints: list[_Paint] = []
    for i, path in enumerate(records):
        if path["type"] not in {"s", "f", "fs"}:
            continue
        if not any(
            c and max(c) > min(c) for c in (path.get("color"), path.get("fill"))
        ):
            continue
        if len(paints) >= MAX_PATHS:
            raise ValueError("ring_path_budget")
        paint = _paint(path, records[i - 1] if i else None)
        if not paint.shape.is_empty:
            paints.append(paint)
    return paints


def _match(
    parts: list[Polygon],
    sources: NDArray[np.uint8],
    removed: NDArray[np.uint8],
    paints: list[_Paint],
    win: Window,
    rate: float,
) -> dict[str, object]:
    """Все ячейки кольца должны пересекать один путь, касания недостаточно."""
    tree = STRtree([p.bounds() for p in paints])
    budget = MAX_PIXELS
    comparisons = MAX_COMPARISONS
    counts: Counter[str] = Counter()
    matches: list[dict[str, int | str]] = []
    h, w = sources.shape
    for part, shape in enumerate(parts):
        for index, ring in enumerate(shape.interiors, 1):
            hole = Polygon(ring)
            a, b, c, d = map(int, hole.bounds)
            if not (0 <= a < c <= w and 0 <= b < d <= h):
                raise ValueError("ring_path_bounds")
            budget -= (c - a) * (d - b)
            if budget < 0:
                raise ValueError("ring_pixel_budget")
            inside = shapely.contains_xy(
                hole, np.arange(a, c)[None, :] + 0.5, np.arange(b, d)[:, None] + 0.5
            )
            size = int(np.count_nonzero(inside))
            if size != hole.area or size == 0:
                raise ValueError("ring_path_grid")
            colored = int(
                np.count_nonzero(
                    (sources[b:d, a:c][inside] == COLOR_OVER_FILL)
                    & (removed[b:d, a:c][inside] == 0)
                )
            )
            if colored < size:
                counts["mixed" if colored else "other"] += 1
                continue
            left, top = win[0] + a / rate, win[1] + b / rate
            right, bottom = win[0] + c / rate, win[1] + d / rate
            candidates = tree.query(box(left, top, right, bottom))
            comparisons -= size * len(candidates)
            if comparisons < 0 or size > MAX_RING_CELLS:
                raise ValueError("ring_comparison_budget")
            if not len(candidates):
                counts["unmatched"] += 1
                continue
            yy, xx = np.nonzero(inside)
            x, y = win[0] + (xx + a) / rate, win[1] + (yy + b) / rate
            cells = shapely.box(x, y, x + 1 / rate, y + 1 / rate)
            hits: list[tuple[_Paint, int]] = []
            for candidate in candidates:
                paint = paints[int(candidate)]
                if paint.radius:
                    intersect = (
                        shapely.distance(cells, paint.shape) < paint.radius - 1e-9
                    )
                else:
                    intersect = (
                        shapely.area(shapely.intersection(cells, paint.shape)) > 1e-12
                    )
                n = int(np.count_nonzero(intersect))
                if n:
                    hits.append((paint, n))
            if not hits:
                counts["unmatched"] += 1
            elif len(hits) > 1:
                counts["ambiguous"] += 1
            elif hits[0][1] < size:
                counts["partial"] += 1
            else:
                owner = hits[0][0]
                counts[owner.kind] += 1
                matches.append(
                    {
                        "part": part,
                        "ring": index,
                        "seqno": owner.seqno,
                        "kind": owner.kind,
                        "pixels": size,
                    }
                )
    return {"review_only": True, "counts": dict(counts), "matches": matches}


def ring_paths(
    page: pymupdf.Page,
    parts: list[Polygon],
    sources: NDArray[np.uint8],
    removed: NDArray[np.uint8],
    win: Window,
    rate: float,
) -> dict[str, object]:
    """Геометрическое совпадение не доказывает видимость и назначение штриха."""
    if not math.isfinite(rate) or rate <= 0 or removed.shape != sources.shape:
        return {"hold": "ring_path_grid"}
    try:
        return _match(parts, sources, removed, _paints(page), win, rate)
    except pymupdf.mupdf.FzErrorBase:
        return {"hold": "ring_path_read_failed"}
    except (ValueError, ArithmeticError, RuntimeError, ShapelyError) as exc:
        return {"hold": str(exc)[:100]}
