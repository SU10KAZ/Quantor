"""Контроль от PDF и заданной сетки до локальных кандидатов; только интерпретатор CAD."""

from __future__ import annotations

import argparse
import hashlib
import json
import time
from itertools import product
from pathlib import Path
from statistics import median

import numpy as np
import pymupdf
import shapely
from cad_monolith.params import load_params
from cad_monolith.version import GENERATOR_VERSION
from monolith_view_masks import Grid, View, process
from shapely.geometry import Polygon, box


def fixture(denom: int, kind: str, width: int) -> tuple[bytes, View, Polygon]:
    k = denom * 25.4 / 72
    step = 6000 / k
    side = round(24000 / k)
    outer = (2000, 2000, 22000, 22000)
    void = (8300, 7900, 8300 + width, 10300)
    truth = Polygon(box(*outer).exterior, [box(*void).exterior])
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=side, height=side)
        if kind == "vector":
            shape = page.new_shape()
            for bounds in (outer, void):
                shape.draw_rect(tuple(v / k for v in bounds))
            shape.finish(color=None, fill=(0.87,) * 3, even_odd=True)
            shape.commit()
            page.draw_rect((60, 60, 68, 68), color=None, fill=(0.87,) * 3)
        else:
            channels = 1 if kind == "gray" else 3
            pixels = np.full((2 * side, 2 * side, channels), 255, dtype=np.uint8)
            for rect, tone in ((outer, 221), (void, 255)):
                a, b, c, d = (round(2 * v / k) for v in rect)
                pixels[b:d, a:c] = tone
            count = 1 if kind == "single" else 2
            if count == 2:
                pixels[:, side - 1 : side + 1] = 255
            space = pymupdf.csRGB if channels == 3 else pymupdf.csGRAY
            for i, tile in enumerate(np.split(pixels, count, axis=1)):
                pix = pymupdf.Pixmap(
                    space, tile.shape[1], 2 * side, tile.tobytes(), False
                )
                page.insert_image(
                    (i * side / count, 0, (i + 1) * side / count, side), pixmap=pix
                )
            if kind == "mixed":
                for pos in (4000, 5000):
                    page.draw_rect(
                        (pos / k, pos / k, (pos + 500) / k, (pos + 500) / k),
                        color=None,
                        fill=(0.87,) * 3,
                    )
        for mid in (1.5, 2.5):
            page.insert_text((step * mid - 9, 15), "6000", fontsize=8)
            page.insert_text((15, step * mid + 9), "6000", fontsize=8, rotate=90)
        raw = pdf.tobytes(deflate=True, no_new_id=True)
    grid: Grid = {
        "x_pt": {key: step * i for i, key in enumerate("123", 1)},
        "y_pt": {key: step * i for i, key in enumerate("ABC", 1)},
        "rotation_deg": 0,
    }
    view: View = {
        "roi": 1,
        "bounds_norm": [0.0, 0.0, 1.0, 1.0],
        "building_axes": {"A": grid},
        "axes": grid,
        "line_confirmed_marks": list("123ABC"),
    }
    return raw, view, truth


def boundary_mm(source: Polygon, target: Polygon) -> dict[str, float]:
    """Равномерные пробы каждой границы через ≤25 мм, отдельно по направлению."""
    distances = []
    for ring in [source.exterior, *source.interiors]:
        n = max(1, int(np.ceil(ring.length / 25)))
        points = shapely.line_interpolate_point(
            ring, (np.arange(n) + 0.5) * ring.length / n
        )
        distances.append(shapely.distance(points, target.boundary))
    values = np.concatenate(distances)
    return {"median": float(np.median(values)), "p95": float(np.percentile(values, 95))}


def opening_metrics(
    truth: Polygon, candidates: list[Polygon], openings: list[Polygon]
) -> dict[str, object]:
    """В каждой пробе ровно один эталон. Дубли не могут повысить полноту."""
    (ring,) = truth.interiors
    expected = Polygon(ring)

    def iou(shape: Polygon) -> float:
        common = shape.intersection(expected).area
        return common / (shape.area + expected.area - common)

    best = max(openings, key=iou, default=None)
    candidate_iou = max(map(iou, candidates), default=0.0)
    found = best is not None and iou(best) >= 0.5
    return {
        "candidate_iou": candidate_iou,
        "candidate_hit": candidate_iou >= 0.5,
        "matched": found,
        "extra": len(openings) - int(found),
        "hole_truth_to_result_mm": boundary_mm(expected, best) if best is not None else None,
        "hole_result_to_truth_mm": boundary_mm(best, expected) if best is not None else None,
    }


