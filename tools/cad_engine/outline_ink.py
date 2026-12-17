"""Офлайн-сверка плотных растров при отказе локальной обводки КР."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path

import numpy as np
import pymupdf
from cad_monolith import page_cache
from cad_monolith.axes import Window
from cad_monolith.geom import poly_rings
from cad_monolith.geometry_source import MIN_TILE, probe
from cad_monolith.params import Params, load_params
from cad_monolith.plan_masks import MaskProfile, _visible
from cad_monolith.profile import apply_profile
from cad_monolith.raster_tiles import _mask_to_polygons, _morph_close
from cad_monolith.slab_pixels import Palette
from cad_monolith.version import GENERATOR_VERSION, SCHEMA
from monolith_view_masks import RasterLimit, View, process, window
from numpy.typing import NDArray
from PIL import Image
from shapely.errors import ShapelyError
from shapely.geometry import Polygon

FILL = 1
INK = 2
GAP = 3
MAX_RINGS = 4096
MAX_VERTICES = 200_000


def classify(
    tiles: NDArray[np.uint8],
    visible: NDArray[np.uint8],
    profile: MaskProfile,
    kernel: int,
    excluded: list[tuple[int, int, int, int]],
) -> NDArray[np.uint8]:
    """Коды рабочей сетки. Даже на стыке тайлов белый пиксель остаётся пустым."""
    palette = Palette(profile.gray_min, profile.gray_max, profile.chroma)
    raw = palette.select(tiles)
    dark = np.zeros_like(raw)
    for y in range(0, len(raw), 128):
        band = slice(y, y + 128)
        patch = tiles[band]
        red, green, blue = patch.transpose(2, 0, 1)
        high = np.maximum(np.maximum(red, green), blue)
        low = np.minimum(np.minimum(red, green), blue)
        # Штрихи PDF над заливкой не вырезают её, белая накладка имеет приоритет.
        top = visible[band]
        red, green, blue = top.transpose(2, 0, 1)
        top_high = np.maximum(np.maximum(red, green), blue)
        raw[band] &= palette.select(top) | (top_high < profile.gray_min)
        dark[band] = (
            (high < profile.gray_min)
            & (high <= 128)
            & (high - low <= profile.chroma)
            & (top_high <= profile.gray_max)
        )
    for x, y, u, v in excluded:
        raw[y:v, x:u] = False
        dark[y:v, x:u] = False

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
    return codes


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


def _samples(
    origin: float, rate: float, size: int, low: float, high: float, pixels: int
) -> tuple[slice, NDArray[np.intp]]:
    """Полуинтервал по центрам отсчётов. Общая кромка имеет один и тот же индекс."""
    start = max(0, math.ceil((low - origin) * rate - 0.5))
    stop = min(size, math.ceil((high - origin) * rate - 0.5))
    centers = (np.arange(start, stop) + 0.5) / rate + (origin - low)
    indices = np.floor(centers * pixels / (high - low)).astype(np.intp)
    return slice(start, stop), indices.clip(0, pixels - 1)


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
            cols = nx - 1 - cols
        if flip_y:
            rows = ny - 1 - rows
        if np.any(np.diff(cols) == 0) or np.any(np.diff(rows) == 0):
            resampled += 1
        for i in range(0, len(rows), 128):
            band = rows[i : i + 128]
            rgb[sy.start + i : sy.start + i + len(band), sx] = pixels[
                band[:, None], cols
            ]
        del pixels, pix
    return rgb, rate, resampled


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
    visible = _visible(page, win, rate, tiles.shape)
    codes = classify(tiles, visible, profile, kernel, excluded)
    del tiles, visible
    if not np.any(codes == INK):
        raise ValueError("no_dark_gaps")
    parts = envelopes(codes)
    image = Image.fromarray(codes)
    image.putpalette([255, 255, 255, 160, 207, 240, 218, 91, 20, 187, 72, 179])
    with output.open("xb") as stream:
        image.save(stream, format="PNG", bits=2)
    return {
        "window_pt": win,
        "px_per_pt": rate,
        "kernel_px": kernel,
        "resampled_tiles": resampled,
        "fill_px": int(np.count_nonzero(codes == FILL)),
        "uncertain_ink_px": int(np.count_nonzero(codes == INK)),
        "preserved_gap_px": int(np.count_nonzero(codes == GAP)),
        "map": output.name,
        "map_sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
        "envelopes_px": [poly_rings(p) for p in parts],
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
        row["review"] = _inspect(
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
