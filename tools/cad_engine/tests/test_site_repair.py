"""Отрицательные проверки локальной пересборки в CAD-worker."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

import pymupdf
from shapely.geometry import Polygon, box
from site_layers import _roundoff
from site_repair import _load, _merge, _untouched
from site_witness import backdrops, verify_floor


def test_white_paint_requires_underlay_then_label_not_a_hole() -> None:
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=250, height=200)
        page.draw_rect((15, 15, 170, 170), color=None, fill=(0.9, 0.9, 0.9))

        def find() -> dict:
            return backdrops(
                page,
                [
                    {
                        "id": "a",
                        "bounds_pt": [60, 53, 70, 60],
                        "measurement": {"tone": 230},
                    }
                ],
            )

        page.draw_rect((52, 50, 87, 64), color=None, fill=(1, 1, 1))
        assert not find()
        page.insert_text((55, 61), "t=200", fontsize=10)
        assert find()["a"]["labels"] == ["t=200"]
        page.draw_rect((180, 50, 215, 64), color=None, fill=(1, 1, 1))
        page.insert_text((183, 61), "t=200", fontsize=10)
        assert not backdrops(
            page,
            [
                {
                    "id": "b",
                    "bounds_pt": [190, 53, 200, 60],
                    "measurement": {"tone": 230},
                }
            ],
        )
        assert not backdrops(
            page,
            [{"id": "c", "bounds_pt": [50, 53, 70, 60], "measurement": {"tone": 230}}],
        )


def test_no_polygon_healing_for_real_crossing() -> None:
    crossing = Polygon([(0, 0), (2, 2), (2, 0), (0, 2)])
    for source in (box(0, 0, 2, 2), crossing):
        try:
            _roundoff(source, crossing)
        except ValueError:
            continue
        raise AssertionError("real_self_intersection")


def test_roundoff_preserves_all_inner_coordinates() -> None:
    shell = box(0, 0, 3, 4)
    holes = [box(1, 1, 2, 2).exterior, box(0.5, 2.4, 0.7, 2.5).exterior]
    original = Polygon(shell.exterior, holes)
    projected = Polygon(
        [(0, 0), (3, 0), (3, 4), (1, 4), (1, 4 + 1e-14), (1, 4), (0, 4)], holes
    )
    assert not projected.is_valid
    result = _roundoff(original, projected)
    assert result.is_valid and len(result.interiors) == 2
    assert all(
        a.equals_exact(b, 0) for a, b in zip(result.interiors, holes, strict=True)
    )


def test_neighbor_proof_includes_repeated_views_and_independent_grids() -> None:
    row = {"top_mm": 3000, "vertical_top_mm": None, "slab_view": "1.1"}
    scene: dict = {
        "levels": [row, {**row, "top_mm": 6000}],
        "views": {"1.1": {"slabs_m": [1]}},
    }
    data = {"scenes": {"1": scene, "2": deepcopy(scene)}}
    change = {
        "rule": "floor",
        "grid": "1",
        "starts": [3000, 4500],
        "top_mm": 4500,
        "view": "1:2.1",
    }
    digest = _untouched(data, change)
    row["vertical_top_mm"] = 4300
    assert _untouched(data, change) == digest
    for grid in ("1", "2"):
        trial = deepcopy(data)
        trial["scenes"][grid]["views"]["1.1"]["slabs_m"] = [2]
        assert _untouched(trial, change) != digest
    scene["levels"][1]["vertical_top_mm"] = 7300
    assert _untouched(data, change) != digest


def test_recheck_refuses_new_conflicts_and_unrelated_removal() -> None:
    issue = {"id": "a", "code": "unassigned"}
    neighbor = {"id": "b", "code": "no_height"}
    book = {"issues": [issue, neighbor], "layers": {}}
    before = {"layers": {}, "issues": book["issues"]}
    original = deepcopy(book)
    for new in (
        [],
        [neighbor, {"id": "c", "priority": "conflict", "code": "model_only"}],
    ):
        try:
            _merge(book, before, {"issues": new}, {"rule": "roundoff"}, issue)
        except ValueError as exc:
            assert str(exc) in {"failed_recheck", "unrelated_removal"}
        else:
            raise AssertionError("bad_repair")
        assert book == original


def test_conflicting_note_blocks_even_with_matching_title() -> None:
    item = {
        "floor": 7,
        "top_mm": 9000,
        "thickness_mm": 220,
        "facts": [
            {"kind": "title", "floor": 7, "status": "match"},
            {
                "kind": "slab_note",
                "floor": 7,
                "status": "conflict",
                "thickness_mm": 250,
            },
        ],
    }
    with pymupdf.open() as pdf:
        try:
            verify_floor(pdf.new_page(), {"stamps": [{}], "issues": []}, item)
        except ValueError as exc:
            assert str(exc) == "ocr_scope"
        else:
            raise AssertionError("ignored_document")


def test_stale_scene_stops_before_rebuild() -> None:
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "scenes.json").write_text("{}")
        book = {
            "accepted": False,
            "masks": "a",
            "inputs": {"scenes": "b", "masks": "a"},
        }
        try:
            _load(book, root, root, root / "masks.json")
        except ValueError as exc:
            assert str(exc) == "stale_input:scenes"
        else:
            raise AssertionError("stale_scene")
