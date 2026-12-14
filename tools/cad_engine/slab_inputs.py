"""Prepare audited plan_review inputs for Quantor. Run in the isolated CAD environment."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
from pathlib import Path

from shapely import MultiPolygon, Polygon


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def check(ok: bool, label: str) -> None:
    if not ok:
        raise ValueError(label)


def prepare(pdf: Path, run: Path, alignment: Path, evidence: Path, out: Path) -> None:
    snapshot = digest(run / "index.json")
    index = json.loads((run / "index.json").read_bytes())
    qa = json.loads((run / "qa.json").read_bytes())
    projection = json.loads((run / "projection.json").read_bytes())
    proof = json.loads(evidence.read_bytes())
    axes = json.loads(alignment.read_bytes())
    check(
        index["schema"] == "mask_review.v2" and proof["schema"] == "quantor.plan_review.v1",
        "schema",
    )
    check(proof["status"] == "candidates" and not qa["errors"], "QA")
    check(snapshot == qa["index"] == projection["index"] == proof["index"], "snapshot")
    check(digest(pdf) == index["pdf"] == axes["source_sha256"], "PDF")
    check(
        digest(alignment) == projection["alignment"] and axes["axes_sha256"] == index["axes"],
        "axes",
    )
    check(proof["records"].keys() == index["records"].keys(), "evidence coverage")
    views: dict[str, object] = {}
    for key, row in index["records"].items():
        if not row.get("counts", {}).get("slab"):
            continue
        check(bool(re.fullmatch(r"[1-9]\d*\.[1-9]\d*", key)), "view")
        path = run / f"{key}.json"
        record = proof["records"][key]
        check(digest(path) == record["mask_sha256"] == row["sha256"], key)
        grid = record["grid"]
        check(grid == row["buildings"][0] and bool(re.fullmatch(r"[\w-]+", grid)), "grid")
        view = f"{key}.{grid}"
        info = axes["views"][view]
        ref = axes["base"][grid]
        base = axes["views"][ref]
        check(base["building"] == info["building"] == grid and not base["warnings"], "reference")
        scale = alignment.parent / f"{view}.scale.json"
        check(digest(scale) == index["scales"][view], "scale hash")
        factor = json.loads(scale.read_bytes())["mm_per_pdf_point_fitted"]
        check(factor == info["fit"]["mm_per_pdf_point_fitted"] > 0, "scale")
        ratio = base["fit"]["mm_per_pdf_point_fitted"]
        check(base["fit"]["confirmed"] and ratio > 0, "reference scale")
        origin_x = base["segments"][f"1/{grid}"][0][0]
        origin_y = base["segments"][f"А/{grid}"][0][1]
        a, b, c, d, tx, ty = axes["pairs"][ref][view]["display_matrix"]
        check(
            max(abs(a * ratio - factor), abs(d * ratio - factor), abs(b), abs(c)) < 1e-8,
            "transform",
        )
        parts = json.loads(path.read_bytes())["slab"]
        geometry = MultiPolygon([Polygon(p[0], p[1:]) for p in parts])
        check(geometry.is_valid and geometry.area > 0 and len(parts) == row["counts"]["slab"], key)
        # У общих планов проекция задаёт диапазон, а не значения в порядке корпусов.
        areas = [
            geometry.area
            * (axes["views"][f"{key}.{g}"]["fit"]["mm_per_pdf_point_fitted"] / 1000) ** 2
            for g in row["buildings"]
        ]
        bounds = projection["records"][key]["areas_m2"]["net"]
        check(
            all(
                math.isclose(x, y, rel_tol=0, abs_tol=1e-5)
                for x, y in zip([min(areas), max(areas)], bounds, strict=True)
            ),
            key,
        )
        fit = info["fit"]
        views[key] = {
            "grid": grid,
            "grid_count": len(row["buildings"]),
            "mask_sha256": row["sha256"],
            "axes_ok": not info["warnings"],
            "scale_ok": fit["confirmed"]
            and min(fit["digits_controls"], fit["letters_controls"]) > 0,
            "mm_per_pt": factor,
            "offset_mm": [(tx - origin_x) * ratio, (origin_y - ty) * ratio],
            "rings_pt": [
                [[list(xy) for xy in ring.coords] for ring in [p.exterior, *p.interiors]]
                for p in geometry.geoms
            ],
            "control_m2": bounds[0] if len(areas) == 1 else areas[0],
            "section": record["control_page"],
            "thickness_mm": record["thickness_mm"],
            "floors": [
                {
                    "floor": floor,
                    "top_mm": record["tops_mm"].get(str(floor)),
                    "checked": record["checked"].get(str(floor), False),
                }
                for floor in record["floors"]
            ],
        }
    data = {
        "version": "slab_inputs.v1",
        "pdf": index["pdf"],
        "snapshot": snapshot,
        "evidence": digest(evidence),
        "alignment": digest(alignment),
        "views": views,
    }
    encoded = json.dumps(data, allow_nan=False, separators=(",", ":"))
    with out.open("x", encoding="utf-8") as stream:
        stream.write(encoded)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("pdf", "run", "alignment", "evidence", "out"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    prepare(args.pdf, args.run, args.alignment, args.evidence, args.out)
