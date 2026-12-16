"""Независимый XY-контроль truth.json и снимка site_benchmark, только в CAD."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
from itertools import pairwise
from pathlib import Path
from typing import TypedDict

import numpy as np
import shapely
from shapely import STRtree
from shapely.geometry import LinearRing, LineString, Polygon

type Part = list[list[tuple[float, float]]]
type Key = tuple[str, int]
STEP_M = 0.025
MAX_SAMPLES = 2_000_000


class Level(TypedDict):
    grid: str
    floor: int
    slabs_m: list[Part] | None
    verticals_m: list[Part] | None


class Document(TypedDict):
    pdf: str
    levels: list[Level]


def _index(rows: list[Level]) -> dict[Key, Level]:
    result = {(row["grid"], row["floor"]): row for row in rows}
    if len(result) != len(rows):
        raise ValueError("duplicate_level")
    return result


def _parts(raw: list[Part]) -> list[Polygon]:
    shapes = []
    for part in raw:
        if not part:
            raise ValueError("empty_part")
        shape = Polygon(part[0], part[1:])
        if not shape.is_valid or not 0 < shape.area < math.inf or shape.has_z:
            raise ValueError("invalid_site_polygon")
        shapes.append(shape)
    return shapes


def distances_mm(
    source: list[LinearRing], target: list[LinearRing]
) -> dict[str, object] | None:
    """По длине каждой кромки, в том числе коротких. Не подгоняет перенос."""
    if not source or not target:
        return None
    counts = [math.ceil(line.length / STEP_M) for line in source]
    if sum(counts) > MAX_SAMPLES:
        raise ValueError("boundary_sample_budget")
    index = STRtree(
        [
            LineString([a, b])
            for ring in target
            for a, b in pairwise(ring.coords)
            if a != b
        ]
    )
    distances = np.empty(sum(counts), dtype=np.float64)
    offset = 0
    for ring, count in zip(source, counts, strict=True):
        for start in range(0, count, 8192):
            end = min(start + 8192, count)
            samples = shapely.line_interpolate_point(
                ring, (np.arange(start, end) + 0.5) * ring.length / count
            )
            _, values = index.query_nearest(
                samples, all_matches=False, return_distance=True
            )
            distances[offset + start : offset + end] = values
        offset += count
    distances *= 1000
    return {
        "samples": offset,
        "median": float(np.median(distances)),
        "p95": float(np.percentile(distances, 95)),
        "max": float(distances.max()),
        "over_25_mm": int(np.count_nonzero(distances > 25 + 1e-8)),
    }


def _compare(a: list[LinearRing], b: list[LinearRing]) -> dict[str, object]:
    return {
        "expected": len(a),
        "observed": len(b),
        "truth_to_result_mm": distances_mm(a, b),
        "result_to_truth_mm": distances_mm(b, a),
    }


def unique_matches(expected: list[Polygon], observed: list[Polygon]) -> dict[int, int]:
    """Взаимно однозначные пары с IoU ≥ 0,5."""
    index = STRtree(observed)
    forward: dict[int, list[int]] = {}
    reverse: dict[int, list[int]] = {}
    for i, shape in enumerate(expected):
        for hit in index.query(shape):
            j = int(hit)
            other = observed[j]
            common = shape.intersection(other).area
            if common / (shape.area + other.area - common) >= 0.5:
                forward.setdefault(i, []).append(j)
                reverse.setdefault(j, []).append(i)
    # Дубли и неоднозначные разбиения не подтверждают правильную обводку.
    return {
        i: ids[0] for i, ids in forward.items() if len(ids) == len(reverse[ids[0]]) == 1
    }


def _widths(a: list[LinearRing], b: list[LinearRing]) -> dict[str, object]:
    """Ширина — меньшая сторона минимального повёрнутого прямоугольника."""
    expected = [Polygon(ring) for ring in a]
    observed = [Polygon(ring) for ring in b]
    matched = unique_matches(expected, observed)

    def buckets(shapes: list[Polygon]) -> dict[str, set[int]]:
        result: dict[str, set[int]] = {"<250": set(), "250-499": set(), ">=500": set()}
        for i, shape in enumerate(shapes):
            corners = shape.minimum_rotated_rectangle.exterior.coords
            width = round(1000 * min(math.dist(u, v) for u, v in pairwise(corners)), 6)
            result[
                "<250" if width < 250 else "250-499" if width < 500 else ">=500"
            ].add(i)
        return result

    truth, run = buckets(expected), buckets(observed)
    return {
        name: {
            "expected": len(ids),
            "found": len(run[name]),
            "matched_truth": len(ids.intersection(matched)),
            "matched_result": len(run[name].intersection(matched.values())),
            "recall": len(ids.intersection(matched)) / len(ids) if ids else None,
            "precision": len(run[name].intersection(matched.values())) / len(run[name])
            if run[name]
            else None,
        }
        for name, ids in truth.items()
    }


def evaluate(truth: Document, run: Document) -> dict[str, object]:
    if not re.fullmatch("[a-f0-9]{64}", truth["pdf"]) or truth["pdf"] != run["pdf"]:
        raise ValueError("different_pdf")
    expected, actual = _index(truth["levels"]), _index(run["levels"])
    if not expected:
        raise ValueError("empty_truth")
    rows = []
    for key in sorted(expected.keys() | actual.keys()):
        ref, found = expected.get(key), actual.get(key)
        row: dict[str, object] = {
            "key": key,
            "status": "extra" if not ref else "missing" if not found else "paired",
        }
        unknown = []
        for field in ("slabs_m", "verticals_m"):
            wanted = ref[field] if ref else []
            observed = found[field] if found else []
            if wanted is None or observed is None:
                unknown.append(field)
                continue
            left, right = _parts(wanted), _parts(observed)
            if field == "verticals_m":
                row["verticals"] = _compare(
                    [r for p in left for r in [p.exterior, *p.interiors]],
                    [r for p in right for r in [p.exterior, *p.interiors]],
                )
                continue
            row["contours"] = _compare(
                [p.exterior for p in left], [p.exterior for p in right]
            )
            a = [r for p in left for r in p.interiors]
            b = [r for p in right for r in p.interiors]
            row["holes"] = _compare(a, b)
            row["holes_by_width_mm"] = _widths(a, b)
            x, y = shapely.union_all(left), shapely.union_all(right)
            row["missing_m2"] = x.difference(y).area
            row["extra_m2"] = y.difference(x).area
            row["overlap_m2"] = max(0, sum(p.area for p in right) - y.area)
        row["unknown"] = unknown
        rows.append(row)
    return {"pdf": truth["pdf"], "step_mm": STEP_M * 1000, "levels": rows}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("truth", type=Path)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    truth, snapshot = args.truth.read_bytes(), args.snapshot.read_bytes()
    result = evaluate(json.loads(truth), json.loads(snapshot))
    result["truth_sha256"] = hashlib.sha256(truth).hexdigest()
    result["snapshot_sha256"] = hashlib.sha256(snapshot).hexdigest()
    text = json.dumps(result, indent=2, allow_nan=False, ensure_ascii=False)
    with args.out.open("x", encoding="utf-8") as stream:
        stream.write(text)


if __name__ == "__main__":
    main()
