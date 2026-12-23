"""Офлайн-сверка плотных растров при отказе локальной обводки КР."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pymupdf
from cad_monolith import page_cache
from cad_monolith.axes import Window
from cad_monolith.geom import poly_rings
from cad_monolith.geometry_source import MIN_TILE, probe
from cad_monolith.params import Params, load_params
from cad_monolith.plan_masks import MaskProfile
from cad_monolith.profile import apply_profile
from cad_monolith.raster_tiles import _mask_to_polygons, _morph_close
from cad_monolith.slab_pixels import Palette
from cad_monolith.version import GENERATOR_VERSION, SCHEMA
from monolith_view_masks import RasterLimit, View, process, window
from numpy.typing import NDArray
from outline_ring_paths import COLOR_OVER_FILL, ring_paths
from outline_strokes import FILL, INK, Bounds, owners, survey
from PIL import Image
from shapely.errors import ShapelyError
from shapely.geometry import Polygon

GAP = 3
# Отдельная карта происхождения GAP. Цвет на рендере не доказывает
# назначение надписи или линии и не разрешает заполнять разрыв.
SOURCE_GAP = 1
OTHER_OVER_FILL = 3
MAX_RINGS = 4096
MAX_VERTICES = 200_000
MAX_TEXT_SAMPLES = 300_000
MAX_TEXT_BOXES = 16_384
MAX_TEXT_COMPARISONS = 10_000_000


def classify(
    tiles: NDArray[np.uint8],
    visible: NDArray[np.uint8],
    profile: MaskProfile,
    kernel: int,
    excluded: list[tuple[int, int, int, int]],
) -> NDArray[np.uint8]:
    """Коды рабочей сетки. Даже на стыке тайлов белый пиксель остаётся пустым."""
    return _classify(tiles, visible, profile, kernel, excluded)[0]


def _classify(
    tiles: NDArray[np.uint8],
    visible: NDArray[np.uint8],
    profile: MaskProfile,
    kernel: int,
    excluded: list[Bounds],
) -> tuple[NDArray[np.uint8], NDArray[np.intp] | None]:
    """Коды и индексы цветных наложений шире и уже ядра. None — исчерпан бюджет."""
    palette = Palette(profile.gray_min, profile.gray_max, profile.chroma)
    raw = palette.select(tiles)
    for x, y, u, v in excluded:
        raw[y:v, x:u] = False
    dark = np.zeros_like(raw)
    color: list[NDArray[np.intp]] = []
    remaining = MAX_TEXT_SAMPLES
    for y in range(0, len(raw), 128):
        band = slice(y, y + 128)
        patch = tiles[band]
        red, green, blue = patch.transpose(2, 0, 1)
        high = np.maximum(np.maximum(red, green), blue)
        low = np.minimum(np.minimum(red, green), blue)
        # Штрихи PDF над заливкой не вырезают её, белая накладка имеет приоритет.
        dark[band] = (
            (high < profile.gray_min) & (high <= 128) & (high - low <= profile.chroma)
        )
        if visible is not tiles:
            top = visible[band]
            red, green, blue = top.transpose(2, 0, 1)
            top_high = np.maximum(np.maximum(red, green), blue)
            keep = palette.select(top) | (top_high < profile.gray_min)
            # Не храним ещё одну карту площадью до 100 Мп ради редких надписей.
            if remaining >= 0:
                lost = raw[band] & ~keep
                if lost.any():
                    top_low = np.minimum(np.minimum(red, green), blue)
                    lost &= top_high - top_low > profile.chroma
                    count = int(np.count_nonzero(lost))
                    remaining -= count
                    if remaining < 0:
                        color.clear()
                    elif count:
                        color.append(np.flatnonzero(lost) + y * raw.shape[1])
            raw[band] &= keep
            dark[band] &= top_high <= profile.gray_max

    # Закрытие задаёт только область поиска. Без опоры за рамкой нельзя
    # продолжать заливку до края вида, поэтому поля дополняем пустотой.
    r = kernel // 2
    if not r:
        raise ValueError("insufficient_resolution")
    gaps = _morph_close(np.pad(raw, r), kernel)[r:-r, r:-r] & ~raw
    for x, y, u, v in excluded:
        gaps[y:v, x:u] = False
    codes = raw.astype(np.uint8)
    codes[gaps] = GAP
    codes[gaps & dark] = INK
    if remaining < 0:
        return codes, None
    return codes, np.concatenate(color) if color else np.empty(0, dtype=np.intp)


def envelopes(codes: NDArray[np.uint8]) -> list[Polygon]:
    """Точный контур гипотезы в пикселях. Исходная заливка доступна по коду FILL."""
    mask = (codes == FILL) | (codes == INK)
    parts = _mask_to_polygons(mask, 0, 0, 1, min_px=1, simplify_pt=0)
    if not parts or sum(1 + len(p.interiors) for p in parts) > MAX_RINGS:
        raise ValueError("ink_ring_budget")
    if any(not p.is_valid for p in parts) or sum(
        p.area for p in parts
    ) != np.count_nonzero(mask):
        raise ValueError("ink_geometry_mismatch")
    if (
        sum(len(r.coords) for p in parts for r in (p.exterior, *p.interiors))
        > MAX_VERTICES
    ):
        raise ValueError("ink_vertex_budget")
    return parts


def _gap_sources(
    codes: NDArray[np.uint8],
    tiles: NDArray[np.uint8],
    visible: NDArray[np.uint8],
    profile: MaskProfile,
) -> NDArray[np.uint8]:
    """Сопоставить только узкие разрывы с их пикселями до наложений PDF."""
    palette = Palette(profile.gray_min, profile.gray_max, profile.chroma)
    sources = np.zeros_like(codes)
    rows = max(1, 1_048_576 // codes.shape[1])
    for y in range(0, len(codes), rows):
        band = slice(y, y + rows)
        gaps = codes[band] == GAP
        if not gaps.any():
            continue
        pixels = tiles[band][gaps]
        fill = palette.select(pixels[:, None, :])[:, 0]
        color = np.ptp(visible[band][gaps], axis=1) > profile.chroma
        labels = np.full(len(fill), SOURCE_GAP, dtype=np.uint8)
        labels[fill] = OTHER_OVER_FILL
        labels[fill & color] = COLOR_OVER_FILL
        sources[band][gaps] = labels
    return sources


def _write_map(output: Path, codes: NDArray[np.uint8], palette: list[int]) -> str:
    image = Image.fromarray(codes)
    image.putpalette(palette)
    with output.open("xb") as stream:
        image.save(stream, format="PNG", bits=2)
    with output.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _samples(
    origin: float, rate: float, size: int, low: float, high: float, pixels: int
) -> tuple[slice, NDArray[np.intp]]:
    """Полуинтервал по центрам отсчётов. Общая кромка имеет один и тот же индекс."""
    start = max(0, math.ceil((low - origin) * rate - 0.5))
    stop = min(size, math.ceil((high - origin) * rate - 0.5))
    centers = (np.arange(start, stop) + 0.5) / rate + (origin - low)
    indices = np.floor(centers * pixels / (high - low)).astype(np.intp)
    return slice(start, stop), indices.clip(0, pixels - 1)


def _source_rect(
    images: list[page_cache.Record], win: Window, rate: float, rect: Bounds
) -> dict[str, object] | None:
    """Границы исходных пикселей, только если все центры принадлежат одной вставке."""
    x, y, u, v = rect
    left, top = win[0] + (x + 0.5) / rate, win[1] + (y + 0.5) / rate
    right, bottom = win[0] + (u - 0.5) / rate, win[1] + (v - 0.5) / rate
    for tile in images:
        a, b, c, d = tile["bbox"]
        if not (a <= left <= right < c and b <= top <= bottom < d):
            continue
        nx, ny = tile["width"], tile["height"]
        if tile["transform"][0] == 0:
            nx, ny = ny, nx
        dx, dy = (c - a) / nx, (d - b) / ny
        bounds = (
            a + math.floor((left - a) / dx) * dx,
            b + math.floor((top - b) / dy) * dy,
            a + (math.floor((right - a) / dx) + 1) * dx,
            b + (math.floor((bottom - b) / dy) + 1) * dy,
        )
        # Обратная проекция обязана дать ровно исходный набор центров.
        pixels = tuple(
            math.ceil((value - win[i % 2]) * rate - 0.5)
            for i, value in enumerate(bounds)
        )
        if pixels != rect or any(
            other is not tile
            and pymupdf.Rect(other["bbox"]).intersects(pymupdf.Rect(bounds))
            for other in images
        ):
            return None
        return {"xref": tile["xref"], "bounds_pt": bounds}
    return None


def _white_rects(
    page: pymupdf.Page,
    win: Window,
    rate: float,
    tiles: NDArray[np.uint8],
    codes: NDArray[np.uint8],
    parts: list[Polygon],
) -> list[dict[str, object]]:
    """Адреса белых пикселей чистой мозаики. Кольца рабочей сетки не меняем."""
    images = page_cache.images(page, xrefs=True)
    if len(images) * sum(len(p.interiors) for p in parts) > 200_000:
        return []
    result: list[dict[str, object]] = []
    h, w = codes.shape
    budget = h * w
    for part, shape in enumerate(parts):
        for index, ring in enumerate(shape.interiors, 1):
            x, y, u, v = map(int, ring.bounds)
            area = (u - x) * (v - y)
            if not (0 < x < u < w and 0 < y < v < h) or Polygon(ring).area != area:
                continue
            budget -= area
            if budget < 0:
                return []
            if not (
                np.all(codes[y - 1, x:u] == FILL)
                and np.all(codes[v, x:u] == FILL)
                and np.all(codes[y:v, x - 1] == FILL)
                and np.all(codes[y:v, u] == FILL)
                and tiles[y:v, x:u].min() == 255
            ):
                continue
            source = _source_rect(images, win, rate, (x, y, u, v))
            if source is not None:
                result.append({"part": part, "ring": index, **source})
    return result


def _stroke_review(
    codes: NDArray[np.uint8],
    kernel: int,
    parts: list[Polygon],
    images: list[page_cache.Record],
    win: Window,
    rate: float,
) -> dict[str, object]:
    """Спорные варианты вырезов отдельно от колец. Частичный список не выдаём."""
    rings = sum(1 + len(p.interiors) for p in parts)
    vertices = sum(len(r.coords) for p in parts for r in (p.exterior, *p.interiors))
    limit = min(MAX_RINGS - rings, (MAX_VERTICES - vertices) // 5)
    try:
        result = survey(codes, kernel, limit)
        indices = owners(parts, result.isolated)
    except (ValueError, ShapelyError) as exc:
        return {"hold": str(exc)[:100]}
    alternatives = []
    for part, rect in zip(indices, result.isolated, strict=True):
        source = None
        if images and len(images) * len(indices) <= 200_000:
            source = _source_rect(images, win, rate, rect)
        alternatives.append({"part": part, "bounds_px": rect, "source": source})
    return {
        "aligned": result.aligned,
        "crowded": result.crowded,
        "clipped": result.clipped,
        "alternatives": alternatives,
    }


def _supported_tile_colorspace(tile: dict[str, object]) -> bool:
    """Допускать только серый и RGB-растр (включая встроенный ICCBased Gray/RGB)."""
    cs_name = tile.get("cs-name")
    components = tile.get("colorspace")
    if components == 1:
        return cs_name == "DeviceGray" or (
            isinstance(cs_name, str) and cs_name.startswith("ICCBased(Gray,")
        )
    if components == 3:
        return cs_name == "DeviceRGB" or (
            isinstance(cs_name, str) and cs_name.startswith("ICCBased(RGB,")
        )
    return False


def _runs(indices: NDArray[np.intp]) -> list[tuple[slice, slice]]:
    """Разбить исходные индексы на непрерывные интервалы без округлений."""
    breaks = np.flatnonzero(np.diff(indices) != 1)
    if not indices.size or breaks.size > 63:
        return []
    runs = []
    start = 0
    for stop in [*(breaks + 1).tolist(), len(indices)]:
        first = int(indices[start])
        runs.append((slice(start, stop), slice(first, first + stop - start)))
        start = stop
    return runs


def registered_tiles(
    doc: pymupdf.Document, page: pymupdf.Page, win: Window
) -> tuple[NDArray[np.uint8], float, int]:
    """Читать каждый отсчёт из исходного тайла, без округления его ширины отдельно от начала."""
    tiles: list[tuple[int, pymupdf.Rect, bool, bool, bool, int, int]] = []
    source_pixels = 0
    rate = 2.0
    for tile in page_cache.images(page, xrefs=True):
        rect = pymupdf.Rect(tile["bbox"])
        if min(rect.width, rect.height) < MIN_TILE or not rect.intersects(
            pymupdf.Rect(win)
        ):
            continue
        if not tile["xref"] or tile["has-mask"] or not _supported_tile_colorspace(tile):
            raise ValueError("unsupported_ink_tile")
        a, b, c, d, _, _ = tile["transform"]
        transpose = a == d == 0 and b * c != 0
        if not transpose and not (b == c == 0 and a * d != 0):
            raise ValueError("skewed_tile")
        width, height = tile["width"], tile["height"]
        if transpose:
            width, height = height, width
        rate = max(rate, width / rect.width, height / rect.height)
        source_pixels += width * height
        if (
            rate > 4.5
            or width * height > 100_000_000
            or source_pixels > 200_000_000
            or len(tiles) >= 4096
        ):
            raise ValueError("ink_tile_budget")
        tiles.append(
            (
                tile["xref"],
                rect,
                transpose,
                (c if transpose else a) < 0,
                (b if transpose else d) < 0,
                width,
                height,
            )
        )
    x, y, u, v = win
    w, h = math.ceil((u - x) * rate), math.ceil((v - y) * rate)
    if not tiles or max(w, h) > 100_000 or w * h > 100_000_000:
        raise ValueError("ink_extent_budget")
    rgb = np.full((h, w, 3), 255, dtype=np.uint8)
    assigned = np.zeros((h, w), dtype=bool)
    resampled = 0
    for xref, box, swap, flip_x, flip_y, nx, ny in tiles:
        sx, cols = _samples(x, rate, w, box.x0, box.x1, nx)
        sy, rows = _samples(y, rate, h, box.y0, box.y1, ny)
        if not len(cols) or not len(rows):
            continue
        if assigned[sy, sx].any():
            raise ValueError("overlapping_ink_tiles")
        assigned[sy, sx] = True
        pix = pymupdf.Pixmap(doc, xref)
        if pix.alpha or pix.n not in (1, 3):
            raise ValueError("unsupported_ink_tile")
        pixels = np.frombuffer(pix.samples_mv, dtype=np.uint8).reshape(
            pix.height, pix.width, pix.n
        )
        if swap:
            pixels = pixels.transpose(1, 0, 2)
        if pixels.shape[:2] != (ny, nx):
            raise ValueError("different_tile_geometry")
        if flip_x:
            pixels = pixels[:, ::-1]
        if flip_y:
            pixels = pixels[::-1]
        if np.any(np.diff(cols) == 0) or np.any(np.diff(rows) == 0):
            resampled += 1
        # При редких повторах строк и столбцов копируем те же отсчёты
        # прямоугольниками. Для сложной пересборки оставляем исходный путь.
        xs, ys = _runs(cols), _runs(rows)
        if 0 < len(xs) * len(ys) <= 64:
            for dest_y, src_y in ys:
                for dest_x, src_x in xs:
                    rgb[sy, sx][dest_y, dest_x] = pixels[src_y, src_x]
            del pixels, pix
            continue
        for i in range(0, len(rows), 128):
            band = rows[i : i + 128]
            rgb[sy.start + i : sy.start + i + len(band), sx] = pixels[
                band[:, None], cols
            ]
        del pixels, pix
    return rgb, rate, resampled


def _overlay_bounds(page: pymupdf.Page) -> list[Window] | None:
    """Где поверх тайлов может быть краска. При неизвестной видимости сверяем всё."""
    doc = page.parent
    if (
        doc is None
        or doc.xref_get_key(page.xref, "Resources")[0] not in {"xref", "dict"}
        or doc.xref_get_key(page.xref, "Resources/ExtGState")[0] != "null"
        or page.get_xobjects()
        or any(
            item["type"] in {"clip", "group"}
            for item in page_cache.drawings(page, extended=True)
        )
    ):
        return None
    images = page_cache.images(page, xrefs=True)
    if any(
        min(pymupdf.Rect(t["bbox"]).width, pymupdf.Rect(t["bbox"]).height) < MIN_TILE
        or t["has-mask"]
        for t in images
    ):
        return None
    bounds: list[Window] = []
    count = 0
    for kind, rect in page.get_bboxlog():
        if kind == "fill-image":
            count += 1
        elif (
            kind in {"stroke-path", "fill-path", "fill-text", "stroke-text"}
            and len(bounds) < 4096
        ):
            bounds.append(rect)
        else:
            return None
    return bounds if count == len(images) else None


@dataclass(frozen=True)
class _RenderBuffer:
    """У samples_mv нет владельца. Держим Pixmap до освобождения буфера NumPy."""

    pix: pymupdf.Pixmap

    def __buffer__(self, flags: int) -> memoryview:
        samples: memoryview = self.pix.samples_mv
        return samples.toreadonly()


def _render(
    page: pymupdf.Page, win: Window, rate: float, h: int, w: int
) -> NDArray[np.uint8]:
    clip = pymupdf.Rect(win) * page.rotation_matrix
    matrix = page.derotation_matrix * pymupdf.Matrix(
        rate, 0, 0, rate, -win[0] * rate, -win[1] * rate
    )
    pix = page.get_displaylist(annots=False).get_pixmap(
        matrix=matrix, clip=clip, alpha=False
    )
    # MuPDF округляет почти целое значение вниз. Допускаем только недостающую
    # неполную последнюю строку/колонку, уже исключённую из области проверки.
    if (
        pix.x
        or pix.y
        or pix.n != 3
        or not math.floor((win[2] - win[0]) * rate) <= pix.width <= w
        or not math.floor((win[3] - win[1]) * rate) <= pix.height <= h
    ):
        raise ValueError("unregistered_raster")
    visible = np.frombuffer(memoryview(_RenderBuffer(pix)), dtype=np.uint8).reshape(
        pix.height, pix.width, 3
    )
    if visible.shape[:2] != (h, w):
        visible = np.pad(
            visible,
            ((0, h - pix.height), (0, w - pix.width), (0, 0)),
            constant_values=255,
        )
    return visible


def _visible_overlay(
    page: pymupdf.Page, win: Window, rate: float, tiles: NDArray[np.uint8]
) -> NDArray[np.uint8]:
    """Вне наложений повторный рендер может сдвинуть шов относительно родных пикселей."""
    bounds = _overlay_bounds(page)
    if bounds == []:
        return tiles
    h, w = tiles.shape[:2]
    visible = _render(page, win, rate, h, w)
    if bounds is None:
        return visible
    # Оставляем запас на сглаживание и ограничиваем сумму площадей копирования.
    result = tiles.copy()
    budget = h * w
    for x, y, u, v in bounds:
        left, top = (
            max(0, math.floor((x - win[0]) * rate) - 1),
            max(0, math.floor((y - win[1]) * rate) - 1),
        )
        right, bottom = (
            min(w, math.ceil((u - win[0]) * rate) + 1),
            min(h, math.ceil((v - win[1]) * rate) + 1),
        )
        if left >= right or top >= bottom:
            continue
        budget -= (right - left) * (bottom - top)
        if budget < 0:
            return visible
        result[top:bottom, left:right] = visible[top:bottom, left:right]
    return result


@dataclass(frozen=True)
class _ColorSamples:
    indices: NDArray[np.intp]
    original: NDArray[np.uint8]
    visible: NDArray[np.uint8]


def _text_delta(
    doc: pymupdf.Document,
    page: pymupdf.Page,
    win: Window,
    rate: float,
    samples: _ColorSamples,
    shape: tuple[int, int],
) -> NDArray[np.uint8]:
    """Только цветные наложения над заливкой, исчезнувшие без текста PDF."""
    h, w = shape
    rows, cols = np.divmod(samples.indices, w)
    inside = np.zeros(len(rows), dtype=bool)
    graphics = []
    budget = MAX_TEXT_COMPARISONS
    count = 0
    log = page.get_bboxlog()
    for kind, rect in log:
        if kind not in {"fill-text", "stroke-text"}:
            graphics.append((kind, rect))
            continue
        count += 1
        if count > MAX_TEXT_BOXES:
            raise ValueError("ink_text_budget")
        x, y, u, v = (
            math.ceil((value - win[i % 2]) * rate - 0.5) for i, value in enumerate(rect)
        )
        # Один блок PDF может охватывать весь план. Отсчёты уже упорядочены
        # по строкам, поэтому сверяем только попавшие в диапазон блока.
        start, stop = np.searchsorted(rows, (y, v))
        budget -= int(stop - start)
        if budget < 0:
            raise ValueError("ink_text_budget")
        band = cols[start:stop]
        inside[start:stop] |= (band >= x) & (band < u)
    if not inside.any():
        raise ValueError("no_color_under_text")
    rows, cols = rows[inside], cols[inside]
    # Не удаляем текст по прямоугольникам на растре: под буквами могут
    # проходить белая линия, цветная выноска или щель исходного тайла.
    with pymupdf.open() as copy:
        copy.insert_pdf(
            doc,
            from_page=page.number,
            to_page=page.number,
            links=False,
            annots=False,
            widgets=False,
        )
        clean = copy[0]
        # При переносе между документами может поменяться видимость слоёв.
        if clean.get_bboxlog() != log or not np.array_equal(
            _render(clean, win, rate, h, w)[rows, cols], samples.visible[inside]
        ):
            raise ValueError("ink_page_copy_changed")
        clean.add_redact_annot(
            clean.rect * clean.derotation_matrix, fill=False, cross_out=False
        )
        # В PyMuPDF 0 означает сохранить изображения и пути, удалить текст.
        if not clean.apply_redactions(images=0, graphics=0, text=0):
            raise ValueError("ink_text_removal_failed")
        clean = copy.reload_page(clean)
        if (
            clean.rotation != page.rotation
            or clean.rect != page.rect
            or clean.cropbox != page.cropbox
            or clean.get_bboxlog() != graphics
        ):
            raise ValueError("ink_graphics_changed")
        rgb = _render(clean, win, rate, h, w)[rows, cols]
    delta = np.zeros(shape, dtype=np.uint8)
    delta[rows, cols] = np.all(rgb == samples.original[inside], axis=1)
    if not delta.any():
        raise ValueError("no_matching_text_pixels")
    return delta


def _text_alternative(
    doc: pymupdf.Document,
    page: pymupdf.Page,
    win: Window,
    rate: float,
    samples: _ColorSamples,
    codes: NDArray[np.uint8],
    sources: NDArray[np.uint8],
    output: Path,
) -> dict[str, object]:
    """Отдельная гипотеза с теми же лимитами; базовые карты не меняются."""
    try:
        delta = _text_delta(doc, page, win, rate, samples, codes.shape)
        alternate = codes.copy()
        alternate[delta != 0] = FILL
        parts = envelopes(alternate)
    except pymupdf.mupdf.FzErrorBase:
        return {"hold": "ink_text_render_failed"}
    except (ArithmeticError, RuntimeError, ValueError, ShapelyError) as exc:
        return {"hold": str(exc)[:100]}
    path = output.with_suffix(".text.png")
    # 1 — узкий разрыв, 2 — область шире ядра или у внешней границы.
    delta[(delta != 0) & (codes == 0)] = 2
    return {
        "review_only": True,
        "map": path.name,
        "map_sha256": _write_map(
            path, delta, [255, 255, 255, 12, 136, 88, 30, 70, 180]
        ),
        "restored_px": int(np.count_nonzero(delta)),
        "outside_gaps_px": int(np.count_nonzero(delta == 2)),
        "envelopes_px": [poly_rings(p) for p in parts],
        "path_review": ring_paths(page, parts, sources, delta, win, rate),
    }


def _inspect(
    doc: pymupdf.Document,
    page: pymupdf.Page,
    params: Params,
    win: Window,
    exclusions: list[list[float]],
    k: float,
    output: Path,
) -> dict[str, object]:
    source = probe(page, win)
    if source.source not in {"tiles", "mixed", "single_raster"} or (
        source.unsupported or source.invalid_light_fills or source.paints
    ):
        raise ValueError("unsupported_ink_source")
    tiles, rate, resampled = registered_tiles(doc, page, win)
    x, y = win[:2]
    profile = MaskProfile.from_params(params)
    radius = min(
        math.ceil(rate * max(params.nums("slab_pens_primary"))),
        math.floor(50 * rate / k),
    )
    kernel = min(profile.close_px, 2 * radius + 1)
    height, width = tiles.shape[:2]
    excluded = []
    for bounds in exclusions:
        left, top, right, bottom = window(page, bounds)
        if left < win[2] and top < win[3] and right > x and bottom > y:
            excluded.append(
                (
                    max(0, math.floor((left - x) * rate)),
                    max(0, math.floor((top - y) * rate)),
                    min(width, math.ceil((right - x) * rate)),
                    min(height, math.ceil((bottom - y) * rate)),
                )
            )
    # Неполные пиксели на дальней границе выходят за разрешённое окно.
    full_w, full_h = math.floor((win[2] - x) * rate), math.floor((win[3] - y) * rate)
    excluded.extend([(full_w, 0, width, height), (0, full_h, width, height)])
    visible = _visible_overlay(page, win, rate, tiles)
    overlay = visible is not tiles
    codes, indices = _classify(tiles, visible, profile, kernel, excluded)
    if not np.any(codes == INK):
        raise ValueError("no_dark_gaps")
    sources = _gap_sources(codes, tiles, visible, profile)
    clean_tiles = tiles if not overlay and not exclusions else None
    samples = None
    if indices is not None and indices.size:
        samples = _ColorSamples(
            indices, tiles.reshape(-1, 3)[indices], visible.reshape(-1, 3)[indices]
        )
    del visible, tiles
    # Большое число колец не разрешает терять малые вырезы. Карту можно
    # проверить независимо от полигонов, не повышая лимит векторизации.
    geometry: dict[str, object]
    try:
        parts = envelopes(codes)
    except ValueError as exc:
        if str(exc) not in {"ink_ring_budget", "ink_vertex_budget"}:
            raise
        geometry = {"review_hold": str(exc)}
    else:
        geometry = {"envelopes_px": [poly_rings(p) for p in parts]}
        if clean_tiles is not None:
            geometry["source_white_rects"] = _white_rects(
                page, win, rate, clean_tiles, codes, parts
            )
        geometry["stroke_review"] = _stroke_review(
            codes,
            kernel,
            parts,
            page_cache.images(page, xrefs=True) if clean_tiles is not None else [],
            win,
            rate,
        )
    if "review_hold" in geometry and (indices is None or samples is not None):
        geometry["text_alternative"] = (
            _text_alternative(doc, page, win, rate, samples, codes, sources, output)
            if samples is not None
            else {"hold": "ink_text_budget"}
        )
    del clean_tiles
    digest = _write_map(
        output, codes, [255, 255, 255, 160, 207, 240, 218, 91, 20, 187, 72, 179]
    )
    source_path = output.with_suffix(".gaps.png")
    source_digest = _write_map(
        source_path, sources, [255, 255, 255, 140, 50, 151, 0, 115, 160, 166, 90, 0]
    )
    return {
        "window_pt": win,
        "px_per_pt": rate,
        "kernel_px": kernel,
        "render_checked": overlay,
        "resampled_tiles": resampled,
        "fill_px": int(np.count_nonzero(codes == FILL)),
        "uncertain_ink_px": int(np.count_nonzero(codes == INK)),
        "preserved_gap_px": int(np.count_nonzero(codes == GAP)),
        "map": output.name,
        "map_sha256": digest,
        "gap_sources": {
            "map": source_path.name,
            "map_sha256": source_digest,
            "source_gap_px": int(np.count_nonzero(sources == SOURCE_GAP)),
            "color_over_fill_px": int(np.count_nonzero(sources == COLOR_OVER_FILL)),
            "other_over_fill_px": int(np.count_nonzero(sources == OTHER_OVER_FILL)),
        },
        **geometry,
    }


def inspect_page(
    doc: pymupdf.Document,
    page: pymupdf.Page,
    params: Params,
    views: list[View],
    exclusions: list[list[float]],
    kind: str,
    dest: Path,
) -> dict[str, object]:
    """Второй проход только после проверок масштаба, без удержания стека первого."""
    if kind not in {"foundation", "horizontal"}:
        return {"skip": "not_slab_plan"}
    try:
        process(doc, page, params, views, exclusions, kind, empty_sheet=False)
    except RasterLimit as limit:
        reason, roi, scales = str(limit), limit.roi, limit.scales
    except (ArithmeticError, RuntimeError, ValueError, ShapelyError) as exc:
        return {"hold": str(exc)[:100]}
    else:
        return {"skip": "regular_outline"}
    row: dict[str, object] = {"hold": reason, "roi": roi}
    if reason not in {
        "raster_component_budget",
        "raster_rect_budget",
        "raster_review_budget",
    }:
        return row
    (view,) = [v for v in views if v["roi"] == roi]
    row["scales"] = {name: scale.out() for name, scale in scales.items()}
    k = next(iter(scales.values())).mm_per_pt
    if k is None or not all(scale.confirmed for scale in scales.values()):
        raise ValueError("unconfirmed_scale")
    try:
        result = _inspect(
            doc,
            page,
            params,
            window(page, view["bounds_norm"]),
            exclusions,
            k,
            dest / f"{page.number + 1}.{roi}.png",
        )
    except (ArithmeticError, RuntimeError, ValueError, ShapelyError) as exc:
        row["review_hold"] = str(exc)[:100]
    else:
        if "review_hold" in result:
            row["review_hold"] = result.pop("review_hold")
            if "text_alternative" in result:
                row["text_alternative"] = result.pop("text_alternative")
            row["map_only"] = result
        else:
            row["review"] = result
    return row


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("pdf", "axes", "exclusions", "out"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--profile", type=Path)
    args = parser.parse_args()
    axes_blob = args.axes.read_bytes()
    axes = json.loads(axes_blob)
    excluded_blob = args.exclusions.read_bytes()
    excluded = json.loads(excluded_blob)
    params, profile = apply_profile(load_params(None), args.profile)
    with args.pdf.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if (
        axes["source"]["pdf_sha256"] != digest
        or axes["params"]["sha256"] != params.sha256
        or axes["schema"] != SCHEMA
        or axes["generator_version"] != GENERATOR_VERSION
    ):
        raise ValueError("different_input")
    pages: dict[int, dict[str, object]] = {}
    args.out.mkdir()
    with pymupdf.open(args.pdf) as doc:
        for record in axes["pages"]:
            number = record["page"]
            if (
                type(number) is not int
                or number in pages
                or not 1 <= number <= len(doc)
            ):
                raise ValueError("invalid_page")
            page = doc[number - 1]
            diag = record["diagnostics"]
            views = diag["region_candidates"]
            if (
                diag["rotation"] != page.rotation
                or diag["page_size_pt"]
                != [round(page.rect.width, 2), round(page.rect.height, 2)]
                or len({v["roi"] for v in views}) != len(views)
                or any(
                    type(v["roi"]) is not int or not 1 <= v["roi"] <= 64 for v in views
                )
            ):
                raise ValueError("different_page_geometry")
            pages[number] = {
                "rotation": page.rotation,
                **inspect_page(
                    doc,
                    page,
                    params,
                    views,
                    excluded[str(number)],
                    record["sheet"]["kind"],
                    args.out,
                ),
            }
    report = {
        "schema": "quantor.ink_review.v1",
        "review_only": True,
        "pdf_sha256": digest,
        "axes_sha256": hashlib.sha256(axes_blob).hexdigest(),
        "exclusions_sha256": hashlib.sha256(excluded_blob).hexdigest(),
        "params_sha256": params.sha256,
        "volume_profile": profile.out() if profile else None,
        "generator": GENERATOR_VERSION,
        "pages": pages,
    }
    with (args.out / "review.json").open("x", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, allow_nan=False)


if __name__ == "__main__":
    main()
