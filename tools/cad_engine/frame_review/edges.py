"""Наружная грань штриха. Одна врезка в контур, с неизменными концами и отверстиями."""

import math
import re
from collections.abc import Callable
from itertools import pairwise

import numpy as np
import pymupdf as pdf
from shapely import LineString, MultiLineString, Point, Polygon, box, distance, points
from shapely.affinity import affine_transform
from shapely.ops import linemerge, substring

from .pixels import RGB, Hold, Points, Tile, visible


def tracks(rgb: RGB, region: Polygon, path: LineString) -> list[LineString]:
    x, y, r, b = region.bounds
    left, top = math.floor(x) - 14, math.floor(y) - 14
    u, v = math.ceil(r) + 14, math.ceil(b) + 14
    if (
        min(left, top) < 0
        or u > rgb.shape[1]
        or v > rgb.shape[0]
        or (u - left) * (v - top) > 500_000
    ):
        raise Hold("tile")
    sample = rgb[top:v, left:u]
    dark = sample.max(axis=2) < 80
    white = sample.min(axis=2) > 249
    parts = []
    for axis in (0, 1):
        a, c = dark.swapaxes(0, axis), white.swapaxes(0, axis)
        i, j = np.where((a[:-1] & c[1:]) | (c[:-1] & a[1:]))
        if len(i) > 20_000:
            raise Hold("density")
        start = np.stack([j, i + 1], axis=1)
        parts.append(
            np.stack([start, np.add(start, [1, 0])], axis=1)[:, :, :: 1 if axis == 0 else -1]
        )
    coords = np.add(np.concatenate(parts), [left, top])
    if not len(coords):
        return []
    merged = linemerge(MultiLineString(coords.tolist()))
    paths = [merged] if isinstance(merged, LineString) else list(merged.geoms)
    return [s for s in paths if s.length > 12 and s.distance(path) <= 9 and s.intersects(region)]


def fit(path: LineString) -> LineString:
    guide = path.simplify(1.7, preserve_topology=False)
    if not 2 <= len(guide.coords) <= 3:
        raise Hold("step")
    xy = np.asarray(path.coords)
    cuts = [int(np.argmin(np.sum((xy - p) ** 2, axis=1))) for p in guide.coords]
    lines = []
    for i, j in pairwise(cuts):
        samples = (xy[i:j] + xy[i + 1 : j + 1]) / 2
        if len(samples) < 16:
            raise Hold("short")
        interior = samples[3:-3]
        center = interior.mean(axis=0)
        _, _, axes = np.linalg.svd(interior - center, full_matrices=False)
        along = axes[0]
        if np.dot(along, xy[j] - xy[i]) < 0:
            along = -along
        if np.min(np.diff(samples @ along)) < -0.02:
            raise Hold("reverse")
        lines.append(LineString([center - path.length * along, center + path.length * along]))
    vertices = [lines[0].interpolate(lines[0].project(path.interpolate(0)))]
    if len(lines) == 2:
        corner = lines[0].intersection(lines[1])
        if not isinstance(corner, Point) or corner.is_empty or corner.distance(guide) > 2:
            raise Hold("corner")
        vertices.append(corner)
    vertices.append(lines[-1].interpolate(lines[-1].project(path.interpolate(path.length))))
    fitted = LineString(vertices)
    if np.max(distance(fitted, points((xy[:-1] + xy[1:]) / 2))) > 1.1:
        raise Hold("residual")
    if path.hausdorff_distance(fitted) > 1.65:
        raise Hold("fit")
    return fitted


def _sample(rgb: RGB, coords: Points) -> RGB:
    x, y = np.floor(coords).astype(int).T
    if min(x.min(), y.min()) < 0 or x.max() >= rgb.shape[1] or y.max() >= rgb.shape[0]:
        raise Hold("tile")
    return np.asarray(rgb[y, x], dtype=np.uint8)


