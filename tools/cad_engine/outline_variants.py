"""Контроль геометрии на 36 разных формах × 5 способов печати. Только CAD-worker."""

import argparse
import hashlib
import json
import time
from itertools import product
from pathlib import Path

import numpy as np
import pymupdf
from cad_monolith.params import Params, load_params
from cad_monolith.version import GENERATOR_VERSION
from monolith_view_masks import Grid, View, process
from outline_control import boundary_mm
from PIL import Image, ImageDraw
from shapely import Polygon, box, union_all
from shapely.affinity import rotate, scale
from site_boundary import _widths, unique_matches


def plan(i: int) -> Polygon:
    w, h = 3000 + 80 * i, 2800 + 50 * i
    outlines = [
        box(2000, 2000, 22000, 22000) - box(22000 - w, 22000 - h, 23000, 23000),
        box(2000, 2000, 22000, 22000) - box(12000 - w, 22000 - h, 12000 + w, 23000),
        Polygon(
            [
                (2000, 2000),
                (22000 - w, 2000),
                (22000, 2000 + h),
                (22000, 22000),
                (2000 + w, 22000),
                (2000, 22000 - h),
            ]
        ),
    ]
    shell = rotate(outlines[i % 3], 90 * (i // 3 % 4), origin=(12000, 12000))
    if not isinstance(shell, Polygon):
        raise TypeError("invalid_shell")
    apertures = [
        box(8100, 7900, 8300, 10300),
        box(11800, 10600, 12200, 13000),
        box(14000, 14000, 15400, 15400),
    ]
    shape = Polygon(shell.exterior, [p.exterior for p in apertures[: i // 3 % 4]])
    if not shape.is_valid:
        raise ValueError("invalid_truth")
    return shape


def fixture(truth: Polygon, kind: str, k: float) -> bytes:
    side, step = round(24000 / k), 6000 / k
    with pymupdf.open() as doc:
        page = doc.new_page(width=side, height=side)
        paths = [
            [(x / k, y / k) for x, y in r.coords]
            for r in [truth.exterior, *truth.interiors]
        ]
        if kind == "vector":
            shape = page.new_shape()
            for path in paths:
                shape.draw_polyline(path)
            shape.finish(color=None, fill=(0.87,) * 3, even_odd=True)
            shape.commit()
            page.draw_rect((60, 60, 68, 68), color=None, fill=(0.87,) * 3)
        else:
            image = Image.new("RGB", (2 * side, 2 * side), "white")
            draw = ImageDraw.Draw(image)
            for n, path in enumerate(paths):
                draw.polygon(
                    [(round(x * 2), round(y * 2)) for x, y in path],
                    fill="white" if n else (221, 221, 221),
                )
            count = 1 if kind == "single" else 2
            if count == 2:
                draw.rectangle((side - 1, 0, side, side * 2 - 1), fill="white")
            width = 2 * side // count
            for n in range(count):
                tile = image.crop((width * n, 0, width * (n + 1), side * 2))
                if kind == "gray":
                    tile = tile.convert("L")
                space = pymupdf.csGRAY if kind == "gray" else pymupdf.csRGB
                pix = pymupdf.Pixmap(space, width, side * 2, tile.tobytes(), False)
                page.insert_image(
                    (width * n / 2, 0, width * (n + 1) / 2, side), pixmap=pix
                )
            if kind == "mixed":
                for pos in (8000, 9000):
                    page.draw_rect(
                        (pos / k, 4000 / k, (pos + 500) / k, 4500 / k),
                        color=None,
                        fill=(0.87,) * 3,
                    )
        for mid in (1.5, 2.5):
            page.insert_text((step * mid - 9, 15), "6000", fontsize=8)
            page.insert_text((15, step * mid + 9), "6000", fontsize=8, rotate=90)
        return doc.tobytes(deflate=True, no_new_id=True)


def measure(i: int, kind: str, params: Params) -> dict[str, object]:
    truth = plan(i)
    denom = (100, 150, 200)[(i % 3 + i // 12) % 3]
    k = denom * 25.4 / 72
    source = fixture(truth, kind, k)
    grid: Grid = {
        "x_pt": {s: 6000 * j / k for j, s in enumerate("123", 1)},
        "y_pt": {s: 6000 * j / k for j, s in enumerate("ABC", 1)},
        "rotation_deg": 0,
    }
    view: View = {
        "roi": 1,
        "bounds_norm": [0.0, 0.0, 1.0, 1.0],
        "building_axes": {"A": grid},
        "axes": grid,
        "line_confirmed_marks": list("123ABC"),
    }
    expected = [Polygon(r) for r in truth.interiors]
    row: dict[str, object] = {
        "i": i,
        "kind": kind,
        "denom": denom,
        "expected": len(expected),
        "sha": hashlib.sha256(source).hexdigest(),
    }
    start = time.perf_counter()
    try:
        with pymupdf.open(stream=source, filetype="pdf") as doc:
            result, _, _ = process(
                doc, doc[0], params, [view], [], "horizontal", empty_sheet=False
            )
    except ValueError as exc:
        row["refusal"] = str(exc)
        result = {}
    row["ms"] = (time.perf_counter() - start) * 1000
    meta = result.get("scale")
    fitted = meta.get("mm_per_pt") if isinstance(meta, dict) else None
    elements = result.get("elements", [])
    if not isinstance(elements, list):
        raise TypeError("invalid_elements")
    row["geometry"] = hashlib.sha256(
        json.dumps([(e["class"], e["polygons_pt"]) for e in elements]).encode()
    ).hexdigest()
    row["scale_error_pct"] = abs(fitted / k - 1) * 100 if fitted else None

    def polys(label: str) -> list[Polygon]:
        return [
            Polygon(np.asarray(p[0]) * fitted, [np.asarray(r) * fitted for r in p[1:]])
            for e in elements
            if fitted and e["class"] == label
            for p in e["polygons_pt"]
        ]

    slabs, holes = polys("slab"), polys("slab_hole")
    actual = union_all(slabs)
    row.update(
        slabs=len(slabs),
        found=len(holes),
        matched=len(unique_matches(expected, holes)),
        missing_m2=(truth - actual).area / 1e6,
        extra_m2=(actual - truth).area / 1e6,
        net_pct=100 * abs(actual.area / truth.area - 1),
        iou=truth.intersection(actual).area / truth.union(actual).area,
    )

    def rings(shapes: list[Polygon]) -> list:
        return [scale(p, 0.001, 0.001, origin=(0, 0)).exterior for p in shapes]

    row["widths"] = _widths(rings(expected), rings(holes))
    if isinstance(actual, Polygon) and not actual.is_empty:
        row["forward"] = boundary_mm(truth, actual)
        row["reverse"] = boundary_mm(actual, truth)
        row["holes_in_slab"] = len(actual.interiors)
    return row


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    params = load_params(None)
    kinds = ("rgb", "vector", "gray", "mixed", "single")
    rows = [measure(i, kind, params) for i, kind in product(range(36), kinds)]
    with args.out.open("x", encoding="utf-8") as file:
        json.dump({"engine": GENERATOR_VERSION, "rows": rows}, file, allow_nan=False)


if __name__ == "__main__":
    main()
