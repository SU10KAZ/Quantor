import json
from copy import deepcopy

import pytest
from kr_void_audit import audit
from shapely import MultiPolygon, Polygon, box, set_precision

SHELL = box(0, 0, 50, 40)
A = box(5, 5, 15, 15)
B = box(20, 5, 30, 15)


def _raw(*holes: Polygon) -> list[list[tuple[float, float]]]:
    return [list(p.exterior.coords)[:-1] for p in (SHELL, *holes)]


def test_exact_unordered_and_immutable() -> None:
    raw = _raw(B, A)
    before = deepcopy(raw)
    exported = SHELL - A - B
    saved = exported.wkb
    report = audit(raw, exported)
    assert report["accepted"] is False and report["code"] == "ok"
    assert report["lost_mm2"] == report["added_mm2"] == 0
    assert [h["index"] for h in report["holes"]] == [1, 2]
    assert [h["clearance_mm"] for h in report["holes"]] == [5, 5]
    assert raw == before and exported.wkb == saved
    json.dumps(report, allow_nan=False)


def test_equal_areas_do_not_cancel() -> None:
    report = audit(_raw(A), SHELL - B)
    assert report["lost_mm2"] == report["added_mm2"] == 100
    assert report["false_voids_mm2"] == [100]
    assert report["holes"][0]["code"] == "filled"
    assert report["holes"][0]["cover_mm2"] == 100
    assert "false_void" in report["code"]


def test_every_island_and_boundary_strip_is_counted() -> None:
    result = MultiPolygon(
        [SHELL - box(6, 5, 15, 15), box(7, 6, 8, 7), box(9, 9, 11, 11)]
    )
    report = audit(_raw(A), result)
    hole = report["holes"][0]
    assert "material_split" in report["code"]
    assert hole["code"] == "partial_cover"
    assert hole["cover_parts_mm2"] == [1, 4, 10]
    assert hole["cover_mm2"] == report["added_mm2"] == 15


def test_split_and_thin_bridges() -> None:
    report = audit(_raw(A), (SHELL - A) | box(8, 4, 8.125, 16) | box(11, 4, 11.25, 16))
    hole = report["holes"][0]
    assert "split" in hole["code"] and "thin_bridge" in hole["code"]
    assert hole["clearance_mm"] == 0.125
    assert hole["cover_parts_mm2"] == [1.25, 2.5]
    assert report["false_voids_mm2"] == []


def test_merge_and_false_void_despite_unchanged_count() -> None:
    report = audit(_raw(A, B), SHELL - box(5, 5, 30, 15) - box(40, 20, 42, 22))
    assert all("merge" in h["code"] for h in report["holes"])
    assert report["lost_mm2"] == 54
    assert report["false_voids_mm2"] == [4]


def test_point_contact_open_notch_and_narrow_gap() -> None:
    touch = Polygon([(0, 10), (10, 5), (15, 10), (10, 15)])
    for cut, code, gap in [
        (touch, "shell_touch", 0.0),
        (box(0, 5, 15, 15), "shell_open", 0.0),
        (box(0.25, 5, 15, 15), "thin_bridge", 0.25),
    ]:
        hole = audit(_raw(A), SHELL - cut)["holes"][0]
        assert code in hole["code"]
        assert hole["clearance_mm"] == gap


def test_thin_material_within_one_ring_but_not_a_small_void() -> None:
    slot = A - box(8, 4, 8.125, 12)
    assert "thin_bridge" in audit(_raw(A), SHELL - slot)["holes"][0]["code"]
    tiny = box(5, 5, 5.125, 5.125)
    assert audit(_raw(tiny), SHELL - tiny)["code"] == "ok"


def test_export_grid_does_not_round_source() -> None:
    hole = box(5.0002, 5, 15.0002, 15)
    report = audit(_raw(hole), set_precision(SHELL - A, 0.001))
    assert report["added_mm2"] == pytest.approx(0.002)
    assert report["lost_mm2"] == pytest.approx(0.002)
    assert report["holes"][0]["cover_mm2"] == pytest.approx(0.002)


def test_invalid_input_has_no_area_estimates() -> None:
    for raw in [
        [],
        _raw(A, A),
        _raw(box(49, 5, 51, 8)),
        _raw() + [[]],
        _raw() + [[(2, 2), (5, 5), (2, 5), (5, 2)]],
        _raw() + [[(2, 2), (5, 5), (2, float("nan"))]],
    ]:
        report = audit(raw, SHELL)
        assert report["code"] == "invalid_raw"
        assert report["lost_mm2"] is report["added_mm2"] is None
        assert len(report["holes"]) == max(len(raw) - 1, 0)
        assert all(h["cover_mm2"] is h["clearance_mm"] is None for h in report["holes"])
        json.dumps(report, allow_nan=False)
    bad = MultiPolygon([SHELL, A])
    assert audit(_raw(A), bad)["code"] == "invalid_export"


def test_original_point_contact_removed() -> None:
    raw = _raw(A, box(15, 15, 20, 20))
    kept = audit(raw, SHELL - A - box(15, 15, 20, 20))
    assert all(h["clearance_mm"] == 0 for h in kept["holes"])
    separated = audit(raw, SHELL - A - box(16, 16, 20, 20))
    assert all("source_hole_touch" in h["code"] for h in separated["holes"])


def test_no_holes_and_empty_export() -> None:
    assert audit(_raw(), SHELL)["code"] == "ok"
    assert audit(_raw(), SHELL - B)["false_voids_mm2"] == [100]
    missing = audit(_raw(A), Polygon())
    assert "empty_export" in missing["code"]
    assert missing["lost_mm2"] == SHELL.area - A.area
    assert missing["added_mm2"] == 0


def test_concave_void_and_detached_material() -> None:
    bend = A - box(8, 4, 16, 12)
    report = audit(_raw(bend), MultiPolygon([SHELL - bend, box(6, 6, 7, 7)]))
    assert report["holes"][0]["cover_mm2"] == 1
    assert report["lost_mm2"] == 0


def test_two_open_fragments_are_split_even_if_connected_outside() -> None:
    cut = box(0, 5, 15, 15) - box(0, 9, 16, 10)
    hole = audit(_raw(A), SHELL - cut)["holes"][0]
    assert "shell_open" in hole["code"] and "split" in hole["code"]
    assert hole["cover_mm2"] == 10