def propose(rgb: RGB, shape: Polygon, region: Polygon) -> tuple[Polygon, LineString]:
    if (
        rgb.ndim != 3
        or rgb.shape[2] != 3
        or rgb.dtype != np.uint8
        or shape.is_empty
        or region.is_empty
        or not region.equals(region.envelope)
        or not shape.is_valid
        or not region.is_valid
    ):
        raise Hold("input")
    if any(Polygon(h).intersects(region.buffer(10)) for h in shape.interiors):
        raise Hold("hole")
    original = LineString(shape.exterior)
    current = original.intersection(region)
    if not isinstance(current, LineString) or current.length < 30:
        raise Hold("current")
    if original.interpolate(0).intersects(region):
        raise Hold("origin")
    candidates = tracks(rgb, region, current)
    if len(candidates) != 1 or candidates[0].distance(current) >= 6:
        raise Hold("ambiguous")
    track = candidates[0]
    if not track.is_simple or track.is_ring or track.length > 8192:
        raise Hold("chain")
    if any(region.contains(Point(track.coords[i])) for i in (0, -1)):
        raise Hold("broken_side")
    full = fit(track)
    line = full.intersection(region)
    if not isinstance(line, LineString) or line.length < 30:
        raise Hold("line")
    start = current.interpolate(0)
    if start.distance(line.interpolate(0)) > start.distance(line.interpolate(line.length)):
        line = LineString(list(line.coords)[::-1])
        full = LineString(list(full.coords)[::-1])
    if current.hausdorff_distance(line) > 9:
        raise Hold("distance")
    for p, q in pairwise(full.coords):
        length = math.dist(p, q)
        if length < 12:
            raise Hold("end")
        dx, dy = (np.asarray(q) - p) / length
        normal = np.array([-dy, dx]) * (1 if shape.exterior.is_ccw else -1)
        samples = p + np.arange(3, length - 3)[:, None] * [dx, dy]
        if not (
            np.all(_sample(rgb, samples - 2 * normal) > 249)
            and np.mean(_sample(rgb, samples + normal).max(axis=1) < 80) > 0.90
        ):
            raise Hold("background")
        inside = _sample(rgb, samples + 6 * normal)
        if np.mean((inside.min(axis=1) > 205) & (inside.max(axis=1) < 244)) < 0.7:
            raise Hold("fill")
    left = original.project(start)
    right = original.project(current.interpolate(current.length))
    if right <= left:
        raise Hold("wrap")
    center = substring(line, 6, line.length - 6)
    proposed = Polygon(
        [
            *substring(original, 0, left).coords,
            *center.coords,
            *substring(original, right, original.length).coords,
        ],
        list(shape.interiors),
    )
    if not proposed.is_valid or proposed.exterior.is_ccw != shape.exterior.is_ccw:
        raise Hold("topology")
    diff = shape.symmetric_difference(proposed)
    if diff.area < 1 or diff.difference(region).area > 1e-7:
        raise Hold("scope")
    return proposed, track


def _verify(
    page: pdf.Page,
    native: pdf.Matrix,
    track: LineString,
    rgb: RGB,
    region: Polygon,
    axes: Callable[[], list[LineString]],
) -> None:
    # Проверяем обе стороны перехода у каждой грани в рамке. Линия,
    # перекрытая белым, и новый тёмный штрих снаружи меняют сам переход.
    xy = np.asarray(track.coords)
    mid = (xy[:-1] + xy[1:]) / 2
    step = np.diff(xy, axis=0)[:, ::-1] * [0.5, -0.5]
    samples = np.unique(np.concatenate([mid - step, mid + step]), axis=0)
    lo, hi = np.array(region.bounds).reshape(2, 2)
    samples = samples[np.all((samples >= lo) & (samples <= hi), axis=1)]
    if not len(samples):
        raise Hold("visibility")
    src = _sample(rgb, samples)
    a, b, c, d, x, y = ~native
    coords = samples @ np.array([[a, b], [c, d]]) + [x, y]
    bounds = pdf.Rect(track.bounds)
    bounds += (-2, -2, 2, 2)
    clip = bounds * ~native
    mismatches = []
    for zoom in (18, 32):
        seen = visible(page, coords, clip, zoom)
        changed = np.any(seen != src, axis=1)
        if np.any(src[changed] <= 249):
            raise Hold("visibility")
        mismatches.append(changed)
    if not np.array_equal(mismatches[0], mismatches[1]):
        raise Hold("visibility")
    if not mismatches[0].any():
        return
    # Исключение только для пересечения белого фона единственным тонким
    # штрихом подтверждённой с двух концов оси. Сам PDF не редактируем.
    hits = []
    basis = [Point(pdf.Point(*p) * ~native) for p in samples[mismatches[0]]]
    for path in page.get_cdrawings():
        if path["type"] != "s" or len(path["items"]) != 1:
            continue
        item = path["items"][0]
        if item[0] != "l" or not 0 < path["width"] <= 1:
            continue
        segment = LineString(item[1:])
        if all(segment.distance(p) <= path["width"] / 2 for p in basis):
            hits.append((segment, path["width"] / 2))
    if len(hits) != 1:
        raise Hold("visibility")
    segment, half = hits[0]
    if sum(all(axis.distance(Point(p)) < half for p in segment.coords) for axis in axes()) != 1:
        raise Hold("visibility")
    _without_axis(page, segment, coords, clip, src)


