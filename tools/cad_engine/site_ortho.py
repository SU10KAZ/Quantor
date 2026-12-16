"""Обратная проекция пробной модели. Координаты результата — видимые pt PDF."""

from __future__ import annotations

import math
from dataclasses import dataclass
from itertools import pairwise
from typing import NotRequired, TypedDict

import numpy as np
import pymupdf
from monolith_layers import Dimension
from monolith_site import geometry, parts, polygons
from numpy.typing import NDArray
from PIL import Image, ImageDraw
from shapely import intersects_xy, union_all
from shapely.affinity import affine_transform
from shapely.geometry import Polygon
from shapely.geometry.base import BaseGeometry
from site_contacts_check import Part

type Rect = tuple[float, float, float, float]
type Gray = NDArray[np.uint8]
type Mask = NDArray[np.bool_]


class Basis(TypedDict):
    size_pt: tuple[float, float]
    offset_mm: tuple[float, float]
    mm_per_pt: float
    rotation: int
    bounds: NotRequired[list[float]]


def visual(shape: BaseGeometry, page: pymupdf.Page) -> BaseGeometry:
    m = page.rotation_matrix
    return affine_transform(shape, (m.a, m.c, m.b, m.d, m.e, m.f))


def back(shape: BaseGeometry, basis: Basis, page: pymupdf.Page) -> BaseGeometry:
    """Модель → оси → неповёрнутый PDF → реальный /Rotate, без подгонки."""
    w, h = basis["size_pt"]
    dx, dy = basis["offset_mm"]
    k = basis["mm_per_pt"]
    rotation = basis["rotation"]
    raw = page.rect * page.derotation_matrix
    width, height = (h, w) if rotation == 90 else (w, h)
    if (
        rotation not in (0, 90)
        or not 0 < k <= 500
        or not all(math.isfinite(a) for a in (w, h, dx, dy))
        or abs(width - raw.width) > 0.02
        or abs(height - raw.height) > 0.02
    ):
        raise ValueError("invalid_projection_basis")
    factor = 1000 / k
    matrix = (
        (0, -factor, -factor, 0, dy / k, w + dx / k)
        if rotation == 90
        else (factor, 0, 0, -factor, -dx / k, dy / k)
    )
    return visual(affine_transform(shape, matrix), page)


def projected(
    model: list[Part], basis: Basis, page: pymupdf.Page
) -> list[BaseGeometry]:
    return [back(geometry([part]), basis, page) for part in model]


def drawing(shape: BaseGeometry) -> list[Part]:
    return [
        [[(round(x, 3), round(y, 3)) for x, y in ring] for ring in polygon]
        for polygon in parts(shape.simplify(0.03, preserve_topology=True))
    ]


@dataclass(frozen=True)
class Delta:
    kind: str
    bounds: Rect
    detail: str
    measurement: dict[str, int | float | str] | None = None


def difference(
    model: BaseGeometry, source: BaseGeometry, mm_per_pt: float
) -> list[Delta]:
    """Независимый контроль переноса и состава, не доказательство точности маски."""
    diff = []
    tol = 25 / mm_per_pt
    for kind, a, b in (
        ("source_only", source, model),
        ("model_only", model, source),
    ):
        if a.is_empty:
            continue
        # Не отбрасываем целиком пропавшую тонкую компоненту.
        for p in polygons(a.difference(b.buffer(tol))):
            if p.area * mm_per_pt**2 > 625:
                diff.append(
                    Delta(
                        kind,
                        p.bounds,
                        "Контур за пределами допуска 25 мм",
                        {
                            "value": round(p.area * mm_per_pt**2, 1),
                            "unit": "mm2",
                            "tolerance_mm": 25,
                        },
                    )
                )
    return diff


def _mask(shape: BaseGeometry, area: pymupdf.IRect, rate: float) -> Mask:
    image = Image.new("L", (area.width, area.height))
    draw = ImageDraw.Draw(image)
    for polygon in parts(shape):
        for i, ring in enumerate(polygon):
            draw.polygon(
                [(x * rate - area.x0, y * rate - area.y0) for x, y in ring],
                fill=int(i == 0),
            )
    return np.asarray(image) > 0


