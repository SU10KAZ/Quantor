import math

import pytest
from kr_section_proof import arrows, compare, projected
from kr_section_trace import intersect, split_sheet, traces, view_axes, view_trace
from kr_section_vectors import rims


def test_leader_needs_both_legs_and_shelf():
    lines = [[0, 10, 26, 10], [26, 10, 26, 25], [20, 19, 26, 25], [26, 25, 32, 19]]
    labels = {-1000: [[2, 1, 24, 9]]}
    assert arrows(labels, lines) == [(-1000, 26, 25)]
    for k in range(4):
        assert not arrows(labels, lines[:k] + lines[k + 1 :])


def test_disjoint_rim():
    pts = [
        (11 * math.cos(t * math.pi / 6), 11 * math.sin(t * math.pi / 6))
        for t in range(12)
    ]
    assert list(rims([(0, 0, 11)], pts)) == [(0, 0, 11)]
    assert not list(rims([(0, 0, 11)], pts[:-1]))


def test_split_sheet():
    lines = (
        [("Разрез А-А", 10, 1, 30, 7)]
        + [(s, x - 2, 100, x + 2, 105) for s, x in [("1", 10), ("2", 20), ("3", 30)]]
        + [
            (f"+{z}.000", x, 50 - z * 9, x + 5, 54 - z * 9)
            for x in (20, 40, 60)
            for z in range(4)
        ]
    )
    sheet = split_sheet(lines, [(x, 102, 6) for x in (10, 20, 30)])
    assert len(sheet["labels"][0]) == 3 and len(sheet["rows"]) == 1
    assert split_sheet(lines[1:], []) is None


def test_confirmed_scale_only():
    page = {
        "page": 1,
        "axes": {"x_pt": {}, "y_pt": {}},
        "scale": {"status": "estimated", "mm_per_pt": 10},
    }
    assert view_axes(page, "1") is None
    with pytest.raises(ValueError):
        view_axes(page, "2")


def test_cut_rotation_hole_and_tangent():
    plan = {
        "rot": [0, 1, -1, 0, 150, 0],
        "pts": [["А", 3, 61, 7, 67], ["А(20)", 141, 61, 149, 67]],
        "bars": [[0, 49, 18, 51], [132, 49, 150, 51]],
    }
    hit = {
        "grid": "x",
        "unique": True,
        "row": 0,
        "offset": 0,
        "scale": 10,
        "span": [20, 130],
    }
    axes = (10, {"x": {"1": 200, "2": 600, "3": 1300}, "y": {"А": 200, "Б": 1000}})
    sheet = {
        "rows": [{"y": 100, "marks": {"1": 20, "2": 60, "3": 130}}],
        "titles": [("А", 50, 3)],
    }
    name, line = view_trace(sheet, hit, plan, axes)
    assert name == "А" and len(traces(plan, "А", True)) == 1
    poly = [[(40, 50), (60, 50), (60, 70), (40, 70)]]
    assert intersect(plan, [poly], line) == 20
    assert projected(plan, [poly], line, hit, 10) == (50, 70)
    assert intersect(plan, [poly], [(10, 40), (145, 40)]) == 0
    assert (
        projected(
            plan, [poly + [[(45, 55), (55, 55), (55, 60), (45, 60)]]], line, hit, 10
        )
        is None
    )
    sheet["titles"].append(("Б", 70, 2))
    assert view_trace(sheet, hit, plan, axes) is None


def test_proof_needs_unique_pair_and_absolute_datum():
    hit = {"unique": True, "scale": -50, "residual_pt": 0.1}
    edges = [[10, 20, 10, 100], [16, 100, 16, 20]]
    tips = [(-2000, 5, 100)]

    def test_pair(lines=edges, marks=tips, z=2000):
        return compare((10, 16), hit, -2000, z, marks, lines)

    assert test_pair()["measured_mm"] == 4000 and test_pair()["accepted"] is False
    assert test_pair(z=2050) is None
    assert test_pair(marks=[]) is None
    assert test_pair(marks=tips + [(3000, 6, 20)]) is None
    assert test_pair(lines=edges[:1]) is None
    assert test_pair(lines=edges + [[10, 20.1, 10, 100]]) is None
    hit["unique"] = False
    assert test_pair() is None
