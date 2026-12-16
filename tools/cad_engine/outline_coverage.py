"""Контроль субпиксельной пробы: аналитическая площадь покрытия каждого пикселя."""

import argparse
import hashlib
import json
import time
from itertools import product
from pathlib import Path

import numpy as np
import pymupdf
from cad_monolith.params import Params, load_params
from monolith_view_masks import Grid, View, process
from outline_control import boundary_mm
from shapely import Polygon, box
from shapely.affinity import scale


def fixture(rate: int, k: float, phase: int) -> tuple[bytes, Polygon]:
    side, step = round(24000 / k), 6000 / k
    dx, dy = phase / 8, (phase * 3 % 8) / 8
    size = side * rate
    edges = np.arange(size)

    def rectangle(x: float, y: float, w: float, h: float) -> tuple[Polygon, np.ndarray]:
        a = round(x * rate / k) + dx
        b = round(y * rate / k) + dy
        c, d = a + w * rate / k, b + h * rate / k
        cols = np.clip(np.minimum(edges + 1, c) - np.maximum(edges, a), 0, 1)
        rows = np.clip(np.minimum(edges + 1, d) - np.maximum(edges, b), 0, 1)
        return box(a, b, c, d), rows[:, None] * cols

    outer, ink = rectangle(2000, 2000, 19850, 19180)
    inner, cut = rectangle(8000, 9000, 1200, 2350)
    truth = scale(
        Polygon(outer.exterior, [inner.exterior]), k / rate, k / rate, origin=(0, 0)
    )
    pixels = np.rint(255 - 34 * (ink - cut)).astype(np.uint8)
    with pymupdf.open() as doc:
        page = doc.new_page(width=side, height=side)
        pix = pymupdf.Pixmap(pymupdf.csGRAY, size, size, pixels.tobytes(), False)
        page.insert_image(page.rect, pixmap=pix)
        for mid in (1.5, 2.5):
            page.insert_text((step * mid - 9, 15), "6000", fontsize=8)
            page.insert_text((15, step * mid + 9), "6000", fontsize=8, rotate=90)
        return doc.tobytes(deflate=True, no_new_id=True), truth


def measure(rate: int, denom: int, phase: int, params: Params) -> dict[str, object]:
    k = denom * 25.4 / 72
    source, truth = fixture(rate, k, phase)
    row: dict[str, object] = {
        "sha": hashlib.sha256(source).hexdigest(),
        "rate": rate,
        "denom": denom,
        "phase": phase,
    }
    grid: Grid = {
        "x_pt": {s: 6000 * j / k for j, s in enumerate("123", 1)},
        "y_pt": {s: 6000 * j / k for j, s in enumerate("ABC", 1)},
        "rotation_deg": 0,
    }
    view: View = {
        "roi": 1,
        "bounds_norm": [0, 0, 1, 1],
        "axes": grid,
        "building_axes": {"A": grid},
        "line_confirmed_marks": list("123ABC"),
    }
    start = time.perf_counter()
    with pymupdf.open(stream=source, filetype="pdf") as doc:
        result, _, _ = process(
            doc, doc[0], params, [view], [], "horizontal", empty_sheet=False
        )
    row["ms"] = (time.perf_counter() - start) * 1000
    elements, diag, meta = result["elements"], result["diagnostics"], result["scale"]
    if (
        not isinstance(elements, list)
        or not isinstance(diag, dict)
        or not isinstance(meta, dict)
    ):
        raise TypeError("invalid_result")
    (part,) = (e["polygons_pt"][0] for e in elements if e["class"] == "slab")
    row["geometry"] = hashlib.sha256(json.dumps(part).encode()).hexdigest()
    fit = diag["view_profiles"]["1"].get("coverage_outline")
    row["suggested"] = bool(fit)
    row["holes"] = sum(e["class"] == "slab_hole" for e in elements)
    row["scale_error_pct"] = abs(meta["mm_per_pt"] / k - 1) * 100
    for name, rings in (("mask", part), ("review", fit["rings_pt"] if fit else part)):
        shape = scale(
            Polygon(rings[0], rings[1:]),
            meta["mm_per_pt"],
            meta["mm_per_pt"],
            origin=(0, 0),
        )
        if not shape.is_valid or len(shape.interiors) != 1:
            raise ValueError("topology_changed")
        hole = Polygon(shape.interiors[0])
        target = Polygon(truth.interiors[0])
        row[name] = {
            "p95": max(
                boundary_mm(shape, truth)["p95"], boundary_mm(truth, shape)["p95"]
            ),
            "missing_m2": (truth - shape).area / 1e6,
            "extra_m2": (shape - truth).area / 1e6,
            "net_pct": 100 * abs(shape.area / truth.area - 1),
            "hole_iou": hole.intersection(target).area / hole.union(target).area,
        }
    return row


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    params = load_params(None)
    rows = [
        measure(r, k, i, params)
        for r, k, i in product((2, 3, 4), (100, 150, 200), range(8))
    ]
    with args.out.open("x", encoding="utf-8") as file:
        json.dump({"rows": rows}, file, allow_nan=False)


if __name__ == "__main__":
    main()
