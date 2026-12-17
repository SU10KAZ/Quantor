"""Принадлежность центров двух марок на линейном плане."""

import pymupdf
import pytest
from cad_monolith.plan_evidence import Line
from monolith_line_views import _depth_groups
from shapely import Polygon, box


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("middle", ["independent", "shared", "missing"])
def test_floor_caption_cannot_support_two_columns(middle: str, reverse: bool) -> None:
    title = "План несущих конструкций 3–5 этажей на отм. +9,000 … +15,000"
    tags = {
        Line("t=200", (x, 80, x + 14, 90)): 200
        for x in ((80, 60) if reverse else (60, 80))
    }
    lines = []
    for floor, y in enumerate((68, 56, 44), 3):
        for x in (60, 80):
            lines.append(Line(f"+{floor * 3},000", (x, y, x + 14, y + 10)))
            if floor == 4 and middle != "independent" and x == 80:
                continue
            end = x if floor == 4 and middle == "shared" else x - 1
            lines.append(Line(f"{floor} эт.", (end - 5, y, end, y + 10)))
    groups, tops = _depth_groups(
        title, lines, tags, {"s": [box(0, 0, 120, 120)]}, "s", pymupdf.Matrix(1, 1)
    )
    assert tops == (
        {"3": 9000, "4": 12000, "5": 15000} if middle == "independent" else {}
    )
    if middle == "shared":
        for group in groups:
            rows = group["rows"]
            assert isinstance(rows, list) and len(rows) == 3
            assert rows[1]["labels"] == [(4, (55, 56, 60, 66))]


@pytest.mark.parametrize("rotation", [0, 90])
@pytest.mark.parametrize(
    ("position", "owners"),
    [
        ("outside", ["slab"]),
        ("edge", ["slab", "stairs"]),
        ("inside", ["slab", "stairs"]),
        ("hole", ["slab"]),
        ("hole_edge", ["slab", "stairs"]),
        ("slab_edge", []),
    ],
)
def test_second_depth_owner(rotation: int, position: str, owners: list[str]) -> None:
    title = "План несущих конструкций 3 этажа на отм. +9,000"
    tags = {Line("t=200", (x, 80, x + 20, 90)): 200 for x in (60, 80)}
    lines = [Line("+9,000", (x - 2, 68, x + 22, 78)) for x in (60, 80)]
    if rotation == 90:
        inverse = pymupdf.Matrix(0, -1, 1, 0, 0, 120)
        x, y = 85, 30
    else:
        inverse = pymupdf.Matrix(1, 1)
        x, y = 90, 85
    slab = box(10, 10, 110, 100)
    if position == "slab_edge":
        slab = box(10, y, 110, 100) if rotation else box(10, 10, x, 100)
    left = {"outside": 1, "slab_edge": 1, "edge": 0}.get(position, -6)
    stairs = box(x + left, y - 6, x + 6, y + 6)
    if position in ("hole", "hole_edge"):
        hole = box(x if position == "hole_edge" else x - 2, y - 2, x + 2, y + 2)
        stairs = Polygon(stairs.exterior, [hole.exterior])
    shapes = {"slab": [slab], "stairs": [box(12, 12, 15, 15), stairs]}
    groups, tops = _depth_groups(title, lines, tags, shapes, "slab", inverse)
    assert [g["owners"] for g in groups] == [["slab"], owners]
    assert tops == ({"3": 9000} if owners == ["slab"] else {})