def _without_axis(
    page: pdf.Page, segment: LineString, coords: Points, clip: pdf.Rect, src: RGB
) -> None:
    """Контрольное изображение без одного штриха только на одноразовой копии."""
    with pdf.open() as scratch:
        scratch.insert_pdf(page.parent, from_page=page.number, to_page=page.number)
        copy = scratch[0]
        streams = copy.get_contents()
        if len(streams) != 1:
            raise Hold("visibility")
        content = copy.read_contents()
        scale = re.match(rb"q ([0-9.]+) 0 0 \1 0 0 cm\n", content)
        if not scale:
            raise Hold("visibility")
        factor = float(scale[1])
        h = copy.mediabox.height
        offsets = []
        for match in re.finditer(rb"(?m)^(\d+) (\d+) m\n(\d+) (\d+) l\nS$", content):
            x, y, u, v = [int(s) * factor for s in match.groups()]
            if segment.hausdorff_distance(LineString([(x, h - y), (u, h - v)])) < 0.001:
                offsets.append(match.end() - 1)
        if len(offsets) != 1:
            raise Hold("visibility")
        pos = offsets[0]
        scratch.update_stream(streams[0], content[:pos] + b"n" + content[pos + 1 :])
        copy = scratch.reload_page(copy)
        for zoom in (18, 32):
            if not np.array_equal(visible(copy, coords, clip, zoom), src):
                raise Hold("visibility")


def variant(
    page: pdf.Page,
    images: list[Tile],
    original: Polygon,
    frame: Polygon,
    blocked: list[Polygon],
    axes: Callable[[], list[LineString]],
) -> list[list[list[float]]]:
    hits = [t for t in images if frame.intersects(box(*t.bounds))]
    if len(hits) != 1:
        raise Hold("ambiguous_tile")
    tile = hits[0]
    if not 0 < tile.rate <= 4.5:
        raise Hold("transform")
    native = ~pdf.Matrix(tile.transform) * pdf.Matrix(tile.width, tile.height)
    if not abs(native):
        raise Hold("transform")
    area = pdf.Rect(frame.bounds) * native
    margin = pdf.Rect(
        math.floor(area.x0) - 14,
        math.floor(area.y0) - 14,
        math.ceil(area.x1) + 14,
        math.ceil(area.y1) + 14,
    )
    support = box(*(margin * ~native))
    if not box(*tile.bounds).contains_properly(support):
        raise Hold("tile_border")
    if any(t is not tile and support.intersects(box(*t.bounds)) for t in images):
        raise Hold("ambiguous_tile")
    if any(support.intersects(z) for z in blocked):
        raise Hold("excluded")
    rgb = tile.read(page)
    a, b, c, d, x, y = native
    transform = [a, c, b, d, x, y]
    shape = affine_transform(original, transform)
    region = box(*area)
    trial, track = propose(rgb, shape, region)
    _verify(page, native, track, rgb, region, axes)
    inv = np.linalg.inv(np.array([[a, c, x], [b, d, y], [0, 0, 1]]))
    # Сохраняем исходные вершины в точности, инвертируем только вставку.
    known = dict(zip(shape.exterior.coords, original.exterior.coords, strict=True))
    ring = [
        list(known[p]) if p in known else (inv @ [*p, 1])[:2].tolist()
        for p in trial.exterior.coords
    ]
    result = Polygon(ring, original.interiors)
    if (
        not result.is_valid
        or affine_transform(result, transform).symmetric_difference(trial).area >= 1e-6
    ):
        raise Hold("roundtrip")
    return [ring, *[np.asarray(r.coords).tolist() for r in original.interiors]]
