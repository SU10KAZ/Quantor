"""Контроль внутренних колец по исходной графике PDF, только в CAD-worker."""

from __future__ import annotations

import math
import statistics
from itertools import pairwise
from typing import TYPE_CHECKING, TypedDict

import numpy as np
from cad_monolith.geometry_source import probe
from cad_monolith.plan_masks import MaskProfile
from cad_monolith.raster_tiles import _assemble_clean_raster, _native_tile_px_per_pt
from monolith_view_masks import window
from shapely import union_all
from shapely.geometry import Polygon

if TYPE_CHECKING:
    import pymupdf
    from numpy.typing import NDArray

type Point = tuple[float, float]


class Edge(TypedDict):
    ring: int
    edge: int
    dimension: int
    position_pt: float
    support: int


def _stroke(line: NDArray[np.uint8], center: int, inside: int) -> float | None:
    """Поперёк грани: серая плита, толстый штрих, белый просвет именно внутри."""
    hits = []
    i = max(0, center - 12)
    while i <= center + 12 and i < len(line):
        if line[i] >= 100:
            i += 1
            continue
        start = i
        while i < len(line) and line[i] < 100:
            i += 1
        if not 2 <= i - start <= 5 or start < 4 or i + 4 > len(line):
            continue
        left, right = line[start - 4 : start], line[i : i + 4]
        void, slab = (right, left) if inside > 0 else (left, right)
        if (
            np.count_nonzero(void >= 250) >= 3
            and np.count_nonzero((slab >= 205) & (slab <= 243)) >= 3
        ):
            hits.append((start + i) / 2)
    return hits[0] if len(hits) == 1 else None


def trace(
    gray: NDArray[np.uint8], origin: Point, rate: float, ring: list[Point], number: int
) -> list[Edge]:
    # Центр штриха определяется непосредственно в тайлах. Вертикали и соседние
    # этажи не участвуют ни в подборе координаты, ни в выборе направления.
    ccw = Polygon(ring).exterior.is_ccw
    edges: list[Edge] = []
    for index, (a, b) in enumerate(pairwise(ring)):
        dx, dy = b[0] - a[0], b[1] - a[1]
        if max(abs(dx), abs(dy)) < 20 or min(abs(dx), abs(dy)) > 0.6:
            continue
        dim = 0 if abs(dx) < abs(dy) else 1
        inside = 1 if ((-dy if dim == 0 else dx) > 0) == ccw else -1
        raster = gray if dim == 0 else gray.T
        center = round(((a[dim] + b[dim]) / 2 - origin[dim]) * rate)
        hits = []
        for sample in range(1, 21):
            along = a[1 - dim] + (b[1 - dim] - a[1 - dim]) * sample / 21
            row = math.floor((along - origin[1 - dim]) * rate)
            if 0 <= row < len(raster):
                pos = _stroke(raster[row], center, inside)
                if pos is not None:
                    hits.append(pos)
        if len(hits) < 16 or max(hits) - min(hits) > 1:
            continue
        target = origin[dim] + statistics.median(hits) / rate
        # Только небольшое сужение пустоты. Не трогаем углы с наклонными
        # примыканиями и не перепрыгиваем через соседнюю вершину.
        moves = [(target - p[dim]) * inside for p in (a, b)]
        if min(moves) <= 0 or max(moves) > 2:
            continue
        before, after = ring[index - 1 if index else -2], ring[(index + 2) % (len(ring) - 1)]
        if any(
            abs(p[1 - dim] - q[1 - dim]) > 0.6 or (q[dim] - target) * inside <= 0.5
            for p, q in ((a, before), (b, after))
        ):
            continue
        edges.append(
            Edge(ring=number, edge=index, dimension=dim, position_pt=target, support=len(hits))
        )
    return edges


def inspect(page: pymupdf.Page, bounds: list[float], rings: list[list[Point]]) -> dict[str, object]:
    win = window(page, bounds)
    source = probe(page, win)
    result: dict[str, object] = {"source": source.source, "edges": []}
    if source.unsupported or source.invalid_light_fills:
        return {"source": "unsupported", "edges": []}
    if source.source == "vector":
        profile = MaskProfile()
        paint = union_all(
            [p.shape for p in source.paints if profile.gray_min <= p.gray <= profile.gray_max]
        )
        # Остров внутри пустоты не отменяет совпадение контура, но требует
        # самостоятельного разбора. Не заполнять его по маске стены.
        confirmed = [
            i for i, r in enumerate(rings[1:], 1) if paint.boundary.covers(Polygon(r).boundary)
        ]
        result["confirmed"] = confirmed
        result["islands"] = [
            i
            for i, r in enumerate(rings[1:], 1)
            if i in confirmed and paint.intersection(Polygon(r)).area > 1e-6
        ]
    elif source.source == "tiles":
        rate = _native_tile_px_per_pt(page, win)
        if (win[2] - win[0]) * (win[3] - win[1]) * rate**2 > 100_000_000:
            raise ValueError("raster_budget")
        arr, x, y, rate = _assemble_clean_raster(page.parent, page, win, rate)
        gray = arr.mean(axis=2, dtype=np.float32).astype(np.uint8)
        gray[np.ptp(arr, axis=2) > 10] = 150
        result["edges"] = [
            edge
            for i, ring in enumerate(rings[1:], 1)
            for edge in trace(gray, (x, y), rate, ring, i)
        ]
    return result
