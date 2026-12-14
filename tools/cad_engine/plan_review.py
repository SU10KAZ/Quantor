"""Offline CAD worker: attach shape and level evidence to a verified mask snapshot."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from dataclasses import asdict
from pathlib import Path

import pymupdf
from shapely.geometry import Polygon
from shapely.ops import unary_union

if __name__ == "__main__" and Path(__file__).parent == Path("/opt/cad-engine/runner"):
    sys.path.insert(0, "/opt/cad-engine/generators/cad_monolith")

from cad_monolith.params import load_params
from cad_monolith.plan_evidence import (
    Line,
    floors,
    section_pairs,
    shape_evidence,
    slab_tags,
    table_levels,
)


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def require(ok: bool, message: str) -> None:
    if not ok:
        raise ValueError(message)


def lines_of(page: pymupdf.Page) -> list[Line]:
    result: list[Line] = []
    for block in page.get_text("dict", flags=0)["blocks"]:
        for line in block.get("lines", []):
            text = "".join(span["text"] for span in line["spans"]).strip()
            rect = pymupdf.Rect(line["bbox"]) * page.rotation_matrix
            result.append(Line(text, (rect.x0, rect.y0, rect.x1, rect.y1)))
    return result


def review(
    pdf: Path, run: Path, alignment: Path, regions: Path, out: Path,
    sections: dict[str, int],
) -> None:
    index = json.loads((run / "index.json").read_bytes())
    sha = digest(run / "index.json")
    qa = json.loads((run / "qa.json").read_bytes())
    projection = json.loads((run / "projection.json").read_bytes())
    params = load_params(None)
    require(index["schema"] == "mask_review.v2", "schema")
    require(not qa["errors"] and qa["index"] == sha == projection["index"], "unverified")
    require(digest(pdf) == index["pdf"] and index["params"] == params.sha256, "revision")
    require(digest(regions) == index["regions"], "regions")
    require(digest(alignment) == projection["alignment"], "alignment")
    align = json.loads(alignment.read_bytes())
    require(align["axes_sha256"] == index["axes"], "axes")
    require(align["source_sha256"] == index["pdf"], "pdf")
    pages = json.loads(regions.read_bytes())["pages"]
    expected = {
        f"{page}.{roi}"
        for page, meta in pages.items()
        for roi in range(1, len(meta.get("plan_regions_norm") or []) + 1)
    }
    require(bool(expected) and expected == index["records"].keys(), "incomplete ROI")
    grids = {
        f"{key}.{building}"
        for key, row in index["records"].items()
        for building in row["buildings"]
    }
    require(grids == align["views"].keys() == index["scales"].keys(), "incomplete grids")
    missing = {key for key, row in index["records"].items() if not row["buildings"]}
    require(missing == {f"{p}.{i}" for p, i in align["empty"]}, "missing grid status")
    require(expected - missing == projection["records"].keys(), "incomplete projections")
    require(set(sections) <= {v["building"] for v in align["views"].values()}, "section grid")
    records: dict[str, object] = {}
    levels_by_grid: dict[str, dict[int, tuple[int, str]]] = {}
    with pymupdf.open(pdf) as doc:
        controls: dict[str, set[int]] = {}
        for building, number in sections.items():
            require(1 <= number <= len(doc), "section page")
            source = lines_of(doc[number - 1])
            require(any(s.text.casefold().startswith("разрез ") for s in source), "section")
            controls[building] = {z for s in source if (z := s.z_mm) is not None}
        for key, row in index["records"].items():
            number, roi = map(int, key.split("."))
            require(key == f"{number}.{roi}" and 1 <= number <= len(doc) and roi >= 1, "key")
            if not row["buildings"]:
                records[key] = {"blocked": "no_grid"}
                continue
            path = run / f"{key}.json"
            require(digest(path) == row["sha256"], "mask")
            layers = json.loads(path.read_bytes())
            page = doc[number - 1]
            meta = pages[str(number)]
            w, h = page.rect.width, page.rect.height
            a, b, c, d = meta["plan_regions_norm"][roi - 1]
            bounds = [a*w, b*h, c*w, d*h]
            require(0 <= a < c <= 1 and 0 <= b < d <= 1, "invalid ROI")
            require(len(set(row["buildings"])) == len(row["buildings"]), "duplicate grid")
            for grid in row["buildings"]:
                current = align["views"][f"{key}.{grid}"]
                require((current["page"], current["roi"], current["building"])
                        == (number, roi, grid), "grid identity")
                require(current["size"] == [w, h] and current["rotation"] == page.rotation, "page")
                require(len(current["bounds"]) == 4 and all(
                    math.isclose(x, y, rel_tol=0, abs_tol=1e-5)
                    for x, y in zip(current["bounds"], bounds, strict=True)
                ), "grid bounds")
                fit = current["fit"]
                scale = fit["mm_per_pdf_point_fitted"]
                require(fit["confirmed"] is True and math.isfinite(scale) and scale > 0, "scale")
            view = align["views"][f"{key}.{row['buildings'][0]}"]
            excluded = [(a*w, b*h, c*w, d*h) for a,b,c,d in meta["exclude_regions_norm"]]
            lines = lines_of(page)
            tags = slab_tags(lines, tuple(view["bounds"]), excluded)
            levels = floors(view["title"] or "")
            table = table_levels(lines, levels) if len(meta["plan_regions_norm"]) == 1 else {}
            tops = {n: line.z_mm for n, line in table.items()}
            if len(levels) == 1 and tags and all(t.top for t in tags):
                direct = {t.top.z_mm for t in tags if t.top}
                if len(direct) == 1:
                    tops[levels[0]] = direct.pop()
            openings = [Polygon(r[0], r[1:]) for r in layers["openings"]]
            slab = unary_union([Polygon(r[0], r[1:]) for r in layers["slab"]])
            thickness = sorted({t.thickness_mm for t in tags}) if layers["slab"] else []
            building = view["building"]
            pairs = []
            if (not tops and len(levels) == 1 and len(thickness) == 1
                    and len(row["buildings"]) == 1 and len(meta["plan_regions_norm"]) == 1
                    and building in controls and not any(t.top for t in tags)):
                pairs = section_pairs(lines, thickness[0], controls[building])
                if pairs:
                    tops[levels[0]] = pairs[0][0].z_mm
            if len(row["buildings"]) == 1 and layers["slab"]:
                for floor, z in tops.items():
                    if z is None or z not in controls.get(building, set()):
                        continue
                    group = levels_by_grid.setdefault(building, {})
                    require(floor not in group, f"ambiguous floor {building}/{floor}")
                    group[floor] = (z, key)
            k = view["fit"]["mm_per_pdf_point_fitted"]
            verticals = [
                asdict(shape_evidence(
                    Polygon(r[0], r[1:]), openings, k, params,
                    None if slab.is_empty else slab.bounds,
                ))
                for r in layers["vertical"]
            ]
            records[key] = {
                "vertical": verticals, "floors": levels, "tops_mm": tops,
                "tags": [asdict(t) for t in tags], "table": {n: asdict(t) for n,t in table.items()},
                "thickness_mm": thickness,
                "section_pairs": [[asdict(a), asdict(b)] for a,b in pairs],
                "control_page": sections.get(building),
                "checked": {n: z in controls.get(building, set()) for n,z in tops.items()},
                "grid": view["building"], "mask_sha256": row["sha256"],
            }
    ledger: list[dict[str, object]] = []
    for grid, group in levels_by_grid.items():
        for floor, (z, key) in sorted(group.items()):
            previous = group.get(floor - 1)
            step = z - previous[0] if previous else None
            require(step is None or step > 0, "non-increasing levels")
            ledger.append({"grid": grid, "floor": floor, "top_mm": z, "step_mm": step, "roi": key})
    data = {"schema": "quantor.plan_review.v1", "index": sha, "records": records, "ledger": ledger,
            "adapter": digest(Path(__file__)), "status": "candidates"}
    with out.open("x", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False, allow_nan=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("pdf", "run", "alignment", "regions", "out"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("--section", nargs=2, action="append", default=[])
    args = parser.parse_args()
    mapping = {b: int(n) for b,n in args.section}
    require(len(mapping) == len(args.section), "duplicate building")
    review(args.pdf, args.run, args.alignment, args.regions, args.out, mapping)
