"""Отказ масштаба защищённого листа не роняет том и не меняет прежнюю маску."""

import copy
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

import cad_monolith
import monolith_view_masks as view_masks
import pymupdf
import pytest
from cad_monolith.params import load_params

GENERATORS = Path(cad_monolith.__file__).resolve().parents[2]
SCALE = {
    "status": "confirmed",
    "mm_per_pt": 35.28,
    "source": "axis_grid",
    "engine_status": "dimension_checks_passed",
}


def _diagnostics() -> dict[str, Any]:
    return {
        "rotation": 0,
        "page_size_pt": [800.0, 600.0],
        "region_candidates": [
            {
                "roi": 1,
                "bounds_norm": [0, 0, 1, 1],
                "axes": {"x_pt": {"1": 1}, "y_pt": {"А": 1}, "rotation_deg": 0},
                "building_axes": {},
            }
        ],
    }


def _run(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    refused: set[int],
    *,
    verified: float = 35.28,
    stale: bool = False,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    pdf = tmp_path / "plans.pdf"
    with pymupdf.open() as document:
        for _ in range(3):
            document.new_page(width=800, height=600)
        document.save(pdf)
    digest = hashlib.sha256(pdf.read_bytes()).hexdigest()
    params = GENERATORS / "cad_monolith/params/v1.json"
    common: dict[str, Any] = {
        "schema": "test",
        "generator_version": "test",
        "source": {"pdf_sha256": digest},
        "params": {"sha256": load_params(params).sha256},
        "volume_profile": None,
    }
    fresh = [
        {
            "page": n,
            "status": "ok",
            "sheet": {"kind": "horizontal"},
            "elements": [],
            "diagnostics": _diagnostics(),
        }
        for n in (1, 2, 3)
    ]
    prior = copy.deepcopy(fresh)
    for row in prior:
        row["sheet"]["mode"] = "revit_raster_tiles"
        row["elements"] = [
            {"id": f"w{row['page']}", "class": "wall", "polygons_pt": [], "details": {}}
        ]
        row["diagnostics"]["view_scales"] = {"1": dict(SCALE)}
        row["diagnostics"]["raster_stairs"] = [{"roi": 1, "bounds_pt": [1, 1, 2, 2]}]
        if stale:
            row["diagnostics"]["protected_scale_rejection"] = "scale_conflict"
            row["diagnostics"]["scale_rejection"] = {"axis_fit": {}}

    def process(
        _pdf: pymupdf.Document, page: pymupdf.Page, *_args: object, **_kwargs: object
    ) -> tuple[dict[str, object], None, dict[tuple[str, int], int]]:
        if page.number + 1 in refused:
            raise view_masks.ScaleError("printed_scale_veto", {"axis_fit": {"k": 1}})
        scales = {"1": dict(SCALE, mm_per_pt=verified)}
        return {"review": {}, "scales": scales}, None, {}

    monkeypatch.setattr(view_masks, "process", process)
    files = {
        "masks": {**common, "pages": fresh},
        "axes": {**common, "pages": fresh},
        "protected-masks": {**common, "pages": prior},
        "exclusions": {"1": [], "2": [], "3": []},
    }
    argv = ["monolith_view_masks.py"]
    for name, data in files.items():
        path = tmp_path / f"{name}.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        argv += [f"--{name}", str(path)]
    out = tmp_path / "out.json"
    argv += ["--pdf", str(pdf), "--params", str(params), "--out", str(out)]
    argv += ["--generators", str(GENERATORS), "--legacy-pages", "1", "2", "3"]
    monkeypatch.setattr(sys, "argv", argv)
    monkeypatch.setattr(sys, "path", list(sys.path))
    view_masks.main()
    return prior, json.loads(out.read_bytes())["pages"]


def test_refused_protected_sheet_keeps_mask_and_others_are_processed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    prior, pages = _run(tmp_path, monkeypatch, {2})
    assert [p["elements"] for p in pages] == [p["elements"] for p in prior]
    assert [p["status"] for p in pages] == ["ok"] * 3
    refused = pages[1]["diagnostics"]
    assert refused["protected_scale_rejection"] == "printed_scale_veto"
    assert refused["scale_rejection"] == {"axis_fit": {"k": 1}}
    # Прежние проверенные масштабы и подсказки отказавшего листа не тронуты.
    assert refused["view_scales"] == prior[1]["diagnostics"]["view_scales"]
    assert refused["raster_stairs"] == prior[1]["diagnostics"]["raster_stairs"]
    assert refused["protected_source"]["generator_version"] == "test"
    for page in (pages[0], pages[2]):
        assert "protected_scale_rejection" not in page["diagnostics"]
        assert "raster_stairs" not in page["diagnostics"]


def test_successful_recheck_clears_previous_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, pages = _run(tmp_path, monkeypatch, set(), stale=True)
    for page in pages:
        assert "protected_scale_rejection" not in page["diagnostics"]
        assert "scale_rejection" not in page["diagnostics"]


def test_other_protected_difference_still_fails_the_job(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(ValueError, match="different_protected_scale"):
        _run(tmp_path, monkeypatch, {2}, verified=36.0)