def _blocks(mask: Mask, side: int) -> NDArray[np.int64]:
    h, w = (n // side for n in mask.shape)
    tile = mask[: h * side, : w * side].reshape(h, side, w, side)
    return tile.sum(axis=(1, 3), dtype=np.int64)


def _groups(
    mask: Mask, side: int, area: pymupdf.IRect, rate: float
) -> list[tuple[Rect, list[tuple[int, int]]]]:
    """Связные области расхождений, без склейки разных концов чертежа."""
    cells = set(zip(*np.nonzero(mask), strict=True))
    groups = []
    while cells:
        seed = cells.pop()
        queue = [seed]
        for y, x in queue:
            for other in ((y + 1, x), (y - 1, x), (y, x - 1), (y, x + 1)):
                if other in cells:
                    cells.remove(other)
                    queue.append(other)
        if len(queue) < 2:
            continue
        ys, xs = zip(*queue, strict=True)
        bounds = (
            float(area.x0 + min(xs) * side) / rate,
            float(area.y0 + min(ys) * side) / rate,
            float(area.x0 + (max(xs) + 1) * side) / rate,
            float(area.y0 + (max(ys) + 1) * side) / rate,
        )
        groups.append((bounds, queue))
    return sorted(groups)


@dataclass(frozen=True)
class Render:
    gray: Gray
    area: pymupdf.IRect
    rate: float

    @classmethod
    def read(cls, page: pymupdf.Page, crop: Rect) -> Render:
        clip = pymupdf.Rect(crop) & page.rect
        if clip.is_empty or not clip.is_valid:
            raise ValueError("empty_pdf_window")
        rate = min(2.0, math.sqrt(6_000_000 / clip.get_area()))
        pix = page.get_pixmap(
            clip=clip,
            matrix=pymupdf.Matrix(rate, rate),
            colorspace=pymupdf.csGRAY,
            annots=False,
        )
        gray = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width)
        return cls(gray, pymupdf.IRect(pix.irect), rate)

    def edge(self, shape: BaseGeometry) -> tuple[int, int]:
        hits, checked, _, _ = self.probe(shape)
        return hits, checked

    def probe(
        self, shape: BaseGeometry, scope: BaseGeometry | None = None
    ) -> tuple[int, int, int, float]:
        """Попадания, проверенные, пропущенные, сумма расстояний в pt."""
        coords: list[tuple[float, float, float, float]] = []
        for part in parts(shape):
            for ring in part:
                for (x, y), (a, b) in pairwise(ring):
                    length = math.hypot(a - x, b - y)
                    if not length:
                        continue
                    count = math.ceil(length / 2)
                    if len(coords) + count > 1_000_000:
                        raise ValueError("projection_sample_limit")
                    coords.extend(
                        (
                            x + (a - x) * ((i + 0.5) / count),
                            y + (b - y) * ((i + 0.5) / count),
                            (y - b) / length,
                            (a - x) / length,
                        )
                        for i in range(count)
                    )
        if not coords:
            return 0, 0, 0, 0
        x, y, nx, ny = np.asarray(coords).T
        u = x * self.rate - self.area.x0
        v = y * self.rate - self.area.y0
        reach = 1.25 * self.rate
        radius = math.ceil(reach) + 1
        inside = (
            (u >= radius)
            & (v >= radius)
            & (u < self.area.width - radius)
            & (v < self.area.height - radius)
        )
        if scope is not None:
            inside &= intersects_xy(scope, x, y)
        u, v, nx, ny = (a[inside] for a in (u, v, nx, ny))
        nearest = np.full(len(u), np.inf)
        # Пересекающий штрих не подтверждает ребро: градиент должен
        # быть направлен преимущественно по нормали.
        for step in range(-math.ceil(reach * 2), math.ceil(reach * 2) + 1):
            # Градиент на стыке пикселей (а не в центре соседнего пикселя).
            i = np.rint(u + nx * step / 2).astype(np.int64)
            j = np.rint(v + ny * step / 2).astype(np.int64)
            diagonal = self.gray[j, i].astype(np.int16) - self.gray[j - 1, i - 1]
            cross = self.gray[j - 1, i].astype(np.int16) - self.gray[j, i - 1]
            gx = (diagonal + cross) / 2
            gy = (diagonal - cross) / 2
            normal = np.abs(gx * nx + gy * ny)
            tangent = np.abs(gy * nx - gx * ny)
            distance = np.abs((i - u) * nx + (j - v) * ny)
            match = (normal >= 12) & (normal > 1.5 * tangent) & (distance <= reach)
            np.minimum(nearest, distance, out=nearest, where=match)
        found = nearest[np.isfinite(nearest)]
        return len(found), len(u), len(coords) - len(u), float(found.sum()) / self.rate

    def fills(
        self,
        shape: BaseGeometry,
        scope: BaseGeometry,
        k: float,
        vertical: bool,
        tone: int | None,
    ) -> tuple[int | None, list[Delta]]:
        """Плотные блоки исходной краски/белого. Штриховка — только по границе."""
        model = _mask(shape, self.area, self.rate)
        if tone is None:
            if vertical or np.ptp(self.gray) < 12:
                return None, []
            counts = np.bincount(self.gray[model], minlength=256)
            tone = int(counts[205:244].argmax()) + 205
            if counts[tone] < max(100, model.sum() * 0.25):
                return None, []
        side = max(4, math.ceil(100 * self.rate / k))
        coverage = _blocks(model, side)
        valid = _blocks(_mask(scope, self.area, self.rate), side) == side**2
        if valid.size == 0:
            return None, []
        paint = (self.gray >= tone - 1) & (self.gray <= tone + 1)
        missing = valid & (coverage == 0) & (_blocks(paint, side) >= 0.8 * side**2)
        extra = (
            valid
            & (coverage == side**2)
            & (_blocks(self.gray >= 253, side) >= 0.92 * side**2)
        )
        # Для полностью пропущенной заливки допускается только известный тон
        # легенды. Белый фон на линейных видах не является признаком ошибки.
        return tone, [
            Delta(
                kind,
                bounds,
                f"PDF: серый {tone}, блок {side} px",
                {"block_mm": round(side * k / self.rate, 1), "tone": tone},
            )
            for kind, mask in (("pdf_only", missing), ("projection_only", extra))
            for bounds, _ in _groups(mask, side, self.area, self.rate)
        ]


