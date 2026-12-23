"""Независимые штрихи на границах заливки. Только офлайн, не классификатор плит."""

from __future__ import annotations

import hashlib
import math
from collections import Counter
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path

import numpy as np
import pymupdf as pdf
import shapely as sh
from cad_monolith import page_cache
from cad_monolith.axes import Window
from cad_monolith.params import Params
from numpy.typing import NDArray
from outline_fill_review import Report, review_document
from shapely import LinearRing, Polygon
from shapely.errors import ShapelyError

type Floats = NDArray[np.float64]
type Flags = NDArray[np.bool_]
type Ints = NDArray[np.int64]

# Допуски графики в pt, не в пикселях и не в строительных единицах.
OFFSET = 0.16
STEP = 0.4
RENDERS = ((3, 0.0), (3, 0.5), (4, 0.0), (4, 0.5))
MAX_SAMPLES = 250_000


@dataclass(frozen=True)
class _Strokes:
    points: Floats
    widths: Floats
    seq: Ints
    item: Ints
    tree: sh.STRtree
    covers: sh.STRtree
    cover_seq: Ints
    last_gray: int


def _sources(page: pdf.Page, clip: Window) -> _Strokes:
    """Не используем границы f/fs, клипы, искусственно закрытые рёбра или bbox как линии."""
    bounds = pdf.Rect(clip)
    segments = []
    widths = []
    seq = []
    item = []
    last = -1
    gray_rect = ()
    for path in page_cache.drawings(page, extended=True):
        color = path.get("fill")
        if (
            color
            and min(color) * 255 >= 221.5
            and max(color) * 255 <= 226.5
            and pdf.Rect(path["rect"]).intersects(bounds)
        ):
            last = max(last, path["seqno"])
            gray_rect = tuple(path["rect"])
        if (
            path["type"] != "s"
            # MuPDF может представить B как соседние f и s разных типов
            # примитивов. Совпадающая рамка не доказывает независимость.
            or (path["seqno"] == last + 1 and tuple(path["rect"]) == gray_rect)
            or path["level"] != 0
            or path.get("layer")
            or path["stroke_opacity"] != 1
            or path["dashes"] != "[] 0"
            or not path["color"]
            or max(path["color"]) > 0.1
            or not 0.18 <= path["width"] <= 0.8
            or pdf.Rect(path["rect"]) not in bounds
        ):
            continue
        for i, primitive in enumerate(path["items"]):
            if primitive[0] == "l":
                points_on_path = primitive[1:3]
            elif primitive[0] in {"qu", "re"}:
                rect = primitive[1]
                points_on_path = (
                    (rect.ul, rect.ur, rect.lr, rect.ll, rect.ul)
                    if primitive[0] == "qu"
                    else (rect.tl, rect.tr, rect.br, rect.bl, rect.tl)
                )
            else:
                continue
            for a, b in pairwise(points_on_path):
                if math.hypot(a.x - b.x, a.y - b.y) < 1:
                    continue
                segments.append(((a.x, a.y), (b.x, b.y)))
                widths.append(path["width"])
                seq.append(path["seqno"])
                item.append(i)
    if last < 0:
        raise ValueError("no_gray_source")
    if len(segments) > 80_000:
        raise ValueError("stroke_budget")
    points = np.asarray(segments, dtype=float).reshape(-1, 2, 2)
    # Поздний текст/заливка/изображение могут подменить чёрную пробу.
    # Bbox используется только как консервативный запрет.
    covers = [
        (index, sh.box(*rect))
        for index, (kind, rect) in enumerate(page.get_bboxlog())
        if index > last and kind != "stroke-path"
    ]
    return _Strokes(
        points,
        np.array(widths),
        np.array(seq, dtype=np.int64),
        np.array(item, dtype=np.int64),
        sh.STRtree(sh.linestrings(points)),
        sh.STRtree([g for _, g in covers]),
        np.array([s for s, _ in covers], dtype=np.int64),
        last,
    )


@dataclass(frozen=True)
class _Matches:
    start: Floats
    end: Floats
    source: Ints
    strong: Flags


