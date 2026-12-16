import json

import pytest
from monolith_site import parts
from shapely.geometry import box
from site_boundary import Document, evaluate


def _doc(offset: float) -> Document:
    hole = box(1 + offset, 1, 1.2 + offset, 3)
    return {
        "pdf": "a" * 64,
        "levels": [
            {
                "grid": "A",
                "floor": 1,
                "slabs_m": parts(box(0, 0, 12, 12) - hole),
                "verticals_m": parts(box(4, 4, 5, 5)),
            }
        ],
    }


def test_same_net_area_does_not_hide_moved_opening() -> None:
    run = _doc(0.04)
    run["levels"][0]["verticals_m"] = []
    row = json.loads(json.dumps(evaluate(_doc(0), run)))["levels"][0]
    assert row["missing_m2"] == pytest.approx(0.08)
    assert row["extra_m2"] == pytest.approx(0.08)
    for key in ("truth_to_result_mm", "result_to_truth_mm"):
        assert row["contours"][key]["p95"] == pytest.approx(0)
        assert row["holes"][key]["p95"] == pytest.approx(40)
        assert row["verticals"][key] is None
    assert row["holes_by_width_mm"]["<250"]["recall"] == 1
    assert row["verticals"]["expected"] == 1 and not row["verticals"]["observed"]


def test_duplicates_are_not_extra_successes_or_unmarked_levels() -> None:
    run = _doc(0)
    level = run["levels"][0]
    assert level["slabs_m"]
    level["slabs_m"] *= 2
    level["verticals_m"] = None
    row = json.loads(json.dumps(evaluate(_doc(0), run)))["levels"][0]
    assert row["holes_by_width_mm"]["<250"]["precision"] == 0
    assert row["overlap_m2"] == pytest.approx(143.6)
    assert row["unknown"] == ["verticals_m"]
    run["levels"].append(level)
    with pytest.raises(ValueError, match="duplicate_level"):
        evaluate(_doc(0), run)
    run["levels"].clear()
    missing = json.loads(json.dumps(evaluate(_doc(0), run)))["levels"][0]
    assert missing["status"] == "missing" and missing["missing_m2"] == pytest.approx(
        143.6
    )
    assert missing["holes_by_width_mm"]["<250"]["recall"] == 0
    run["pdf"] = "b" * 64
    with pytest.raises(ValueError, match="different_pdf"):
        evaluate(_doc(0), run)
