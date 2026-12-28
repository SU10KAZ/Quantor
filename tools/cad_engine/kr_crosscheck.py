"""Сверка после выгрузки группы. Все результаты остаются предложениями."""

import argparse
import json
from pathlib import Path

import pymupdf
from app.contracts.cad_monolith import MonolithPagesFile
from app.contracts.cad_slab_preview import CadSheetBuildingRead
from kr_axis_bubbles import page_grids
from kr_model_checks import local_grid, proposals, sections, storey_chains
from kr_recovery import _position
from kr_review_files import changes, digest, openings, read_group
from kr_section_pages import SectionBook


def frames(report, raw, masks):
    model = CadSheetBuildingRead.model_validate_json(raw.read_bytes())
    data = masks.read_bytes()
    if not (
        model.source_sha256 == report["source_sha256"]
        and str(model.revision_id) == report["revision_id"]
        and model.masks_sha256 == digest(data) == report["masks_sha256"]
        and raw.stem == report["group"]
    ):
        raise ValueError("Разные входные данные модели и реестра")
    views, _ = _position(model, MonolithPagesFile.model_validate_json(data))
    ref = local_grid(views[model.reference])
    controls = {
        key: proposals(local_grid(view), {model.reference: ref}, confirmed_scale=True)
        for key, view in views.items()
        if key != model.reference
    }
    return {
        "reference": model.reference,
        "grid": ref,
        "checks": controls,
        "accepted": False,
    }


def architecture(pdf, manifest, params, scale, targets):
    """На входе результаты одного запуска АР по одному листу. Порядок листов в params от нуля."""
    data = pdf.read_bytes()
    conf = json.loads(params.read_bytes())
    run = json.loads(manifest.read_bytes())
    if (
        digest(data) != run["input"]["sha256"]
        or digest(params.read_bytes()) != run["params_sha256"]
    ):
        raise ValueError("Смешаны запуски АР")
    if (
        len(conf["pages"]) != 1
        or type(conf["pages"][0]) is not int
        or conf["pages"][0] < 0
    ):
        raise ValueError("Требуется ровно одна страница")
    page = conf["pages"][0] + 1
    if (
        scale.resolve()
        != (manifest.parent / "views" / f"p{page:03}_v01" / "scale.json").resolve()
    ):
        raise ValueError("Масштаб другого вида")
    sc = json.loads(scale.read_bytes())
    if (
        sc.get("geometry_checks_passed") is not True
        or sc["status"] != "dimension_checks_passed"
    ):
        return {
            "page": page,
            "code": "unconfirmed_scale",
            "groups": {},
            "accepted": False,
        }
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        grids = page_grids(doc[page - 1], sc["mm_per_pdf_point_fitted"])
    groups = {
        k: dict(axes=g, **proposals(g, targets, confirmed_scale=True))
        for k, g in grids.items()
    }
    return {
        "page": page,
        "groups": groups,
        "code": "checked" if groups else "no_grid",
        "accepted": False,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ifc", type=Path)
    parser.add_argument("--previous", type=Path)
    parser.add_argument("--pdf", type=Path)
    parser.add_argument("--frames", nargs=2, type=Path, metavar=("MODEL", "MASKS"))
    args = parser.parse_args()
    current = read_group(args.ifc)
    report, rows, _ = current
    out = {
        "accepted": False,
        "ifc_sha256": report["ifc_sha256"],
        "openings": openings(*current),
    }
    if args.previous:
        out["difference"] = changes(read_group(args.previous), current)
    if args.pdf:
        sha = report["source_sha256"]
        book = SectionBook.read(args.pdf, sha)
        plans = {int(r["view"].partition(".")[0]) for r in rows}
        out["plates"] = sections(rows, book, sha, plans)
        out["intervals"] = storey_chains(rows, book, sha, plans)
    if args.frames:
        out["frames"] = frames(report, *args.frames)
    print(json.dumps(out, ensure_ascii=False, allow_nan=False))


if __name__ == "__main__":
    main()
