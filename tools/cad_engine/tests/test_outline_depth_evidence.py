"""Офлайн-проверка выноски из двух ячеек; никакой правки принятия."""

from dataclasses import replace

import pymupdf
import pytest
from monolith_line_views import _depth_groups
from monolith_view_masks import _lines_of
from outline_depth_evidence import Mark, inspect_marks
from shapely import Polygon, box


def _draw(page: pymupdf.Page, case: str) -> Mark:
    m = page.derotation_matrix
    for x, y, text in [(116, 58, "+9,000"), (118, 70, "t=200")]:
        page.insert_text(
            pymupdf.Point(x, y) * m, text, fontsize=8, rotate=page.rotation
        )
    for y in (48, 60):
        if case != "open" or y == 60:
            page.draw_rect(pymupdf.Rect(110, y, 144, y + 12) * m, width=0.25)

    def line(x: float, y: float, u: float, v: float) -> None:
        page.draw_line(pymupdf.Point(x, y) * m, pymupdf.Point(u, v) * m, width=0.25)

    if case == "elbow":
        line(110, 60.2, 98, 60.2)
        line(98, 60.2, 60, 30)
    elif case not in ("absent", "local"):
        line(110, 60, 60, 30)
    if case == "fork":
        line(110, 60, 60, 90)
    if case == "branch":
        line(85, 45, 70, 65)
    if case == "continuation":
        line(60, 30, 55, 20)
    if case == "second_frame":
        for y in (48, 60):
            page.draw_rect(pymupdf.Rect(109, y, 145, y + 12) * m, width=0.25)
    lines = _lines_of(page)
    tag = next(s for s in lines if s.text == "t=200")
    top = next(s for s in lines if s.z_mm == 9000)
    return Mark(tag.bounds, 200, ((top.bounds, 9000),), ())


@pytest.mark.parametrize("rotation", [0, 90])
@pytest.mark.parametrize(
    ("case", "reason"),
    [
        ("direct", "leader"),
        ("elbow", "leader"),
        ("local", "local_cells"),
        ("absent", "outside"),
        ("open", "missing_frame"),
        ("fork", "ambiguous_leader"),
        ("branch", "ambiguous_leader"),
        ("continuation", "ambiguous_leader"),
        ("second_frame", "ambiguous_frame"),
        ("edge", "outside"),
        ("hole", "outside"),
        ("competing", "competing_mask"),
        ("double", "ambiguous_slab"),
        ("other_slab", "different_slab"),
        ("changed_t", "source_mismatch"),
        ("changed_z", "source_mismatch"),
        ("shared", "shared_text"),
        ("two_z", "ambiguous_nearby"),
        ("table", "multiple_rows"),
        ("different", "different_row"),
    ],
)
def test_depth_evidence(rotation: int, case: str, reason: str) -> None:
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=200, height=200)
        page.set_rotation(rotation)
        mark = _draw(page, case)
        m = page.derotation_matrix

        def part(x: int, y: int, u: int, v: int) -> Polygon:
            return box(*(pymupdf.Rect(x, y, u, v) * m))

        right = {"edge": 60, "local": 180}.get(case, 100)
        shape = part(0, 0, right, 100)
        if case == "hole":
            shape = Polygon(shape.exterior, [part(55, 25, 65, 35).exterior])
        slabs = {"s": shape}
        if case == "double":
            slabs["second"] = part(50, 20, 70, 40)
        if case == "other_slab":
            slabs["second"] = part(105, 35, 155, 80)
        others = [part(60, 25, 70, 40)] if case == "competing" else []
        if case == "changed_t":
            mark = replace(mark, thickness_mm=250)
        if case == "changed_z":
            mark = replace(mark, nearby=((mark.nearby[0][0], 9100),))
        if case == "two_z":
            mark = replace(mark, nearby=mark.nearby * 2)
        if case == "table":
            mark = replace(mark, rows=mark.nearby * 2)
        if case == "different":
            mark = replace(mark, rows=((mark.nearby[0][0], 9100),))
        marks = [mark] * (2 if case == "shared" else 1)
        result = inspect_marks(page, marks, slabs, others)
        assert [e.reason for e in result] == [reason] * len(marks)
        assert result[0].slab_id == (
            "s" if reason in ("leader", "local_cells") else None
        )
        if reason == "leader":
            assert result[0].leader_pt[-1] == (60, 30)
            assert len(result[0].leader_pt) == (3 if case == "elbow" else 2)
        if case in ("direct", "fork", "absent", "open"):
            lines = _lines_of(page)
            tag = next(s for s in lines if s.text == "t=200")
            groups, tops = _depth_groups(
                "План несущих конструкций 3 этажа на отм. +9,000",
                lines,
                {tag: 200},
                {"s": [shape]},
                "s",
                m,
            )
            assert not tops and groups[0]["owners"] == []


@pytest.mark.parametrize("rotation", [0, 90])
@pytest.mark.parametrize("case", ["direct", "elbow"])
@pytest.mark.parametrize(
    ("edges", "width", "free"),
    [
        ([(35, 30, 74, 30)], 0.25, False),
        ([(35, 30, 74, 30), (60, 15, 60, 66)], 0.25, False),
        ([(60, 66, 60, 15)], 1.0, False),
        ([(45, 45, 75, 15)], 0.25, False),
        ([(35, 30.3, 74, 30.3)], 0.25, False),
        ([(35, 30.5, 74, 30.5)], 0.25, True),
        ([(35, 30, 58, 30)], 0.25, True),
    ],
)
def test_tip_contact(
    rotation: int,
    case: str,
    edges: list[tuple[float, float, float, float]],
    width: float,
    free: bool,
) -> None:
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=200, height=200)
        page.set_rotation(rotation)
        mark = _draw(page, case)
        m = page.derotation_matrix
        for x, y, u, v in edges:
            page.draw_line(
                pymupdf.Point(x, y) * m, pymupdf.Point(u, v) * m, width=width
            )
        slab = box(*(pymupdf.Rect(0, 0, 100, 100) * m))
        (proof,) = inspect_marks(page, [mark], {"s": slab}, [])
        assert proof.reason == ("leader" if free else "ambiguous_leader")
        assert proof.slab_id == ("s" if free else None)
