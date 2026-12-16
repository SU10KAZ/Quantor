"""Контроль проекций автосхемы. Запускать только в образе CAD, без PDF и сети."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import time
from pathlib import Path
from typing import TypedDict

from shapely import union_all
from shapely.affinity import affine_transform
from shapely.geometry import Polygon, box
from shapely.geometry.base import BaseGeometry

type Part = list[list[tuple[float, float]]]


class View(TypedDict):
    slabs_m: list[Part]
    verticals_m: list[Part]


class Level(TypedDict):
    slab_view: str
    vertical_view: str | None
    top_mm: int
    thickness_mm: int | None
    vertical_top_mm: int | None


class Scene(TypedDict):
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


def check(scene: Scene) -> dict[str, object]:
    """Дырки плит сохраняются. Одинаковая пара видов проверяется один раз."""
    if scene["accepted"]:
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
        if end is None:
            continue
        if depth is None:
            raise ValueError("surface_only")
        if i + 1 == len(rows) or start >= end or not wall or not walls.get(wall):
            raise ValueError("invalid_interval")
        upper = rows[i + 1]
        depth = upper["thickness_mm"]
        if depth is None or end != upper["top_mm"] - depth:
            raise ValueError("invalid_contact_height")
        pairs.setdefault((key, upper["slab_view"], wall), []).append(start)
    review = []
    for (lo, hi, wall), levels in pairs.items():
        outside = []
        for index, shape in enumerate(walls[wall]):
            below = shape.difference(slabs[lo]).area
            above = shape.difference(slabs[hi]).area
            if max(below, above) > 1e-8:
                outside.append({"index": index, "below_m2": below, "above_m2": above})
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
    }


def _parts(shape: BaseGeometry) -> list[Part]:
    if shape.is_empty or not shape.area:
        return []
    if isinstance(shape, Polygon):
        return [
            [list(shape.exterior.coords), *(list(h.coords) for h in shape.interiors)]
        ]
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