def _matches(
    segments: Floats, lengths: Floats, offsets: Floats, direction: Floats, ink: _Strokes
) -> _Matches:
    """Проекция конечного штриха. Ни буфер пересечения, ни концевые колпачки длины не дают."""
    edge, src = ink.tree.query(
        sh.linestrings(segments), predicate="dwithin", distance=OFFSET
    )
    if len(src) > 250_000:
        raise ValueError("pair_budget")
    diff = ink.points[src] - segments[edge, :1]
    tangent = direction[edge]
    along = (diff * tangent[:, None, :]).sum(axis=2)
    cross = diff[:, :, 0] * tangent[:, 1, None] - diff[:, :, 1] * tangent[:, 0, None]
    span = along[:, 1] - along[:, 0]
    slope = (cross[:, 1] - cross[:, 0]) / np.where(span == 0, 1, span)
    left = np.maximum(0, along.min(axis=1))
    right = np.minimum(lengths[edge], along.max(axis=1))
    origin = cross[:, 0] - slope * along[:, 0]
    use = (
        (right > left)
        & (np.abs(slope) <= math.tan(math.radians(1.5)))
        & (np.abs(origin + slope * left) <= OFFSET)
        & (np.abs(origin + slope * right) <= OFFSET)
    )
    src = src[use]
    start = (offsets[edge] + left)[use]
    end = (offsets[edge] + right)[use]
    # Ось, выноска или знак, продолжающиеся за кромку, не подтверждают её.
    used = np.bincount(src, weights=end - start, minlength=len(ink.seq))
    size = np.linalg.norm(ink.points[:, 1] - ink.points[:, 0], axis=1)
    strong = (
        (ink.widths[src] >= 0.34)
        & (ink.seq[src] > ink.last_gray)
        & (used[src] >= 0.9 * size[src])
        & (used[src] <= 1.01 * size[src])
    )
    return _Matches(start, end, src, strong)


@dataclass
class _Samples:
    positions: Floats
    normals: Floats
    boundaries: Floats
    raw: Flags
    vector: Flags
    exposed: Flags
    witnesses: list[tuple[float, float, int, int, float]]


def _samples(ring: LinearRing, inner: bool, ink: _Strokes) -> _Samples:
    xy = np.asarray(ring.coords)
    delta = np.diff(xy, axis=0)
    lengths = np.linalg.norm(delta, axis=1)
    if (
        (lengths <= 0).any()
        or len(lengths) > 30_000
        or ring.length / STEP > MAX_SAMPLES
    ):
        raise ValueError("invalid_edge_or_budget")
    offsets = np.r_[0, lengths.cumsum()]
    direction = delta / lengths[:, None]
    matches = _matches(
        np.stack([xy[:-1], xy[1:]], axis=1), lengths, offsets, direction, ink
    )
    # Разрезать в каждой точке смены примитива. Вклад по длине — объединение,
    # не сумма и не число вершин. Между разрезами проверяем видимость с шагом <= STEP.
    cuts = np.unique(
        np.r_[offsets, matches.start, matches.end, np.arange(0, offsets[-1], STEP)]
    )
    if len(cuts) > MAX_SAMPLES:
        raise ValueError("sample_budget")
    middle = (cuts[:-1] + cuts[1:]) / 2
    edge = np.searchsorted(offsets[1:], middle, side="left").clip(max=len(delta) - 1)
    pos = xy[edge] + direction[edge] * (middle - offsets[edge])[:, None]
    normal = direction[edge, ::-1] * [-1, 1]
    if bool(ring.is_ccw) == inner:
        normal *= -1
    raw = np.zeros(len(pos), dtype=bool)
    seq = np.full(len(pos), -1, dtype=np.int64)
    witnesses = []
    for a, b, j, strong in zip(
        np.searchsorted(cuts, matches.start),
        np.searchsorted(cuts, matches.end),
        matches.source,
        matches.strong,
        strict=True,
    ):
        raw[a:b] = True
        if strong:
            seq[a:b] = np.maximum(seq[a:b], ink.seq[j])
            witnesses.append(
                (
                    float(cuts[a]),
                    float(cuts[b]),
                    int(ink.seq[j]),
                    int(ink.item[j]),
                    round(float(ink.widths[j]), 5),
                )
            )
    vector = seq >= 0
    exposed = vector.copy()
    samples, objects = ink.covers.query(sh.points(pos))
    exposed[samples[ink.cover_seq[objects] > seq[samples]]] = False
    return _Samples(pos, normal, cuts, raw, vector, exposed, sorted(witnesses))


def _render(
    page: pdf.Page,
    clip: Window,
    positions: Floats,
    normals: Floats,
    rate: int,
    shift: float,
) -> tuple[Flags, Flags]:
    region = pdf.Rect(clip) * page.rotation_matrix
    if (region.width * rate + 2) * (region.height * rate + 2) > 40_000_000:
        raise ValueError("raster_budget")
    matrix = pdf.Matrix(rate, 0, 0, rate, shift, shift)
    pix = page.get_pixmap(matrix=matrix, clip=region, alpha=False, annots=False)
    image = np.frombuffer(pix.samples_mv, dtype=np.uint8).reshape(
        pix.height, pix.width, 3
    )
    t = page.rotation_matrix * matrix

    def rgb(distance: float) -> NDArray[np.uint8]:
        x, y = (positions + normals * distance).T
        u = np.floor(t.a * x + t.c * y + t.e).astype(int) - pix.x
        v = np.floor(t.b * x + t.d * y + t.f).astype(int) - pix.y
        valid = (u >= 0) & (v >= 0) & (u < pix.width) & (v < pix.height)
        values = np.full((len(x), 3), 150, dtype=np.uint8)
        values[valid] = image[v[valid], u[valid]]
        return values

    dark = rgb(0).max(axis=1) < 135
    inside, outside = rgb(1.0), rgb(-1.0)
    step = (
        (inside.min(axis=1) >= 222)
        & (inside.max(axis=1) <= 226)
        & (outside.min(axis=1) >= 253)
    )
    return dark, step


