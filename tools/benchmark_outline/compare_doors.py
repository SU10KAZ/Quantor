"""Сопоставление дверей эталона (`doors` в ref_raster.json) с дверями walls.json.

Двери сопоставляются «один к одному» (оптимальное назначение, допуск `tolerance_mm`)
по центру проёма: у двери движка с полотном — центр полотна `leaf`, у двери без разрыва стены
(полотна нет) — `center` (центр блока) против центра описанного квадрата сектора эталона. Дверь,
центр которой попал в зону исключения, не участвует ни с одной стороны.
"""

import math
import re

from .door_assignment import compatible, measure, vector
from .jsonx import JsonObject, arr, num, obj, text
from .models import DoorsCompare, UnmatchedDoor
from .raster import Point
from .refraster import RefDoor, RefRaster

DEFAULT_DOOR_TOL_MM = 300.0


def _ratio(a: int, b: int) -> float | None:
    return round(a / b, 5) if b else None


_DOOR_ID = re.compile(r"дверь\s+(\w+)")


class _PredDoor:
    def __init__(self, item: JsonObject, without_gap_ids: set[str]) -> None:
        self.id = text(item.get("id")) or "?"
        leaf = [
            (num(xy[0]), num(xy[1]))
            for xy in (arr(p) for p in arr(item.get("leaf")))
            if len(xy) >= 2
        ]
        points = [(x, y) for x, y in leaf if x is not None and y is not None]
        self.opening: Point | None = (
            (sum(p[0] for p in points) / len(points), sum(p[1] for p in points) / len(points))
            if points
            else None
        )
        xy = arr(item.get("center"))
        cx, cy = (num(xy[0]), num(xy[1])) if len(xy) >= 2 else (None, None)
        self.block: Point = (cx, cy) if cx is not None and cy is not None else (math.nan, math.nan)
        self.width = num(item.get("width_mm"))
        self.host_id = text(item.get("host_id"))
        self.direction = vector(item.get("direction"))
        if self.direction is None and len(points) >= 2:
            a, b = max(
                zip(points, points[1:] + points[:1], strict=True), key=lambda pair: math.dist(*pair)
            )
            self.direction = a[0] - b[0], a[1] - b[1]
        self.without_gap = self.id in without_gap_ids

    @property
    def point(self) -> Point:
        return self.opening if self.opening is not None else self.block


def _pred_doors(pred: JsonObject) -> list[_PredDoor]:
    warnings = arr(obj(pred.get("checks")).get("warnings"))
    ids: set[str] = set()
    for raw in warnings:
        warning = obj(raw)
        found = _DOOR_ID.search(text(warning.get("message")) or "")
        if warning.get("code") == "door_without_gap" and found:
            ids.add(found.group(1))
    doors = [
        _PredDoor(obj(o), ids) for o in arr(pred.get("openings")) if obj(o).get("kind") == "door"
    ]
    return [d for d in doors if not math.isnan(d.point[0])]


def _inside(point: Point, regions: list[tuple[float, float, float, float]]) -> bool:
    return any(x0 <= point[0] <= x1 and y0 <= point[1] <= y1 for x0, y0, x1, y1 in regions)


def _door_pt(ref: RefRaster, point: Point) -> list[float]:
    return [
        round(ref.origin_pt[0] + point[0] / ref.mm_per_pt, 1),
        round(ref.origin_pt[1] - point[1] / ref.mm_per_pt, 1),
    ]


def compare_doors(
    pred: JsonObject,
    ref: RefRaster,
    regions_mm: list[tuple[float, float, float, float]],
    tolerance_mm: float = DEFAULT_DOOR_TOL_MM,
) -> DoorsCompare | None:
    """Сопоставление дверей эталона и walls.json; None, если в эталоне дверей нет."""
    if not ref.doors:
        return None
    ref_doors = [d for d in ref.doors if not _inside_any(d, regions_mm)]
    pred_doors = [d for d in _pred_doors(pred) if not _inside(d.point, regions_mm)]
    edges = {
        (i, j): dist
        for i, r in enumerate(ref_doors)
        for j, d in enumerate(pred_doors)
        if compatible(d.host_id, d.direction, d.width, r.host_id, r.direction, r.width_mm)
        if (
            dist := min(math.dist(c, d.opening) for c in r.centers_mm)
            if d.opening is not None
            else math.dist(r.block_center_mm, d.block)
        )
        <= max(300.0, tolerance_mm)
    }
    summary, used_r = measure(edges, len(ref_doors), len(pred_doors), tolerance_mm)
    used_p = set(used_r.values())
    errors = [
        d.width - ref_doors[i].width_mm
        for i, j in used_r.items()
        if (d := pred_doors[j]).width is not None
    ]
    matched = len(used_r)
    return DoorsCompare(
        slices=summary.slices,
        tolerance_mm=tolerance_mm,
        ref_count=len(ref_doors),
        pred_count=len(pred_doors),
        matched=matched,
        recall=_ratio(matched, len(ref_doors)),
        precision=_ratio(matched, len(pred_doors)),
        width_err_mean_mm=round(sum(errors) / len(errors), 1) if errors else None,
        width_err_mean_abs_mm=round(sum(abs(e) for e in errors) / len(errors), 1)
        if errors
        else None,
        width_err_max_abs_mm=round(max(abs(e) for e in errors), 1) if errors else None,
        without_gap=sum(1 for j in used_r.values() if pred_doors[j].without_gap),
        ambiguous_matched=sum(1 for i in used_r if ref_doors[i].blade_source == "ambiguous"),
        excluded_ref=len(ref.doors) - len(ref_doors),
        excluded_pred=len(_pred_doors(pred)) - len(pred_doors),
        unmatched_ref=[
            UnmatchedDoor(
                r.id,
                [round(r.centers_mm[0][0], 1), round(r.centers_mm[0][1], 1)],
                _door_pt(ref, r.centers_mm[0]),
                round(r.width_mm, 1),
            )
            for i, r in enumerate(ref_doors)
            if i not in used_r
        ],
        unmatched_pred=[
            UnmatchedDoor(
                d.id,
                [round(d.point[0], 1), round(d.point[1], 1)],
                _door_pt(ref, d.point),
                None if d.width is None else round(d.width, 1),
            )
            for j, d in enumerate(pred_doors)
            if j not in used_p
        ],
    )


def _inside_any(door: RefDoor, regions: list[tuple[float, float, float, float]]) -> bool:
    return any(_inside(p, regions) for p in (*door.centers_mm, door.block_center_mm))
