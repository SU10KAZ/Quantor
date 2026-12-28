import pytest
from kr_axis_screen import screen

GRID = {"x": {"1": 10, "2": 60, "3": 110}, "y": {"A": 10, "B": 30, "C": 90}}


def target(name):
    return {
        "group": name,
        "project": "test",
        "grid": {
            a: {m: v * 40 + 1000 for m, v in row.items()} for a, row in GRID.items()
        },
    }


def test_never_uses_fitted_scale_as_proof():
    r = screen(GRID, [target("b"), target("a")])
    assert [m["group"] for m in r["matches"]] == ["a", "b"]
    assert r["matches"][0]["hypothesis_mm_per_pt"] == 40
    assert not r["linked"] and not r["accepted"] and not r["confirmed_scale"]


def test_scale_must_fit_both_axes_and_all_marks():
    t = target("a")
    t["grid"]["x"]["2"] += 75
    assert not screen(GRID, [t])["matches"]
    t = target("a")
    t["grid"]["x"]["3"] += 115
    assert not screen(GRID, [t])["matches"]


def test_rotation_and_degenerate_grid():
    r = screen(
        {"x": GRID["y"], "y": {k: -v for k, v in GRID["x"].items()}}, [target("b")]
    )
    assert len(r["matches"]) == 1 and r["matches"][0]["angle"] == 90
    with pytest.raises(ValueError):
        screen({"x": GRID["y"], "y": GRID["y"]}, [target("a")])
