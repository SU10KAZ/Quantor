"""Контроль проекций автосхемы. Запускать только в образе CAD, без PDF и сети."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import time
from collections import Counter
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path
from typing import NotRequired, TypedDict

from shapely import union_all
from shapely.affinity import affine_transform
from shapely.geometry import GeometryCollection, MultiPolygon, Polygon, box
from shapely.geometry.base import BaseGeometry

type Part = list[list[tuple[float, float]]]


class View(TypedDict):
    slabs_m: list[Part]
    verticals_m: list[Part]


class Level(TypedDict):
    grid: NotRequired[str | None]
    separate: NotRequired[bool]
    slab_view: str
    vertical_view: str | None
    top_mm: int
    thickness_mm: int | None
    vertical_top_mm: int | None


class Patch(TypedDict):
    parts_m: list[Part]
    top_mm: int
    thickness_mm: int | None
    source: str


class Probe(TypedDict):
    patches: list[Patch]


class Trial(TypedDict):
    accepted: bool
    views: dict[str, Probe]


class Scene(TypedDict):
    trial: NotRequired[Trial | None]
    accepted: bool
    levels: list[Level]
    views: dict[str, View]


Element = TypedDict(
    "Element", {"class": str, "polygons_pt": list[Part], "details": dict[str, object]}
)


class Page(TypedDict):
    page: int
    scale: dict[str, object] | None
    elements: list[Element]


class Transform(TypedDict):
    page: int
    offset_mm: tuple[float, float]
    residual_mm: float


class Alignment(TypedDict):
    pages: list[int]
    accepted: bool
    bounds_mm: list[tuple[float, float]]
    transforms: list[Transform]


def _shape(part: Part) -> Polygon:
    if not part or any(len(r) < 4 or r[0] != r[-1] for r in part):
        raise ValueError("open_ring")
    polygon = Polygon(part[0], part[1:])
    if not polygon.is_valid or polygon.area <= 0:
        raise ValueError("invalid_polygon")
    return polygon


@dataclass(frozen=True)
class _Zone:
    shape: BaseGeometry
    top: int | None
    bottom: int | None
    source: str
    status: str


def _zones(row: Level, slab: BaseGeometry, patches: list[Patch]) -> list[_Zone]:
    """Маска ограничивает область действия: вырезы нельзя вернуть заливкой."""
    if not patches:
        z, depth = row["top_mm"], row["thickness_mm"]
        return [_Zone(slab, z, z - depth if depth else None, "level", "conditional")]
    zones = []
    remaining = slab
    for patch in patches:
        z, depth, source = patch["top_mm"], patch["thickness_mm"], patch["source"]
        if (
            type(z) is not int
            or (source == "surface") != (depth is None)
            or (depth is not None and (type(depth) is not int or not 0 < depth <= 10000))
            or source
            not in {"surface", "remainder_assumed", "fill", "frame", "opening", "closed_fill"}
            or not patch["parts_m"]
        ):
            raise ValueError("invalid_patch")
        shape = union_all([_shape(p) for p in patch["parts_m"]]).intersection(slab)
        if shape.difference(remaining).area > 1e-8:
            raise ValueError("overlapping_patches")
        shape = shape.intersection(remaining)
        if not shape.area:
            continue
        status = "conditional" if source in {"surface", "remainder_assumed"} else "candidate"
        zones.append(_Zone(shape, z, z - depth if depth else None, source, status))
        remaining = remaining.difference(shape)
    if remaining.area:
        zones.append(_Zone(remaining, None, None, "unresolved", "unknown"))
    return zones


class _Piece(TypedDict):
    lower_zone: int
    upper_zone: int
    share: float
    parts_m: list[Part]


def _pieces(shape: Polygon, lower: list[_Zone], upper: list[_Zone]) -> list[_Piece]:
    """Именно пересечение покрытий, а не минимум двух независимых долей."""
    pieces: list[_Piece] = []
    for i, lo in enumerate(lower):
        footprint = shape.intersection(lo.shape)
        if not footprint.area:
            continue
        for j, hi in enumerate(upper):
            part = footprint.intersection(hi.shape)
            if not part.area:
                continue
            pieces.append(
                {
                    "lower_zone": i,
                    "upper_zone": j,
                    "share": part.area / shape.area,
                    "parts_m": _parts(part),
                }
            )
    return pieces


def _interval(piece: _Piece, lower: list[_Zone], upper: list[_Zone]) -> dict[str, object]:
    i, j = piece["lower_zone"], piece["upper_zone"]
    lo, hi = lower[i], upper[j]
    height = None
    status = "unknown"
    if lo.bottom is not None and lo.top is not None and hi.bottom is not None:
        if hi.bottom <= lo.top:
            status = "clash"
        else:
            height = hi.bottom - lo.top
            status = "candidate" if lo.status == hi.status == "candidate" else "conditional"
    return {"status": status, "clear_mm": height, "included": False}


def check(scene: Scene) -> dict[str, object]:
    """Дырки плит сохраняются. Одинаковая пара видов проверяется один раз."""
    trial = scene.get("trial")
    if scene["accepted"] is not False or (trial is not None and trial["accepted"] is not False):
        raise ValueError("not_a_draft")
    slabs: dict[str, BaseGeometry] = {}
    walls: dict[str, list[Polygon]] = {}
    for key, view in scene["views"].items():
        if view["slabs_m"]:
            plates = [_shape(p) for p in view["slabs_m"]]
            merged = union_all(plates)
            if sum(p.area for p in plates) - merged.area > 1e-8:
                raise ValueError("overlapping_slabs")
            slabs[key] = merged
        walls[key] = [_shape(p) for p in view["verticals_m"]]
    pairs: dict[tuple[str, str, str], list[int]] = {}
    rows = scene["levels"]
    counts = Counter(r["slab_view"] for r in rows)
    zones: dict[int, list[_Zone]] = {}
    regions: list[dict[str, object]] = []
    for i, row in enumerate(rows):
        start = row["top_mm"]
        end = row["vertical_top_mm"]
        key = row["slab_view"]
        wall = row["vertical_view"]
        if key not in slabs:
            raise ValueError("missing_slab")
        depth = row["thickness_mm"]
        if depth is not None and depth <= 0:
            raise ValueError("invalid_depth")
        if i and rows[i - 1]["top_mm"] >= (start - depth if depth else start):
            raise ValueError("slab_clash")
        probe = trial["views"].get(key) if trial else None
        patches = probe["patches"] if probe else []
        if patches and counts[key] != 1:
            raise ValueError("ambiguous_patch_level")
        zones[start] = _zones(row, slabs[key], patches)
        for index, zone in enumerate(zones[start]):
            regions.append(
                {
                    "view": key,
                    "level_mm": start,
                    "index": index,
                    "top_mm": zone.top,
                    "bottom_mm": zone.bottom,
                    "source": zone.source,
                    "status": zone.status,
                    **({"parts_m": _parts(zone.shape)} if patches else {"scope": "slabs_m"}),
                }
            )
        if end is None:
            continue
        if depth is None:
            raise ValueError("surface_only")
        if i + 1 == len(rows) or start >= end or not wall or not walls.get(wall):
            raise ValueError("invalid_interval")
        upper = rows[i + 1]
        if row.get("grid") != upper.get("grid") or row.get("separate") or upper.get("separate"):
            raise ValueError("different_scope")
        depth = upper["thickness_mm"]
        if depth is None or end != upper["top_mm"] - depth:
            raise ValueError("invalid_contact_height")
        pairs.setdefault((key, upper["slab_view"], wall), []).append(start)
    review = []
    contacts = []
    next_top = {a["top_mm"]: b["top_mm"] for a, b in pairwise(rows)}
    for (lo, hi, wall), levels in pairs.items():
        outside = []
        for index, shape in enumerate(walls[wall]):
            below = shape.difference(slabs[lo]).area
            above = shape.difference(slabs[hi]).area
            if max(below, above) > 1e-8:
                outside.append({"index": index, "below_m2": below, "above_m2": above})
            # Повторные уровни с теми же видами используют одну XY-разбивку.
            first = levels[0]
            pieces = _pieces(shape, zones[first], zones[next_top[first]])
            contacts.append(
                {
                    "lower": lo,
                    "upper": hi,
                    "vertical": wall,
                    "index": index,
                    "below_share": 1 - below / shape.area,
                    "above_share": 1 - above / shape.area,
                    "both_share": sum(p["share"] for p in pieces),
                    "pieces": pieces,
                    "intervals": [
                        {
                            "lower_mm": z,
                            "upper_mm": next_top[z],
                            "pieces": [_interval(p, zones[z], zones[next_top[z]]) for p in pieces],
                        }
                        for z in levels
                    ],
                }
            )
        if outside:
            review.append(
                {
                    "lower": lo,
                    "upper": hi,
                    **({"vertical": wall} if wall != lo else {}),
                    "tops_mm": levels,
                    "outside": outside,
                }
            )
    return {
        "links": sum(map(len, pairs.values())),
        "unique_links": len(pairs),
        "checked_shapes": sum(len(walls[wall]) for _, _, wall in pairs),
        "review": review,
        "regions": regions,
        "contacts": contacts,
    }


def _parts(shape: BaseGeometry) -> list[Part]:
    if shape.is_empty or not shape.area:
        return []
    if isinstance(shape, Polygon):
        return [
            [[(x, y) for x, y in ring.coords] for ring in (shape.exterior, *shape.interiors)]
        ]
    if not isinstance(shape, (MultiPolygon, GeometryCollection)):
        raise ValueError("invalid_contact_geometry")
    return [p for child in shape.geoms for p in _parts(child)]


def _layer(page: Page, t: Transform, kind: str, clip: BaseGeometry) -> list[Part]:
    scale = page["scale"]
    k = scale and scale.get("mm_per_pt")
    if (
        not isinstance(k, (float, int))
        or isinstance(k, bool)
        or not 0 < k <= 500
        or not 0 <= t["residual_mm"] <= 25
        or not all(math.isfinite(x) for x in t["offset_mm"])
    ):
        raise ValueError("invalid_transform")
    dx, dy = t["offset_mm"]
    result = []
    views = set()
    for element in page["elements"]:
        if element["class"] != kind:
            continue
        view = element["details"].get("view")
        if not isinstance(view, str) or not view.startswith(f"{page['page']}."):
            raise ValueError("invalid_fragment")
        views.add(view)
        for part in element["polygons_pt"]:
            projected = affine_transform(
                _shape(part), (k / 1000, 0, 0, -k / 1000, dx / 1000, dy / 1000)
            )
            result.extend(_parts(projected.intersection(clip)))
    if not result or len(views) != 1:
        raise ValueError("ambiguous_layer")
    return result


def fragment(group: Alignment, pages: dict[int, Page]) -> dict[str, object]:
    """Проекция строго в заявленном диапазоне. Соседние захватки не сшиваются."""
    transforms = group["transforms"]
    if (
        group["accepted"] is not False
        or [t["page"] for t in transforms] != group["pages"]
        or len(set(group["pages"])) != 3
    ):
        raise ValueError("invalid_group")
    (x, u), (y, v) = group["bounds_mm"]
    if not x < u or not y < v or not all(map(math.isfinite, (x, y, u, v))):
        raise ValueError("invalid_bounds")
    clip = box(x / 1000, y / 1000, u / 1000, v / 1000)
    layers = [
        _layer(pages[t["page"]], t, kind, clip)
        for t, kind in zip(transforms, ("foundation", "vertical", "slab"), strict=True)
    ]
    base, walls, roof = [[_shape(part) for part in layer] for layer in layers]
    bottom, top = union_all(base), union_all(roof)
    return {
        "accepted": False,
        "pages": group["pages"],
        "layers": layers,
        "bounds": clip.bounds,
        "outside": [
            {
                "index": i,
                "below_m2": p.difference(bottom).area,
                "above_m2": p.difference(top).area,
            }
            for i, p in enumerate(walls)
        ],
        "intersect_both": sum(
            p.intersection(bottom).area > 0 and p.intersection(top).area > 0
            for p in walls
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenes", nargs="*", type=Path)
    parser.add_argument("--fragments", nargs=2, type=Path, metavar=("MASKS", "REPORT"))
    args = parser.parse_args()
    if args.fragments:
        masks, report = args.fragments
        raw = masks.read_bytes()
        data = json.loads(report.read_bytes())
        if (
            data["accepted"] is not False
            or hashlib.sha256(raw).hexdigest() != data["masks"]
        ):
            raise ValueError("different_masks")
        pages = {p["page"]: p for p in json.loads(raw)["pages"]}
        trials = [
            fragment(group, pages)
            for group in data["fragment_alignment"]
            if "held" not in group
        ]
        with report.with_name("fragments.json").open("x", encoding="utf-8") as stream:
            json.dump(trials, stream, allow_nan=False)
    elif not args.scenes:
        parser.error("Укажите файл сцены или --fragments")
    for source in args.scenes:
        start = time.perf_counter()
        scenes: dict[str, Scene] = json.loads(source.read_bytes())
        result = {grid: check(scene) for grid, scene in scenes.items()}
        elapsed = round(1000 * (time.perf_counter() - start), 2)
        with source.with_name("contacts.json").open("x", encoding="utf-8") as stream:
            json.dump({"grids": result, "ms": elapsed}, stream, allow_nan=False)
        print(source, len(result), elapsed)


if __name__ == "__main__":
    main()
