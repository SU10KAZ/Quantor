"""Исходные центры пикселей и проверка видимости без склейки по округлённым размерам."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import pymupdf as pdf
from numpy.typing import NDArray
from shapely import Polygon, box

from cad_monolith.geometry_source import MIN_TILE

type RGB = NDArray[np.uint8]
type Points = NDArray[np.float64]
type Bounds = tuple[float, float, float, float]


class HoldError(ValueError):
    """Статический код отказа одной рамки."""


Hold = HoldError


@dataclass(frozen=True)
class Tile:
    bounds: Bounds
    transform: tuple[float, ...]
    xref: int
    width: int
    height: int
    supported: bool

    @property
    def rate(self) -> float:
        a, b, c, d, _, _ = self.transform
        if (
            not self.supported
            or not self.xref
            or not ((a == d == 0 and b * c != 0) or (b == c == 0 and a * d != 0))
        ):
            raise Hold("transform")
        x, y, u, v = self.bounds
        nx, ny = (self.width, self.height) if a else (self.height, self.width)
        if not (min(u - x, v - y) >= MIN_TILE and 0 < nx * ny <= 16_000_000):
            raise Hold("tile_budget")
        return max(nx / (u - x), ny / (v - y))

    def read(self, page: pdf.Page) -> RGB:
        if not 0 < self.rate <= 4.5:
            raise Hold("tile_budget")
        pix = pdf.Pixmap(page.parent, self.xref)
        if pix.alpha or pix.n not in (1, 3) or (pix.width, pix.height) != (self.width, self.height):
            raise Hold("tile_format")
        raw = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, pix.n)
        return np.broadcast_to(raw, (pix.height, pix.width, 3))


def _supported(components: int, name: str) -> bool:
    space = {1: "Gray", 3: "RGB"}.get(components)
    return space is not None and (name == f"Device{space}" or name.startswith(f"ICCBased({space},"))


def placements(page: pdf.Page) -> list[Tile]:
    images = page.get_image_info(xrefs=True)
    if len(images) > 4096:
        raise Hold("tile_budget")
    masks = {im[0] for im in page.get_images() if im[1]}
    return [
        Tile(
            im["bbox"],
            im["transform"],
            im["xref"],
            im["width"],
            im["height"],
            not im.get("has-mask", False)
            and im["xref"] not in masks
            and _supported(im["colorspace"], im.get("cs-name") or ""),
        )
        for im in images
    ]


def mosaic(page: pdf.Page, tiles: list[Tile], win: Polygon) -> tuple[RGB, float, Points]:
    if not 1 <= len(tiles) <= 16 or sum(t.width * t.height for t in tiles) > 64_000_000:
        raise Hold("tile_budget")
    k = max(2.0, max(t.rate for t in tiles))
    x, y, u, v = win.bounds
    w, h = math.ceil((u - x) * k), math.ceil((v - y) * k)
    if k > 4.5 or w * h > 2_000_000:
        raise Hold("extent")
    remaining = win
    for i, tile in enumerate(tiles):
        area = win.intersection(box(*tile.bounds))
        # У соседних вставок границы MuPDF (float32) могут различаться на
        # один шаг представления. Дважды покрытый центр запрещён и в этом случае.
        for previous in tiles[:i]:
            overlap = area.intersection(box(*previous.bounds))
            if overlap.area > 0:
                left, top, right, bottom = overlap.bounds
                if right > np.nextafter(
                    np.float32(left), np.float32(np.inf)
                ) and bottom > np.nextafter(np.float32(top), np.float32(np.inf)):
                    raise Hold("overlap_tile")
        remaining = remaining.difference(area)
    if not remaining.is_empty:
        raise Hold("seam_gap")
    cols = x + (np.arange(w) + 0.5) / k
    rows = y + (np.arange(h) + 0.5) / k
    rgb = np.full((h, w, 3), 255, np.uint8)
    centers = np.full((h, w, 2), np.nan)
    for tile in tiles:
        x0, y0, x1, y1 = tile.bounds
        ix = np.flatnonzero((cols >= x0) & (cols < x1))
        iy = np.flatnonzero((rows >= y0) & (rows < y1))
        if not len(ix) or not len(iy):
            continue
        raw = tile.read(page)
        a, b, c, d, dx, dy = tile.transform
        matrix = np.array([[a, b], [c, d]])
        inverse = np.linalg.inv(matrix)
        size = np.array([tile.width, tile.height])
        for start in range(0, len(iy), 128):
            band = iy[start : start + 128]
            region = np.ix_(band, ix)
            if np.isfinite(centers[region]).any():
                raise Hold("overlap_tile")
            xy = np.stack(np.meshgrid(cols[ix], rows[band]), axis=-1)
            index = np.floor(((xy - [dx, dy]) @ inverse) * size).astype(int)
            if (index < 0).any() or (index >= size).any():
                raise Hold("tile_index")
            rgb[region] = raw[index[:, :, 1], index[:, :, 0]]
            centers[region] = ((index + 0.5) / size) @ matrix + [dx, dy]
    return rgb, k, centers


def visible(page: pdf.Page, centers: Points, clip: pdf.Rect, zoom: int) -> RGB:
    if not np.isfinite(centers).all() or clip.get_area() * zoom**2 > 32_000_000:
        raise Hold("render_budget")
    scale = pdf.Matrix(zoom, zoom)
    pix = page.get_pixmap(matrix=scale, clip=clip * page.rotation_matrix, alpha=False)
    a, b, c, d, x, y = page.rotation_matrix * scale
    pos = centers @ np.array([[a, b], [c, d]]) + [x - pix.x, y - pix.y]
    col, row = np.floor(pos).astype(int).T
    if min(col.min(), row.min()) < 0 or col.max() >= pix.width or row.max() >= pix.height:
        raise Hold("outside_render")
    raw = np.frombuffer(pix.samples_mv, np.uint8).reshape(pix.height, pix.width, 3)
    return np.asarray(raw[row, col], dtype=np.uint8)