def _dimension_mask(render: Render, bars: list[Dimension], axis: int) -> Mask:
    """Полоса перепада у тонкого штриха. Не продолжаем линии за засечки."""
    mask = np.zeros_like(render.gray, dtype=np.bool_)
    pixels = mask.T if axis else mask
    along, across = render.area.x0, render.area.y0
    if axis:
        along, across = across, along
    for bar in bars:
        start, end = bar.segment[axis::2]
        if end <= start:
            continue
        track = bar.segment[1 - axis] * render.rate - across
        a = max(0, math.ceil(start * render.rate - along - 0.5))
        b = min(pixels.shape[1], math.floor(end * render.rate - along + 0.5))
        lo = max(0, math.ceil(track - 1.5))
        hi = min(pixels.shape[0], math.floor(track + 1.5) + 1)
        if a < b and lo < hi:
            pixels[lo:hi, a:b] = True
    return mask


def reverse_edges(
    render: Render,
    shapes: list[BaseGeometry],
    scope: BaseGeometry,
    *,
    bars: list[Dimension] | None = None,
) -> list[Delta]:
    """Поиск длинных штрихов PDF без проекции. Текст и оси тоже возможны."""
    area, rate = render.area, render.rate
    image = Image.new("L", (area.width, area.height))
    draw = ImageDraw.Draw(image)
    for shape in shapes:
        for part in parts(shape):
            for ring in part:
                draw.line(
                    [(x * rate - area.x0, y * rate - area.y0) for x, y in ring],
                    fill=1,
                    width=2 * math.ceil(1.25 * rate) + 3,
                )
    available = _mask(scope, area, rate) & (np.asarray(image) == 0)
    side = max(8, math.ceil(8 * rate))
    gray = render.gray.astype(np.int16)
    cells = np.zeros((area.height // side, area.width // side), dtype=np.bool_)
    aligned = np.zeros_like(cells)
    remaining = np.zeros_like(cells)

    h, w = cells.shape

    def lines(mask: Mask, axis: int) -> Mask:
        blocks = mask[: h * side, : w * side].reshape(h, side, w, side)
        return blocks.transpose(0, 3, 2, 1) if axis else blocks

    for axis in (0, 1):
        strong = (
            np.abs(np.diff(gray, axis=axis, prepend=gray.take([0], axis=axis))) >= 24
        ) & available
        blocks = lines(strong, axis)
        # Render.read ограничивает сторону блока 16 пикселями.
        counts = blocks.sum(axis=3, dtype=np.uint16)
        runs = counts >= 0.9 * side
        cells |= runs.any(axis=1)
        if bars:
            # Подмножество короткого штриха не станет длинным. Разделяем только
            # прошедшие порог строки; поперечные штрихи учитывает другая ось.
            band = lines(_dimension_mask(render, bars, axis), axis)
            y, line, x = np.nonzero(runs)
            matched = (blocks[y, line, x] & band[y, line, x]).sum(axis=1)
            hit = matched >= 0.9 * side
            rest = counts[y, line, x] - matched >= 0.9 * side
            aligned[y[hit], x[hit]] = True
            remaining[y[rest], x[rest]] = True
    result = []
    for rect, group in _groups(cells, side, area, rate):
        detail = "Штрихи PDF без близкой границы проекции; проверить назначение"
        evidence: dict[str, int | float | str] | None = None
        if bars:
            count = sum(1 for y, x in group if aligned[y, x])
            if count:
                mixed = count < len(group) or any(remaining[y, x] for y, x in group)
                evidence = {
                    "layer": "mixed" if mixed else "dimension",
                    "aligned_cells": count,
                    "cells": len(group),
                }
                detail += (
                    ". Рядом с размером есть другие штрихи"
                    if mixed
                    else ". Штрихи совпали с размерной линией"
                )
        result.append(Delta("pdf_edge_only", rect, detail, evidence))
    return result


def holes(shape: BaseGeometry) -> list[Polygon]:
    return [Polygon(r) for p in polygons(shape) for r in p.interiors]


@dataclass
class Probes:
    hits: int = 0
    checked: int = 0
    unchecked: int = 0
    distance: float = 0

    def metrics(self) -> dict[str, int | float | None]:
        return {
            "samples": self.checked,
            "unchecked": self.unchecked,
            "edge_hits": self.hits,
            "mean_distance_pt": round(self.distance / self.hits, 3)
            if self.hits
            else None,
        }


def compare(
    render: Render,
    shapes: list[BaseGeometry],
    scope: BaseGeometry,
    k: float,
    vertical: bool,
    tone: int | None,
) -> tuple[dict[str, object], list[Delta]]:
    outer, inner = Probes(), Probes()
    hole_count = 0
    hole_area = 0.0
    issues = []
    for shape in shapes:
        for polygon in polygons(shape):
            for index, ring in enumerate([polygon.exterior, *polygon.interiors]):
                contour = Polygon(ring)
                stats = inner if index else outer
                if index:
                    hole_count += 1
                    hole_area += contour.area
                ok, count, skipped, distance = render.probe(contour, scope)
                stats.hits += ok
                stats.checked += count
                stats.unchecked += skipped
                stats.distance += distance
                if skipped:
                    issues.append(
                        Delta(
                            "unchecked_edge",
                            contour.bounds,
                            "Часть проб вне вида или у границы растра",
                        )
                    )
                if count >= (3 if index else 12) and ok < count * 0.7:
                    issues.append(
                        Delta(
                            "weak_hole" if index else "weak_edge",
                            contour.bounds,
                            "Менее 70% проверенных проб с перепадом по нормали",
                        )
                    )
    merged = union_all(shapes)
    if not merged.is_empty or tone is not None:
        tone, changes = render.fills(merged, scope, k, vertical, tone)
        issues.extend(changes)
        if not merged.is_empty and not scope.buffer(25 / k).covers(merged):
            issues.append(Delta("outside_view", merged.bounds, "Вне границ вида"))
    return {
        "parts": len(shapes),
        **outer.metrics(),
        "hole_edges": inner.metrics(),
        "hole_count": hole_count,
        "hole_area_mm2": round(hole_area * k * k, 2),
        "net_area_mm2": round(merged.area * k * k, 2),
        "paint": tone,
        "px_per_pt": round(render.rate, 4),
    }, issues