def width_metrics(rows: list[dict[str, object]], width: int) -> dict[str, object]:
    scoped = [r for r in rows if r["width_mm"] == width]
    matches = sum(r.get("matched") is True for r in scoped)
    found = sum(n for r in scoped if isinstance(n := r.get("openings"), int))
    return {
        "expected": len(scoped),
        "candidates_hit": sum(r.get("candidate_hit") is True for r in scoped),
        "matched": matches,
        "found": found,
        "recall": matches / len(scoped) if scoped else None,
        "precision": matches / found if found else None,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument(
        "--pdfs", action="store_true", help="Сохранить синтетику без ответов"
    )
    args = parser.parse_args()
    args.out.mkdir()
    params = load_params(None)
    rows = []
    durations = []
    kinds = ("rgb", "gray", "single", "mixed", "vector")
    for i, (denom, kind, width) in enumerate(
        product((50, 100, 200), kinds, (200, 450)), 1
    ):
        raw, view, truth = fixture(denom, kind, width)
        if args.pdfs:
            (args.out / f"view-{i:02}.pdf").write_bytes(raw)
        row: dict[str, object] = {
            "id": i,
            "denom": denom,
            "source": kind,
            "width_mm": width,
            "sha256": hashlib.sha256(raw).hexdigest(),
        }
        rows.append(row)
        start = time.perf_counter()
        try:
            with pymupdf.open(stream=raw, filetype="pdf") as doc:
                result, _, _ = process(
                    doc, doc[0], params, [view], [], "horizontal", empty_sheet=False
                )
        except (ValueError, RuntimeError) as error:
            row["failure"] = str(error)
            continue
        finally:
            row["elapsed_ms"] = 1000 * (time.perf_counter() - start)
        scale = result["scale"]
        elements = result["elements"]
        if not isinstance(scale, dict) or not isinstance(elements, list):
            raise TypeError("invalid_result")
        k = scale["mm_per_pt"]
        slabs = [el for el in elements if el["class"] == "slab"]
        if len(slabs) != 1 or len(slabs[0]["polygons_pt"]) != 1:
            row["failure"] = "ambiguous_slab"
            continue
        rings = slabs[0]["polygons_pt"][0]
        actual = Polygon(
            np.asarray(rings[0]) * k, [np.asarray(r) * k for r in rings[1:]]
        )
        openings = [
            Polygon(np.asarray(p[0]) * k, [np.asarray(h) * k for h in p[1:]])
            for el in elements
            if el["class"] == "slab_hole"
            for p in el["polygons_pt"]
        ]
        candidates = [Polygon(ring) for ring in actual.interiors]
        row.update(opening_metrics(truth, candidates, openings))
        if isinstance(row["elapsed_ms"], float):
            durations.append(row["elapsed_ms"])
        row.update(
            scale_error=abs(k / (denom * 25.4 / 72) - 1),
            net_error=abs(actual.area / truth.area - 1),
            rings=len(actual.interiors),
            openings=len(openings),
            review=sum(e["class"] == "review" for e in elements),
            truth_to_result_mm=boundary_mm(truth, actual),
            result_to_truth_mm=boundary_mm(actual, truth),
        )
    report = {
        "generator": GENERATOR_VERSION,
        "synthetic": True,
        "median_processed_ms": median(durations) if durations else None,
        "cases": len(rows),
        "completed": sum("failure" not in r for r in rows),
        "one_opening": sum(r.get("openings") == r.get("rings") == 1 for r in rows),
        "by_width_mm": {w: width_metrics(rows, w) for w in (200, 450)},
    }
    print(json.dumps(report))
    (args.out / "control.json").write_text(
        json.dumps({**report, "results": rows}, indent=2, allow_nan=False),
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
