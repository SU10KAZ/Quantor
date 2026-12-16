"""Обратная проекция пробной модели. Координаты результата — видимые pt PDF."""

from __future__ import annotations

import math
from dataclasses import dataclass
from itertools import pairwise
from typing import NotRequired, TypedDict

import numpy as np
import pymupdf
from monolith_site import geometry, parts, polygons
from numpy.typing import NDArray
from PIL import Image, ImageDraw
from shapely import union_all
from shapely.affinity import affine_transform
from shapely.geometry import box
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


def _regions(mask: Mask, side: int, area: pymupdf.IRect, rate: float) -> list[Rect]:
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
        groups.append(
            (
                float(area.x0 + min(xs) * side) / rate,
                float(area.y0 + min(ys) * side) / rate,
                float(area.x0 + (max(xs) + 1) * side) / rate,
                float(area.y0 + (max(ys) + 1) * side) / rate,
            )
        )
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
        """Равномерные пробы границ, включая все отверстия, по самому PDF."""
        coords: list[tuple[float, float]] = []
        for part in parts(shape):
            for ring in part:
                for (x, y), (a, b) in pairwise(ring):
                    count = max(1, math.ceil(math.hypot(a - x, b - y) / 2))
                    if len(coords) + count > 1_000_000:
                        raise ValueError("projection_sample_limit")
                    coords.extend(
                        (
                            x + (a - x) * ((i + 0.5) / count),
                            y + (b - y) * ((i + 0.5) / count),
                        )
                        for i in range(count)
                    )
        if not coords:
            return 0, 0
        u, v = np.floor(np.asarray(coords) * self.rate).astype(np.int64).T
        u -= self.area.x0
        v -= self.area.y0
        radius = max(1, round(1.25 * self.rate))
        inside = (
            (u >= radius)
            & (v >= radius)
            & (u < self.area.width - radius)
            & (v < self.area.height - radius)
        )
        x, y = u[inside], v[inside]
        lo = self.gray[y, x].copy()
        hi = lo.copy()
        for dx in range(-radius, radius + 1):
            for dy in range(-radius, radius + 1):
                samples = self.gray[y + dy, x + dx]
                np.minimum(lo, samples, out=lo)
                np.maximum(hi, samples, out=hi)
        return int(np.count_nonzero((hi - lo >= 12) | (lo < 120))), len(coords)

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
            if vertical:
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
            for bounds in _regions(mask, side, self.area, self.rate)
        ]


def compare(
    render: Render,
    shapes: list[BaseGeometry],
    scope: BaseGeometry,
    k: float,
    vertical: bool,
    tone: int | None,
) -> tuple[dict[str, int | float | None], list[Delta]]:
    hits = total = 0
    issues = []
    for index, shape in enumerate(shapes):
        ok, count = render.edge(shape)
        hits += ok
        total += count
        if count >= 12 and ok < count * 0.7:
            issues.append(
                Delta(
                    "weak_edge",
                    shape.bounds,
                    f"Контур {index + 1}: штрих или контраст в {ok} из {count} проб",
                )
            )
    merged = union_all(shapes)
    if not merged.is_empty:
        tone, changes = render.fills(merged, scope, k, vertical, tone)
        issues.extend(changes)
        if not box(*scope.bounds).buffer(25 / k).covers(merged):
            issues.append(Delta("outside_view", merged.bounds, "Вне границ вида"))
    return {
        "parts": len(shapes),
        "samples": total,
        "edge_hits": hits,
        "paint": tone,
        "px_per_pt": round(render.rate, 4),
    }, issues
