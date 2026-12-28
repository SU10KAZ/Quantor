"""Одна взаимная пара ещё не доказывает общую систему координат тома."""

import pytest
from kr_archive_audit import audit, compare_frames, paper


def v(dx=0, anchor="1.1", width=1.0, proof=None):
    return {
        "grid": {
            "A": [1, 0, dx],
            "B": [1, 0, 1000 + dx],
            "1": [0, 1, 100],
            "2": [0, 1, 5000],
        },
        "anchor": anchor,
        "bounds": [0, 0, width, 1],
        "title": "План",
        "paper": proof,
    }


def test_repeated_axes_across_views_are_expected():
    left = {"1.1": v(), "2.1": v()}
    right = {"1.1": v(7), "2.1": v(7)}
    result = compare_frames(left, right)
    assert result["groups"]["1.1"]["fit"]["shift_mm"] == [-7.0, 0.0]
    assert result["accepted"] is False
    right["2.1"] = v(9)
    assert (
        compare_frames(left, right)["groups"]["1.1"]["reason"] == "inconsistent_shift"
    )


def test_no_partial_grid_transfer():
    left = {"1.1": v(), "2.1": v()}
    assert (
        compare_frames(left, {"1.1": v()})["groups"]["1.1"]["reason"]
        == "uncovered_archive_views"
    )
    right = {"1.1": v(), "2.1": v(anchor="2.1")}
    assert compare_frames(right, left)["groups"]["1.1"]["reason"] == "multiple_origins"


def test_paper_positions_dont_excuse_conflicting_axes():
    axes = {"x_pt": {"A": 12, "B": 49}, "y_pt": {"1": 23, "2": 38}}
    source = {
        "pages": [
            {
                "page": 1,
                "diagnostics": {"region_candidates": [{"roi": 1, "axes": axes}]},
            }
        ]
    }
    evidence = paper(source)["1.1"]
    left = {"1.1": v(width=0.52, proof=evidence)}
    right = {"1.3": v(anchor="1.3", proof=evidence)}
    assert compare_frames(left, right)["paper_matches"] == ["1.3"]
    right["1.3"]["grid"]["A"][2] = 6
    assert not compare_frames(left, right)["frames"]["mapping"]
    with pytest.raises(ValueError, match="different_pdf"):
        audit(b'{"source":{"pdf_sha256":"a"}}', b'{"source":{"pdf_sha256":"b"}}')
