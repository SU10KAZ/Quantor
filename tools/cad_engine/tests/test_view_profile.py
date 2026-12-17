"""Контракт между общим CLI генератора и локальным проходом с заданной сеткой."""

import json
import sys
from pathlib import Path

import monolith_view_masks
import pymupdf
import pytest
from cad_monolith import cli, raster_tiles
from cad_monolith.params import DEFAULT_PARAMS_PATH
from cad_monolith.profile import PROFILE_OPTIONAL_HINTS, PROFILE_SCHEMA
from outline_control import fixture


@pytest.mark.parametrize("kind", ["rgb", "mixed", "single"])
def test_local_profile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    pdf, view, _ = fixture(100, kind, 200)
    source = tmp_path / "input.pdf"
    source.write_bytes(pdf)
    masks = tmp_path / "masks.json"
    axes = tmp_path / "axes.json"
    profile = tmp_path / "profile.json"
    excluded = tmp_path / "exclude.json"
    out = tmp_path / "out.json"
    palette = "slab_gray_min" in PROFILE_OPTIONAL_HINTS
    hints = {"slab_gray_min": 217, "slab_gray_max": 225} if palette else {}
    draft = {"schema": PROFILE_SCHEMA, "name": "local", "hints": hints}
    profile.write_text(json.dumps(draft))
    excluded.write_text('{"1":[]}')
    args = ["--pdf", str(source), "--profile", str(profile)]
    assert cli.main([*args, "--pages", "1", "--out", str(masks)]) == 0
    result = json.loads(masks.read_bytes())
    with pymupdf.open(source) as doc:
        size = list(doc[0].rect)[2:]
    result["pages"] = [
        {
            "page": 1,
            "sheet": {"kind": "horizontal"},
            "diagnostics": {
                "rotation": 0,
                "page_size_pt": size,
                "region_candidates": [view],
            },
        }
    ]
    axes.write_text(json.dumps(result))
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "monolith_view_masks.py",
            *args,
            "--params",
            str(DEFAULT_PARAMS_PATH),
            "--generators",
            str(DEFAULT_PARAMS_PATH.parents[2]),
            "--masks",
            str(masks),
            "--axes",
            str(axes),
            "--exclusions",
            str(excluded),
            "--out",
            str(out),
        ],
    )
    monkeypatch.setattr(sys, "path", sys.path.copy())
    monolith_view_masks.main()
    page = json.loads(out.read_bytes())["pages"][0]
    if palette or kind == "rgb":
        assert page["status"] == "ok"
        assert page["totals"]["slab_hole"]["n"] == 1
        applied = page["diagnostics"]["view_profiles"]["1"]["profile"]
        assert applied["gray_min"] == (217 if palette else 205)
        if palette:
            assert page["diagnostics"]["cache_reads"]["drawings"] == 1
    else:
        assert page["diagnostics"]["view_fallback"].startswith("incomplete_layers")
    if kind == "rgb":
        # Отказ локального прохода сохраняет исходный результат и адрес вида.
        original = json.loads(masks.read_bytes())["pages"][0]
        view["roi"] = 2
        axes.write_text(json.dumps(result))
        with monkeypatch.context() as limits:
            limits.setattr(raster_tiles, "_MAX_RECTS", 0)
            monolith_view_masks.main()
        held = json.loads(out.read_bytes())["pages"][0]
        assert held["diagnostics"]["view_fallback"] == "raster_rect_budget"
        assert held["diagnostics"]["raster_limit_roi"] == 2
        assert held["elements"] == original["elements"]
        assert held["totals"] == original["totals"]
    profile.write_text(json.dumps({**draft, "name": "other"}))
    with pytest.raises(ValueError, match="different_volume_profile"):
        monolith_view_masks.main()