def _runs(cuts: Floats, mask: Flags) -> list[tuple[float, float]]:
    """Непрерывные участки на кольце; конец через шов может быть больше периметра."""
    changes = np.diff(np.r_[False, mask, False].astype(int))
    spans = [
        (float(cuts[a]), float(cuts[b]))
        for a, b in zip(
            np.flatnonzero(changes == 1), np.flatnonzero(changes == -1), strict=True
        )
    ]
    if len(spans) > 1 and mask[0] and mask[-1]:
        spans[-1] = spans[-1][0], float(cuts[-1] + spans[0][1])
        spans.pop(0)
    return spans


def _measure(samples: _Samples, dark: Flags, steps: Flags) -> Report:
    lengths = np.diff(samples.boundaries)

    def share(flags: Flags) -> float:
        return float(lengths[flags].sum() / lengths.sum())

    visible = dark & samples.exposed
    stable = visible.all(axis=0)
    transition = steps.all(axis=0)
    gaps = _runs(samples.boundaries, ~stable)
    support = _runs(samples.boundaries, stable)
    longest = max((b - a for a, b in gaps), default=0.0)
    reasons = []
    if share(samples.vector) < 0.98:
        reasons.append("weak_vector")
    if share(stable) < 0.98:
        reasons.append("weak_visible")
    if longest > 1:
        reasons.append("continuous_gap")
    if share(stable & transition) < 0.90:
        reasons.append("weak_transition")
    return {
        "length_pt": float(lengths.sum()),
        "raw": share(samples.raw),
        "vector": share(samples.vector),
        "exposed": share(samples.exposed),
        "visible": [share(v) for v in visible],
        "stable": share(stable),
        "transition": share(stable & transition),
        "unstable": share(visible.any(axis=0) & ~stable),
        "max_gap_pt": longest,
        "gaps_pt": gaps,
        "max_supported_pt": max((b - a for a, b in support), default=0.0),
        "witnesses": samples.witnesses,
        "holds": reasons,
        "supported": not reasons,
    }


def _inspect(page: pdf.Page, clip: Window, fill: Polygon) -> list[Report]:
    if not fill.is_valid or not sh.box(*clip).contains_properly(fill):
        raise ValueError("invalid_fill")
    ink = _sources(page, clip)
    samples = []
    total = 0
    for index, ring in enumerate([fill.exterior, *fill.interiors]):
        data = _samples(ring, index > 0, ink)
        total += len(data.positions)
        if total > MAX_SAMPLES:
            raise ValueError("sample_budget")
        samples.append(data)
    positions = np.vstack([s.positions for s in samples])
    normals = np.vstack([s.normals for s in samples])
    renders = np.array(
        [_render(page, clip, positions, normals, r, shift) for r, shift in RENDERS]
    )
    rings = []
    start = 0
    for data in samples:
        end = start + len(data.positions)
        rings.append(_measure(data, renders[:, 0, start:end], renders[:, 1, start:end]))
        start = end
    return rings


def review_boundaries(
    source: Path,
    result: Path,
    params: Params,
    *,
    manifest: Path,
    expected_result_sha256: str | None = None,
) -> list[Report]:
    """Вход только через повтор всех проверок 01/02. Никаких переносов между листами."""
    rows = review_document(
        source,
        result,
        params,
        manifest=manifest,
        expected_result_sha256=expected_result_sha256,
    )
    with source.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    with pdf.open(source) as doc:
        for row in rows:
            if "refusal" in row:
                continue
            n, clip, cuts = row["page"], row["clip_pt"], row["cuts"]
            if (
                not isinstance(n, int)
                or not isinstance(clip, tuple)
                or not isinstance(cuts, list)
                or digest != row["pdf_sha256"]
            ):
                raise ValueError("unbound_review")
            try:
                rings = _inspect(doc[n - 1], clip, sh.geometry.shape(row["geometry"]))
            except (ValueError, RuntimeError, ShapelyError, ArithmeticError) as exc:
                row["boundary_refusal"] = str(exc)
                continue
            for cut, ring in zip(cuts, rings[1:], strict=True):
                cut["boundary_candidate"] = (
                    cut["review_candidate"] and ring["supported"]
                )
            row["boundaries"] = rings
            row["boundary_holds"] = dict(
                Counter(
                    reason
                    for r in rings
                    if isinstance(reasons := r["holds"], list)
                    for reason in reasons
                )
            )
            row["all_edges_supported"] = all(r["supported"] for r in rings)
    return rows
