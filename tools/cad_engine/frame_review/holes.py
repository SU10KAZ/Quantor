"""Примерка прямоугольника по внутренней грани непрерывного штриха."""

import math

import numpy as np
import pymupdf as pdf
from numpy.typing import NDArray
from shapely import Polygon, box, contains_xy
from shapely.affinity import affine_transform, rotate

from .pixels import RGB, Hold, Tile, mosaic, visible

type Rect = tuple[int, int, int, int]


def _side(gray: RGB, position: float, left: float, right: float) -> int:
    start, stop = math.ceil(left + 8), math.floor(right - 8)
    if stop - start < 8:
        raise Hold("short")
    dark = (gray[:, start:stop] < 80).all(axis=1)
    changes = np.diff(np.r_[False, dark, False].astype(np.int8))
    runs = [
        (int(a), int(b))
        for a, b in zip(np.flatnonzero(changes == 1), np.flatnonzero(changes == -1), strict=True)
        if abs(b - position) <= 8
    ]
    if not runs:
        raise Hold("broken_side")
    if len(runs) == 2:
        # У стенки между штрихами допустимы только заливка и штриховка.
        (_, outer), (inner, edge) = runs
        band = gray[outer:inner, start:stop]
        if (
            len(band) >= 2
            and np.all((band < 80) | ((band >= 205) & (band <= 243)))
            and np.mean(band >= 205) >= 0.85
            and np.mean(gray[edge, start:stop] > 249) >= 0.90
        ):
            runs = runs[1:]
    if len(runs) != 1:
        raise Hold("competing_side")
    a, b = runs[0]
    if not 2 <= b - a <= 6:
        raise Hold("width")
    return b


def _ring(rect: Rect, rgb: RGB) -> NDArray[np.bool_]:
    left, top, right, bottom = rect
    mask = np.zeros(rgb.shape[:2], dtype=bool)
    mask[top - 2 : bottom + 2, left - 2 : right + 2] = True
    mask[top:bottom, left:right] = False
    for y in (top - 2, bottom + 1):
        mask[y, [left - 2, right + 1]] = False
    return mask


def inspect(rgb: RGB, old: Polygon) -> Rect:
    if rgb.ndim != 3 or rgb.shape[2] != 3 or rgb.dtype != np.uint8 or rgb.size > 6_000_000:
        raise Hold("raster")
    if old.is_empty or not old.is_valid or old.interiors or old.area <= 0:
        raise Hold("shape")
    x, y, u, v = old.bounds
    h, w = rgb.shape[:2]
    if min(x, y, w - u, h - v) < 16:
        raise Hold("border")
    gray = rgb.max(axis=2)
    if (gray - rgb.min(axis=2)).max() > 3:
        raise Hold("color")
    top = _side(gray, y, x, u)
    bottom = h - _side(gray[::-1], h - v, x, u)
    left = _side(gray.T, x, y, v)
    right = w - _side(gray.T[::-1], w - u, y, v)
    rect = left, top, right, bottom
    if min(right - left, bottom - top) < 20:
        raise Hold("short")
    if not np.all(gray[_ring(rect, rgb)] < 80):
        raise Hold("broken_corner")
    white = rgb[top:bottom, left:right].min(axis=2) > 249
    if white.mean() < 0.90 or any(
        side.mean() < 0.20 for side in (white[0], white[-1], white[:, 0], white[:, -1])
    ):
        raise Hold("interior")
    if any((~white).all(axis=axis).any() for axis in (0, 1)):
        raise Hold("divider")
    return rect


def _backed(strip: RGB) -> bool:
    first = np.argmax(strip >= 80, axis=0)
    tone = strip[first, np.arange(strip.shape[1])]
    return bool(np.any((first >= 2) & (tone >= 205) & (tone <= 243)))


def check_material(rgb: RGB, old: Polygon, rect: Rect) -> bool:
    """Вернуть конфликт с чернилами. Промежуточный тон — обязательный отказ."""
    left, top, right, bottom = rect
    gray = rgb.max(axis=2)
    rays = (
        gray[top - 7 : top, left:right][::-1],
        gray[bottom : bottom + 7, left:right],
        gray[top:bottom, left - 7 : left].T[::-1],
        gray[top:bottom, right : right + 7].T,
    )
    inside = rgb[top:bottom, left:right]
    y, x = np.nonzero(inside.min(axis=2) <= 249)
    if not all(map(_backed, rays)) or np.any(inside[y, x].max(axis=1) >= 80):
        raise Hold("material")
    return bool(np.any(~contains_xy(old, left + x + 0.5, top + y + 0.5)))


def propose(
    page: pdf.Page,
    images: list[Tile],
    cut: Polygon,
    frame: Polygon,
    blocked: list[Polygon],
) -> tuple[Polygon, list[str]]:
    x, y, u, v = cut.bounds
    win = box(x - 6, y - 6, u + 6, v + 6)
    if win.area * 4.5**2 > 2_000_000:
        raise Hold("extent")
    if any(win.intersects(z) for z in blocked):
        raise Hold("excluded")
    tiles = [t for t in images if win.intersects(box(*t.bounds))]
    rgb, k, centers = mosaic(page, tiles, win)
    a, b = win.bounds[:2]
    old = affine_transform(cut, [k, 0, 0, k, -a * k, -b * k])
    rect = inspect(rgb, old)
    left, top, right, bottom = rect
    trial = box(a + left / k, b + top / k, a + right / k, b + bottom / k)
    # Как в frame-hole.ts: обе доли проверяем в исходных PDF pt. На границе
    # 80% переход в пиксели и поворот растра могут изменить округление площади.
    intersection = trial.intersection(cut).area
    overlaps = 5 * intersection >= 4 * max(cut.area, trial.area)
    if not overlaps:
        raise Hold("overlap")
    risks = ["ink"] if check_material(rgb, old, rect) else []
    if not frame.contains_properly(trial):
        raise Hold("outside")
    if trial.symmetric_difference(cut).area <= 1e-12 * (trial.area + cut.area):
        raise Hold("unchanged")
    support = trial.envelope.buffer(2 / k).envelope
    sources = [box(*t.bounds) for t in tiles if box(*t.bounds).intersects(support)]
    if len(sources) != 1 or not sources[0].covers(support):
        risks.append("seam")
    h, w = rgb.shape[:2]
    for i, shift in enumerate(((0, w), (w, h), (h, 0)), 1):
        transform = [1, 0, 0, 1, *shift]
        turned = affine_transform(rotate(old, -90 * i, origin=(0, 0)), transform)
        expected = affine_transform(rotate(box(*rect), -90 * i, origin=(0, 0)), transform)
        if not expected.equals(box(*inspect(np.rot90(rgb, i), turned))):
            raise Hold("rotation")
    ring = _ring(rect, rgb)
    for zoom in (12, 24):
        pixels = visible(page, centers[ring], pdf.Rect(win.bounds), zoom)
        if not np.array_equal(pixels, rgb[ring]):
            raise Hold("visibility")
    return trial, risks
