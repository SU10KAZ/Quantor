"""Проба локального понижения плиты по двум подписям и тайлам одного вида."""

from __future__ import annotations

import math
import re
from typing import TYPE_CHECKING

import numpy as np
import pymupdf
from cad_monolith.geometry_source import probe
from cad_monolith.plan_evidence import Line, Rect, slab_tags
from cad_monolith.raster_tiles import (
    _assemble_clean_raster,
    _label_components_area,
    _mask_to_polygons,
    _native_tile_px_per_pt,
)
from monolith_view_masks import _lines_of, window
from shapely.geometry import Point, Polygon

if TYPE_CHECKING:
    from numpy.typing import NDArray


def _center(line: Line) -> tuple[float, float]:
    x, y, u, v = line.bounds
    return (x + u) / 2, (y + v) / 2


def _detail(lines: list[Line], plan: Rect, levels: set[int]) -> str:
    titles = []
    for line in lines:
        match = re.fullmatch(r"Сечение\s+(\d+\.\d+)\s*[-–—]\s*\1", line.text, re.I)
        if match and not line.overlaps(plan):
            titles.append((match[1], line))
    matches = []
    for name, heading in titles:
        x, y = _center(heading)
        height = heading.bounds[3] - heading.bounds[1]
        # Подписи должны относиться к одному узлу, а его номер — быть на плане.
        marks = {
            line.z_mm
            for line in lines
            if line.z_mm is not None
            and not line.overlaps(plan)
            and abs(_center(line)[0] - x) < height * 5
            and 0 < _center(line)[1] - y < height * 12
            and min(titles, key=lambda t: math.dist(_center(t[1]), _center(line)))[0] == name
        }
        if (
            marks == levels
            and sum(line.inside(plan) and line.text in (name, f"по {name}") for line in lines) >= 2
        ):
            matches.append(name)
    (detail,) = matches
    return detail


def component(gray: NDArray[np.uint8], seeds: list[tuple[int, int]]) -> NDArray[np.bool_]:
    """Метки верха и толщины попарно внутри разных областей, без дорисовки границ."""
    h, w = gray.shape
    if len(seeds) != 4 or any(not (0 <= x < w and 0 <= y < h) for x, y in seeds):
        raise ValueError("zone_seeds")
    labels, areas = _label_components_area((gray >= 202) & (gray <= 243))
    a, b, c, d = (labels[y, x] for x, y in seeds)
    if not a or not c or a != b or c != d or a == c or areas[a] >= areas[c]:
        raise ValueError("ambiguous_zone")
    mask = labels == a
    if mask[[0, -1]].any() or mask[:, [0, -1]].any():
        raise ValueError("open_zone")
    return mask


def scan(
    page: pymupdf.Page, bounds: list[float], rings: list[list[tuple[float, float]]]
) -> dict[str, object]:
    win = window(page, bounds)
    src = probe(page, win)
    if src.source != "tiles" or src.unsupported:
        raise ValueError("zone_source")
    w, h = page.rect.width, page.rect.height
    plan = (bounds[0] * w, bounds[1] * h, bounds[2] * w, bounds[3] * h)
    lines = _lines_of(page)
    low, high = sorted(slab_tags(lines, plan, []), key=lambda t: t.thickness_mm)
    if not low.top or not high.top or not low.thickness_mm < high.thickness_mm:
        raise ValueError("zone_tags")
    z1, z2 = low.top.z_mm, high.top.z_mm
    if z1 is None or z2 is None or z1 - low.thickness_mm != z2 - high.thickness_mm:
        raise ValueError("zone_bottom")
    detail = _detail(lines, plan, {z1, z2, z1 - low.thickness_mm})
    rate = _native_tile_px_per_pt(page, win)
    if (win[2] - win[0]) * (win[3] - win[1]) * rate**2 > 60_000_000:
        raise ValueError("raster_budget")
    raster, x, y, rate = _assemble_clean_raster(page.parent, page, win, rate)
    points = [
        pymupdf.Point(*_center(line)) * page.derotation_matrix
        for line in (low.top, low.label, high.top, high.label)
    ]
    seeds = [(math.floor((p.x - x) * rate), math.floor((p.y - y) * rate)) for p in points]
    gray = raster[:, :, 0].copy()
    gray[np.ptp(raster, axis=2) > 10] = 0
    del raster
    mask = component(gray, seeds)
    (raw,) = _mask_to_polygons(mask, x, y, rate, simplify_pt=0.25)
    # Убираем разрывы штриховых осей толщиной до двух пикселей лишь после
    # проверки связности. Существенные острова или изменение площади — отказ.
    contour = raw.buffer(1 / rate, join_style="mitre").buffer(-1 / rate, join_style="mitre")
    slab = Polygon(rings[0], rings[1:])
    if (
        not slab.is_valid
        or not isinstance(contour, Polygon)
        or contour.interiors
        or not contour.is_valid
        or contour.symmetric_difference(raw).area > raw.area * 0.001
        or not all(slab.contains(Point(*p)) for p in points)
        or any(contour.contains(Point(*p)) != (i < 2) for i, p in enumerate(points))
        or contour.difference(slab).area > contour.area * 0.001
    ):
        raise ValueError("zone_boundary")
    return {
        "tops_mm": [z1, z2],
        "thickness_mm": [low.thickness_mm, high.thickness_mm],
        "detail": detail,
        "ring_pt": list(contour.exterior.coords),
        "labels_norm": [
            (u / w, v / h) for u, v in map(_center, (low.top, low.label, high.top, high.label))
        ],
        "local_labels": [
            (int(m[1]), _center(line)[0] / w, _center(line)[1] / h)
            for line in lines
            if line.inside(plan) and (m := re.fullmatch(r"h\s*=\s*(\d{2,4})\s*мм", line.text, re.I))
        ],
    }
