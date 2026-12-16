"""Автосхема пар PDF из паспорта. Только офлайн, интерпретатор CAD."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import time
from collections import Counter, defaultdict
from itertools import pairwise
from pathlib import Path
from typing import NotRequired, TypedDict

import pymupdf
from cad_monolith.geometry_source import _clip, probe
from cad_monolith.plan_masks import _vertical_samples
from monolith_site import Frame, column_size, geometry, parts, polygons
from monolith_view_masks import window
from shapely import STRtree, union_all
from shapely.geometry import Point, Polygon, box
from shapely.geometry.base import BaseGeometry
from site_contacts_check import View, check
from site_sections import Supplement, paired_depths, section_levels, stamped

type Coord = tuple[float, float]
type Symbols = dict[tuple[int, int], BaseGeometry]


class Source(TypedDict):
    page: int
    size_pt: tuple[float, float]
    bounds: list[float]
    rotation: int
    mm_per_pt: float
    offset_mm: tuple[float, float]
    residual_mm: float
    role: str
    marks: list[int]


class Section(TypedDict):
    size: list[int]
    kind: str


class Pair(TypedDict):
    slab_view: str
    vertical_view: str
    floor: int
    top_mm: int
    intermediate_pages: list[int]


class Adjacent(TypedDict):
    slab_view: str
    vertical_view: str
    floors: list[int]
    marks: list[int]
    residual_mm: float


class Request(TypedDict):
    accepted: bool
    revision_id: str
    job_id: str
    masks_sha256: str
    pdf: str
    levels: list[Pair]
    views: dict[str, Source]
    columns: dict[str, list[Section]]
    held: list[dict[str, object]]
    adjacent: NotRequired[list[Adjacent]]
    adjacent_blockers: NotRequired[dict[str, list[int]]]
    reference: NotRequired[str | None]
    supplements: NotRequired[Supplement]


def _loops(ring: list[Coord]) -> list[Polygon]:
    """Разделяем только в точных повторных вершинах. Не замыкаем зазоры пером."""
    path: list[Coord] = []
    seen: dict[Coord, int] = {}
    result = []
    for point in [*ring, ring[0]]:
        if point not in seen:
            seen[point] = len(path)
            path.append(point)
            continue
        start = seen[point]
        if len(path) - start >= 3:
            polygon = Polygon(path[start:])
            if not polygon.is_valid:
                raise ValueError("crossing_clip")
            result.append(polygon)
        while len(path) > start + 1:
            del seen[path.pop()]
    return result


def _parity(items: list[tuple[object, ...]]) -> BaseGeometry:
    """PDF W*: границы подпутей включаются по правилу чётности, включая отверстия."""
    rings: list[list[Coord]] = []
    for item in items:
        if item[0] == "re" and isinstance(item[1], pymupdf.Rect):
            rect = item[1]
            outline = box(rect.x0, rect.y0, rect.x1, rect.y1)
            rings.append([(x, y) for x, y in outline.exterior.coords])
        elif (
            item[0] == "l"
            and isinstance(item[1], pymupdf.Point)
            and isinstance(item[2], pymupdf.Point)
        ):
            start = (item[1].x, item[1].y)
            if not rings or rings[-1][-1] != start or rings[-1][0] == start:
                rings.append([start])
            rings[-1].append((item[2].x, item[2].y))
        else:
            raise ValueError("unsupported_clip")
    result: BaseGeometry = Polygon()
    for ring in rings:
        for loop in _loops(ring):
            result = result.symmetric_difference(loop)
    if not result.is_valid or result.is_empty:
        raise ValueError("empty_clip")
    return result


def _recover(page: pymupdf.Page, expected: int) -> list[tuple[int, BaseGeometry]]:
    """Резерв только для одного W* над сплошной прямоугольной заливкой."""
    result = []
    stack: list[tuple[int, bool, list[tuple[object, ...]]]] = []
    for path in page.get_drawings(extended=True):
        while stack and stack[-1][0] >= path["level"]:
            stack.pop()
        if path["type"] == "clip":
            stack.append((path["level"], path.get("even_odd", False), path["items"]))
            continue
        color = path.get("fill")
        if (
            not color
            or max(color) - min(color) > 0.01
            or not 0.2 < color[0] < 0.99
            or len(stack) != 1
            or not stack[0][1]
            or path["type"] != "f"
            or path["fill_opacity"] != 1
            or len(path["items"]) != 1
            or path["items"][0][0] != "re"
        ):
            continue
        items = stack[0][2]
        if len(items) > 10000 or _clip(items, True) is not None:
            continue
        shape = _parity(items).intersection(box(*path["rect"]))
        result.append((round(color[0] * 255), shape))
    if len(result) != expected:
        raise ValueError("unsupported_fill")
    return result


def _thickness(
    words: list[tuple[float, float, str]], marks: list[int], slab: Polygon
) -> tuple[int, str]:
    labels = []
    heights = set()
    for x, y, text in words:
        if match := re.fullmatch(r"[tT]=([1-9]\d{1,3})", text):
            labels.append((Point(x, y), int(match[1])))
        if re.fullmatch(r"[+−-]\d{1,3}[.,]\d{3}", text):
            heights.add(int(text.translate(str.maketrans("−", "-", ".,"))))
    if not marks or not set(marks) <= heights:
        raise ValueError("incomplete_level_labels")
    values = {mm for p, mm in labels if slab.covers(p)}
    if len(values) != 1:
        raise ValueError("unknown_thickness")
    return values.pop(), "local_label"


def _rotated_samples(
    page: pymupdf.Page, paints: list[tuple[int, BaseGeometry]]
) -> list[tuple[int, tuple[float, float, float, float]]]:
    """Легенда читается в визуальных координатах, маски остаются в PDF pt."""
    result = []
    for block in page.get_text("dict", flags=0)["blocks"]:
        for line in block.get("lines", []):
            text = " ".join(s["text"] for s in line["spans"]).strip().casefold()
            if not re.match(
                r"^[-–—]\s*монолитные\s+(?:железобетон+ые\s+)?вертикальные\s+конструкции\b",
                text,
            ):
                continue
            x, y, _, v = pymupdf.Rect(line["bbox"]) * page.rotation_matrix
            h = v - y
            matches = []
            for gray, shape in paints:
                a, b, c, d = pymupdf.Rect(shape.bounds) * page.rotation_matrix
                if (
                    0 < x - c < 3 * h
                    and abs(b + d - y - v) < 0.7 * h
                    and 0.5 * h <= d - b <= 2 * h
                    and 2 * (d - b) <= c - a <= 8 * (d - b)
                    and shape.area >= 0.99 * (c - a) * (d - b)
                ):
                    matches.append((gray, shape.bounds))
            if len(matches) != 1:
                raise ValueError("ambiguous_legend")
            result.extend(matches)
    return result


def _side_slab(primary: Polygon, other: Polygon, region: BaseGeometry) -> bool:
    """Крупная самостоятельная заливка на том же плане — для сверки, не часть башни."""
    return (
        region.contains_properly(other)
        and other.area > 0.1 * primary.area
        and not primary.convex_hull.covers(other)
        and primary.disjoint(other)
    )


def _view(
    page: pymupdf.Page,
    src: Source,
    paints: list[tuple[int, BaseGeometry]],
    legend: set[int],
    sections: list[Section],
    anchor: BaseGeometry | None = None,
    surface: bool = False,
    symbols: Symbols | None = None,
) -> tuple[View, dict[str, object]]:
    k = src["mm_per_pt"]
    if (
        page.rotation != src["rotation"]
        or page.rotation not in (0, 90)
        or [round(page.rect.width, 2), round(page.rect.height, 2)]
        != list(src["size_pt"])
        or not 0 < k <= 500
        or not 0 <= src["residual_mm"] <= 25
        or not all(math.isfinite(x) for x in src["offset_mm"])
    ):
        raise ValueError("invalid_projection")
    frame = Frame(src["size_pt"], src["offset_mm"], k, src["bounds"], page.rotation)
    clip = pymupdf.Rect(window(page, frame.bounds))
    region = box(clip.x0, clip.y0, clip.x1, clip.y1)
    groups: dict[int, list[BaseGeometry]] = defaultdict(list)
    for gray, shape in paints:
        if shape.intersects(region):
            groups[gray].append(shape)
            if (
                symbols is not None
                and 120 <= gray <= 180
                and 0 < shape.area < shape.envelope.area * 0.3
                and region.contains_properly(shape)
            ):
                symbols[src["page"], id(shape)] = frame.project(shape, raw=True)
    view: View = {
        "slabs_m": [],
        "verticals_m": [],
    }
    if src["role"] == "slab":
        shapes = [s for g, items in groups.items() if 205 <= g <= 243 for s in items]
        plates = sorted(
            (s for s in polygons(union_all(shapes)) if region.intersects(s)),
            key=lambda p: -p.area,
        )
        total = len(plates)
        all_plates = plates
        if anchor is not None:
            # На плане нескольких секций нужна одна целая область. Не режем
            # её по соседнему этажу и не достраиваем до контура опоры.
            plates = [
                p for p in plates if _same_section(frame.project(p, raw=True), anchor)
            ]
            if len(plates) != 1:
                raise ValueError("ambiguous_section")
        if (
            not plates
            or not region.contains_properly(plates[0])
            or plates[0].area * k**2 < 5e6
            or sum(p.area for p in plates[1:]) > 0.1 * plates[0].area
        ):
            raise ValueError("ambiguous_slab")
        words = [
            ((x + u) / 2, (y + v) / 2, text)
            for x, y, u, v, text, *_ in page.get_text("words", clip=clip)
        ]
        page_words = words
        if anchor is not None:
            hull = plates[0].convex_hull
            words = [(x, y, t) for x, y, t in words if hull.covers(Point(x, y))]
        thickness: int | None
        try:
            thickness, source = _thickness(words, src["marks"], plates[0])
        except ValueError as exc:
            if not surface or str(exc) != "unknown_thickness":
                raise
            thickness, source = None, "surface"
        # Отдельная парная марка рядом с основной плитой: возможная площадка
        # на другой высоте. Она не задаёт ни толщину, ни верх основной плиты.
        extra = set()
        for x, y, text in words:
            if not re.fullmatch(r"[tT]=[1-9]\d{1,3}", text) or plates[0].covers(
                Point(x, y)
            ):
                continue
            for u, v, label in words:
                if not re.fullmatch(r"[+−-]\d{1,3}[.,]\d{3}", label):
                    continue
                dx, dy = (y - v, u - x) if page.rotation == 90 else (u - x, v - y)
                if abs(dx) <= 3 and -18 <= dy <= -6:
                    extra.add(int(label.translate(str.maketrans("−", "-", ".,"))))
        projected = frame.project(plates[0], raw=True)
        view["slabs_m"] = parts(projected)
        others = [p for p in all_plates if p is not plates[0]]
        hull = plates[0].convex_hull
        return view, {
            "thickness_mm": thickness,
            "source": source,
            "holes": len(plates[0].interiors),
            "held_parts": total - 1,
            "other_contours": [
                {
                    "parts_m": parts(frame.project(p, raw=True)),
                    "inside_hull": hull.covers(p),
                    "complete": region.contains_properly(p),
                    "separate_slab": anchor is not None
                    and _side_slab(plates[0], p, region),
                    "labels": paired_depths(page_words, p, page.rotation),
                }
                for p in others
            ],
            "other_marks_mm": sorted(extra.difference(src["marks"])),
        }
    if src["role"] != "vertical":
        raise ValueError("invalid_role")
    choices = []
    projected_region = frame.project(region, raw=True)
    for gray, items in groups.items():
        if legend and gray not in legend:
            continue
        outlines = [
            p
            for p in polygons(frame.project(union_all(items), raw=True))
            if p.area >= 0.08 and projected_region.intersects(p)
        ]
        if not outlines or not all(
            projected_region.contains_properly(p) for p in outlines
        ):
            continue
        if anchor is not None and (
            gray not in legend
            or len(outlines) < 3
            or not _same_section(union_all(outlines), anchor)
        ):
            continue
        kinds = []
        sizes = set()
        for p in outlines:
            hits = {
                (tuple(row["size"]), row["kind"])
                for row in sections
                if not p.interiors and column_size(p, [row["size"]], 12)
            }
            if len(hits) == 1:
                size, kind = hits.pop()
                sizes.add(size)
                kinds.append(kind)
            else:
                kinds.append("vertical")
        matched = len(kinds) - kinds.count("vertical")
        if legend or (matched >= 3 and len(sizes) >= 2):
            choices.append((gray, outlines, kinds))
    if len(choices) != 1:
        raise ValueError("ambiguous_vertical_fill")
    gray, outlines, kinds = choices[0]
    view["verticals_m"] = [part for p in outlines for part in parts(p)]
    return view, {
        "gray": gray,
        "source": "legend" if legend else "section_matches",
        "classes": kinds,
    }


def _shadow(hole: Polygon, symbol: BaseGeometry, tolerance: float) -> bool:
    x, y, u, v = hole.bounds
    a, b, c, d = symbol.bounds
    return (
        min(abs(x - a), abs(u - c)) <= tolerance
        and min(abs(y - b), abs(v - d)) <= tolerance
        and c - a >= 0.8 * (u - x)
        and d - b >= 0.8 * (v - y)
        and 0.02 <= symbol.area / hole.area <= 0.25
        and hole.buffer(tolerance).covers(symbol)
    )


def _openings(
    slab: View,
    walls: View,
    first: Symbols,
    second: Symbols,
    tolerance: float,
) -> dict[str, list[int]]:
    """Два разных знака на разных видах и нет наложения вертикали на просвет."""
    ids, other = list(first), list(second)
    tree = STRtree(list(first.values()))
    witnesses = STRtree(list(second.values()))
    verticals = geometry(walls["verticals_m"])
    shadows, repeated, conflicts = [], [], []
    for i, ring in enumerate(slab["slabs_m"][0][1:]):
        hole = Polygon(ring)
        hits = [
            ids[j] for j in tree.query(hole) if _shadow(hole, first[ids[j]], tolerance)
        ]
        if not hits:
            continue
        shadows.append(i)
        if len(hits) != 1:
            continue
        source = first[hits[0]]
        matches = [
            other[j]
            for j in witnesses.query(hole)
            if other[j] != hits[0]
            and source.hausdorff_distance(second[other[j]]) <= 0.025
            and _shadow(hole, second[other[j]], 0.025)
        ]
        if len(matches) == 1:
            if hole.intersection(verticals).area > 0.05 * hole.area:
                conflicts.append(i)
            else:
                repeated.append(i)
    return {"symbols": shadows, "repeated": repeated, "conflicts": conflicts}


def _same_section(shape: BaseGeometry, anchor: BaseGeometry) -> bool:
    hull = shape.convex_hull
    return hull.intersection(anchor).area >= 0.8 * max(hull.area, anchor.area)


def _classify_holes(
    views: dict[str, View],
    openings: dict[str, dict[str, list[int]]],
    cutouts: dict[str, list[dict[str, int | float]]],
) -> dict[str, dict[str, list[int]]]:
    """Один вырез типового вида учитывается один раз. Разногласия не голосуют."""
    result = {}
    for slab in sorted({k.split("/")[0] for k in openings}):
        pairs = [k for k in openings if k.startswith(slab + "/")]
        repeated = {i for k in pairs for i in openings[k]["repeated"]}
        shadows = {i for k in pairs for i in openings[k]["symbols"]}
        walls = {int(m["hole"]) for k in pairs for m in cutouts[k]}
        conflicts = {i for k in pairs for i in openings[k]["conflicts"]} | (
            shadows & walls
        )
        holes = set(range(len(views[slab]["slabs_m"][0]) - 1))
        result[slab] = {
            "opening_candidate": sorted(repeated - conflicts),
            "vertical_match": sorted(walls - conflicts),
            "unresolved": sorted(holes - repeated - walls - conflicts),
            "conflict": sorted(conflicts),
        }
    return result


def _wall_marks(page: pymupdf.Page, src: Source, view: View) -> list[int]:
    """Два свидетельства на вертикалях, одно обязательно внутри выбранной секции."""
    frame = Frame(
        src["size_pt"], src["offset_mm"], src["mm_per_pt"], src["bounds"], page.rotation
    )
    hull = geometry(view["verticals_m"]).convex_hull
    clip = pymupdf.Rect(window(page, frame.bounds))
    witnesses: dict[int, set[Coord]] = defaultdict(set)
    local = set()
    for x, y, u, v, text, *_ in page.get_text("words", clip=clip):
        if not re.fullmatch(r"[+−-]\d{1,3}[.,]\d{3}", text):
            continue
        z = int(text.translate(str.maketrans("−", "-", ".,")))
        center = ((x + u) / 2, (y + v) / 2)
        if hull.covers(frame.project(Point(center), raw=True)):
            local.add(z)
        elif not z:
            continue
        witnesses[z].add((round(center[0]), round(center[1])))
    if local != witnesses.keys() or any(len(w) < 2 for w in witnesses.values()):
        raise ValueError("ambiguous_wall_marks")
    return sorted(local)


def _adjacent_rows(
    pair: Adjacent,
    slab: View,
    wall: View,
    marks: list[int],
    blockers: dict[str, list[int]],
) -> list[Pair]:
    floors = pair["floors"]
    if (
        not floors
        or not 0 <= pair["residual_mm"] <= 25
        or floors[0] <= 0
        or floors != list(range(floors[0], floors[-1] + 1))
        or pair["marks"] != sorted(set(pair["marks"]))
        or len(marks) != len(floors)
        or marks != pair["marks"][: len(floors)]
    ):
        raise ValueError("different_wall_marks")
    placement = _placement(slab, wall)
    if (
        placement.get("detached")
        or placement.get("partial", 0) > len(wall["verticals_m"]) * 0.1
    ):
        raise ValueError("different_footprints")
    return [
        {
            "floor": floor,
            "top_mm": mark,
            "slab_view": pair["slab_view"],
            "vertical_view": pair["vertical_view"],
            "intermediate_pages": blockers.get(str(floor), []),
        }
        for floor, mark in zip(floors, marks, strict=True)
    ]


def _placement(slab: View, walls: View) -> dict[str, int]:
    """Где лежат следы на этом плане. Близость к вырезу не доказывает опирание."""
    plate = geometry(slab["slabs_m"])
    result: Counter[str] = Counter()
    for part in walls["verticals_m"]:
        shape = geometry([part])
        ratio = plate.intersection(shape).area / shape.area
        if ratio >= 0.95:
            result["inside"] += 1
        elif ratio <= 0.05 and shape.distance(plate) <= 0.025:
            result["at_edge"] += 1
        elif shape.distance(plate) > 0.025:
            result["detached"] += 1
        else:
            result["partial"] += 1
    return dict(result)


def _cutouts(slab: View, walls: View) -> list[dict[str, int | float]]:
    """Вырез и отдельный след совпадают в плане. Назначение выреза неизвестно."""
    shapes = [geometry([part]) for part in walls["verticals_m"]]
    tree = STRtree(shapes)
    matches = []
    for i, part in enumerate(slab["slabs_m"]):
        for j, ring in enumerate(part[1:]):
            hole = Polygon(ring)
            hits = []
            for index in tree.query(hole):
                shape = shapes[index]
                overlap = hole.intersection(shape).area / max(hole.area, shape.area)
                if (
                    overlap >= 0.95
                    and hole.boundary.hausdorff_distance(shape.boundary) <= 0.025
                ):
                    hits.append((int(index), float(overlap)))
            if len(hits) == 1:
                wall, ratio = hits[0]
                matches.append({"slab": i, "hole": j, "wall": wall, "overlap": ratio})
    return matches


def _section_pairs(
    profiles: Supplement,
    src: dict[str, Source],
    views: dict[str, View],
    elevations: dict[int, dict[int, set[int]]],
    held: list[dict[str, object]],
) -> list[Pair]:
    rows: list[Pair] = []
    counts = Counter(f for group in profiles["walls"].values() for f in group)
    for wall, floors in profiles["walls"].items():
        if wall not in views:
            continue
        for index, floor in enumerate(floors):
            values = {z for table in elevations.values() for z in table.get(floor, ())}
            marks = src[wall]["marks"]
            if (
                counts[floor] != 1
                or len(values) != 1
                or (marks and (len(marks) != len(floors) or values != {marks[index]}))
            ):
                held.append({"floor": floor, "reason": "ambiguous_section_level"})
                continue
            top = values.pop()
            found = [
                k
                for k, labels in profiles["slabs"].items()
                if top in labels and f"{k}/{wall}" in profiles["compatible"]
            ]
            if len(found) != 1 or found[0] not in views:
                held.append({"floor": floor, "reason": "missing_section_slab"})
                continue
            slab = found[0]
            if not 0 <= profiles["compatible"][f"{slab}/{wall}"] <= 25:
                raise ValueError("invalid_pair_alignment")
            placement = _placement(views[slab], views[wall])
            if placement.get("detached") or placement.get("partial", 0) > 0.1 * sum(
                placement.values()
            ):
                held.append({"floor": floor, "reason": "different_footprints"})
                continue
            rows.append(
                {
                    "floor": floor,
                    "top_mm": top,
                    "slab_view": slab,
                    "vertical_view": wall,
                    "intermediate_pages": [],
                }
            )
    return rows


def _roof_parts(
    page: pymupdf.Page, src: Source, paints: list[tuple[int, BaseGeometry]]
) -> list[dict[str, object]]:
    frame = Frame(
        src["size_pt"], src["offset_mm"], src["mm_per_pt"], src["bounds"], page.rotation
    )
    clip = pymupdf.Rect(window(page, frame.bounds))
    region = box(clip.x0, clip.y0, clip.x1, clip.y1)
    words = [
        ((x + u) / 2, (y + v) / 2, text)
        for x, y, u, v, text, *_ in page.get_text("words", clip=clip)
    ]
    result = []
    for p in polygons(union_all([s for g, s in paints if 205 <= g <= 243])):
        if not region.contains_properly(p):
            continue
        labels = set(paired_depths(words, p, page.rotation))
        if len(labels) != 1:
            continue
        z, depth = labels.pop()
        result.append(
            {
                "top_mm": z,
                "thickness_mm": depth,
                "listed": z in src["marks"],
                "parts_m": parts(frame.project(p, raw=True)),
            }
        )
    return result


def _chain_hold(
    chains: dict[int, list[dict[str, int | float]]],
    lower: Pair,
    upper: Pair,
    depth: int,
) -> dict[str, object] | None:
    """Равный шаг не делает разные чистые высоты взаимозаменяемыми."""
    step = upper["top_mm"] - lower["top_mm"]
    evidence = [
        {"page": page, **c}
        for page, group in sorted(chains.items())
        for c in group
        if c["floor"] == lower["floor"]
        and c["mark_mm"] == lower["top_mm"]
        and c["short_mm"] + c["long_mm"] == step
    ]
    if all(c["short_mm"] == depth for c in evidence):
        return None
    return {
        "after_floor": lower["floor"],
        "reason": "section_depth_conflict",
        "plan_mm": depth,
        "chains": evidence,
    }


def build(pdf: pymupdf.Document, request: Request) -> dict[str, object]:
    if request["accepted"] is not False:
        raise ValueError("not_a_draft")
    pages: dict[int, list[str]] = defaultdict(list)
    for key, src in request["views"].items():
        pages[src["page"]].append(key)
    views: dict[str, View] = {}
    evidence: dict[str, dict[str, object]] = {}
    held = list(request["held"])
    adjacent = request.get("adjacent", [])
    extra_keys = {k for a in adjacent for k in (a["slab_view"], a["vertical_view"])}
    profiles = request.get("supplements")
    roofs = {}
    if profiles:
        extra_keys.update(profiles["slabs"])
        extra_keys.update(profiles["walls"])
    reference = request.get("reference")
    if reference is None and request["levels"]:
        reference = request["levels"][0]["slab_view"]
    if reference:
        n = request["views"][reference]["page"]
        pages = {n: pages[n], **pages}
    observed: dict[str, list[int]] = {}
    recovered = []
    symbols: dict[str, Symbols] = {}
    for n, keys in pages.items():
        if not 1 <= n <= len(pdf):
            raise ValueError("invalid_page")
        page = pdf[n - 1]
        q = probe(page, tuple(page.rect * page.derotation_matrix))
        try:
            if q.tile_count:
                raise ValueError("mixed_graphics")
            paints = [(p.gray, p.shape) for p in q.paints]
            if q.unsupported:
                paints.extend(_recover(page, q.unsupported))
                recovered.append(n)
            samples = (
                _rotated_samples(page, paints)
                if page.rotation == 90
                else _vertical_samples(page)
            )
            legend = {gray for gray, _ in samples}
        except ValueError as exc:
            held.append({"page": n, "reason": str(exc)})
            continue
        for key in keys:
            try:
                src = request["views"][key]
                if profiles and key in profiles["roofs"]:
                    roofs[key] = _roof_parts(page, src, paints)
                    continue
                if (
                    profiles
                    and key in profiles["stamps"]
                    and not stamped(page, profiles["stamps"][key])
                ):
                    raise ValueError("missing_pdf_stamp")
                anchor = None
                filtered = paints
                if key in extra_keys:
                    if not reference or reference not in views:
                        raise ValueError("missing_reference")
                    anchor = geometry(views[reference]["slabs_m"]).convex_hull
                    boxes = [(g, box(*bounds)) for g, bounds in samples]
                    filtered = [
                        (g, p)
                        for g, p in paints
                        if not any(g == gray and p.equals(s) for gray, s in boxes)
                    ]
                symbols[key] = {}
                views[key], evidence[key] = _view(
                    page,
                    request["views"][key],
                    filtered,
                    legend,
                    request["columns"].get(str(n), []),
                    anchor,
                    bool(profiles and key in profiles["slabs"]),
                    symbols[key],
                )
                if profiles and key in profiles["walls"]:
                    continue
                if key in extra_keys and views[key]["verticals_m"]:
                    observed[key] = _wall_marks(page, request["views"][key], views[key])
                    evidence[key]["observed_marks_mm"] = observed[key]
            except ValueError as exc:
                held.append({"view": key, "reason": str(exc)})
    candidates = list(request["levels"])
    blockers = request.get("adjacent_blockers", {})
    verified = set()
    counts = Counter(r["floor"] for r in candidates)
    counts.update(f for pair in adjacent for f in pair["floors"])
    for pair in adjacent:
        slab, wall = pair["slab_view"], pair["vertical_view"]
        try:
            if slab not in views or wall not in observed:
                raise ValueError("missing_section_evidence")
            if any(counts[f] != 1 for f in pair["floors"]):
                raise ValueError("duplicate_floor")
            if pair["marks"] != request["views"][slab]["marks"]:
                raise ValueError("different_slab_marks")
            candidates.extend(
                _adjacent_rows(pair, views[slab], views[wall], observed[wall], blockers)
            )
            verified.add((slab, wall))
        except ValueError as exc:
            held.append({"floors": pair["floors"], "reason": str(exc)})
    rows = []
    levels = []
    placements = {}
    cutouts = {}
    openings = {}
    chains: dict[int, list[dict[str, int | float]]] = {}
    elevations = {}
    recovered_floors = set()
    if profiles:
        elevations = section_levels(
            pdf,
            profiles["sections"],
            {p["floor"]: p["top_mm"] for p in candidates},
            chains,
        )
        for item in _section_pairs(profiles, request["views"], views, elevations, held):
            if counts[item["floor"]]:
                raise ValueError("duplicate_floor")
            verified.add((item["slab_view"], item["vertical_view"]))
            recovered_floors.add(item["floor"])
            candidates.append(item)
    for row in sorted(candidates, key=lambda r: r["floor"]):
        slab, wall = row["slab_view"], row["vertical_view"]
        if slab not in views or wall not in views:
            held.append({"floor": row["floor"], "reason": "missing_view"})
            continue
        if (
            not views[slab]["slabs_m"]
            or not views[wall]["verticals_m"]
            or row["top_mm"] not in request["views"][slab]["marks"]
            or (
                request["views"][slab]["page"] != request["views"][wall]["page"]
                and (slab, wall) not in verified
            )
        ):
            raise ValueError("different_plan")
        key = f"{slab}/{wall}"
        if key not in placements:
            placements[key] = _placement(views[slab], views[wall])
            cutouts[key] = _cutouts(views[slab], views[wall])
            openings[key] = _openings(
                views[slab],
                views[wall],
                symbols[slab],
                symbols[wall],
                0.0003 * request["views"][slab]["mm_per_pt"],
            )
        rows.append(row)
        levels.append(
            {
                "slab_view": slab,
                "vertical_view": wall,
                "top_mm": row["top_mm"],
                "vertical_top_mm": None,
                "thickness_mm": evidence[slab]["thickness_mm"],
                "label": f"Этаж {row['floor']}",
                "note": (
                    "По разрезу и плану. Высоты условные, без толщины — поверхность."
                    if row["floor"] in recovered_floors
                    else "Проба: основная заливка, условная высота до соседней плиты."
                ),
                "zone": "tower",
                "grid": None,
            }
        )
    if not levels:
        return {"scenes": {}, "held": held, "evidence": evidence}
    for i, (a, b) in enumerate(pairwise(rows)):
        if b["floor"] <= a["floor"]:
            raise ValueError("floor_order")
        if a["floor"] + 1 == b["floor"]:
            if profiles and (
                a["floor"] in recovered_floors or b["floor"] in recovered_floors
            ):
                sections = {
                    profiles.get("view_sections", {}).get(key)
                    for row in (a, b)
                    for key in (row["slab_view"], row["vertical_view"])
                }
                section = next(iter(sections)) if len(sections) == 1 else None
                excluded = (
                    profiles.get("foreign", {}).get(section, {}) if section else {}
                )
                a["intermediate_pages"] = sorted(
                    set(a["intermediate_pages"])
                    | {
                        int(n)
                        for n, marks_mm in profiles["special"].items()
                        if any(
                            a["top_mm"] < z < b["top_mm"]
                            and z not in excluded.get(n, [])
                            for z in marks_mm
                        )
                    }
                )
                if not levels[i]["thickness_mm"] or not levels[i + 1]["thickness_mm"]:
                    held.append({"after_floor": a["floor"], "reason": "surface_only"})
                    continue
            marks = evidence[a["slab_view"]]["other_marks_mm"]
            if not isinstance(marks, list):
                raise TypeError("invalid_marks")
            extra = [z for z in marks if a["top_mm"] < z < b["top_mm"]]
            if a["intermediate_pages"] or extra:
                held.append(
                    {
                        "after_floor": a["floor"],
                        "reason": "intermediate_level",
                        "pages": a["intermediate_pages"],
                        "other_marks_mm": extra,
                    }
                )
                continue
            depth = levels[i + 1]["thickness_mm"]
            if type(depth) is not int:
                raise ValueError("missing_depth")
            conflict = _chain_hold(chains, a, b, depth)
            if conflict:
                held.append(conflict)
                levels[i]["note"] = "Высота не задана: размеры на разрезе расходятся с планом."
                continue
            levels[i]["vertical_top_mm"] = b["top_mm"] - depth
    used = {key for r in rows for key in (r["slab_view"], r["vertical_view"])}
    scene = {
        "revision_id": request["revision_id"],
        "job_id": request["job_id"],
        "masks_sha256": request["masks_sha256"],
        "accepted": False,
        "reference": reference if reference in used else rows[0]["slab_view"],
        "levels": levels,
        "views": {
            k: {**v, "residual_mm": request["views"][k]["residual_mm"]}
            for k, v in views.items()
            if k in used
        },
    }
    return {
        "scenes": {"pairs": scene},
        "evidence": evidence,
        "held": held,
        "parity_pages": recovered,
        "placements": placements,
        "cutout_matches": cutouts,
        "opening_checks": openings,
        "hole_review": _classify_holes(views, openings, cutouts),
        "section_chains": chains,
        "section_levels": {
            n: {floor: sorted(z) for floor, z in table.items()}
            for n, table in elevations.items()
        },
        "section_floors": sorted(recovered_floors),
        "roofs": roofs,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path)
    parser.add_argument("pairs", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    run(args.pdf, args.pairs, args.out)


def run(source: Path, pairs: Path, out: Path) -> None:
    start = time.perf_counter()
    raw = pairs.read_bytes()
    request: Request = json.loads(raw)
    with source.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != request["pdf"]:
            raise ValueError("different_pdf")
    with pymupdf.open(source) as pdf:
        result = build(pdf, request)
    scenes = result.pop("scenes")
    if not isinstance(scenes, dict):
        raise TypeError("invalid_scene")
    contacts = {key: check(scene) for key, scene in scenes.items()}
    result.update(
        accepted=False,
        elapsed_ms=round(1000 * (time.perf_counter() - start), 2),
        pairs_sha256=hashlib.sha256(raw).hexdigest(),
    )
    out.mkdir()
    for key, data in (
        ("scenes", scenes),
        ("review", result),
        ("contacts", contacts),
    ):
        (out / f"{key}.json").write_text(
            json.dumps(data, ensure_ascii=False, allow_nan=False), encoding="utf-8"
        )
    print(result["elapsed_ms"], result["held"])


if __name__ == "__main__":
    main()
