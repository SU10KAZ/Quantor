"""Ложная рамка не должна становиться источником опоры."""

import numpy as np
import outline_boundary_visibility as visibility
import outline_fill_boundary as base
import pymupdf as pdf
import pytest
import shapely as sh
from outline_fill_review import Report
from shapely import Polygon

OUTER = [(20, 20), (140, 20), (140, 110), (20, 110)]
CLIP = (0.0, 0.0, 160.0, 130.0)


def _case(mode: str, rotation: int = 0) -> tuple[Report, Report, Report]:
    with pdf.open() as doc:
        page = doc.new_page(width=200, height=150)
        page.draw_polyline(OUTER, fill=(0.879,) * 3, color=None)
        if mode == "neighbor":
            page.draw_rect((20, 20, 161, 110), width=0.6)
        elif mode == "overrun":
            page.draw_line((1, 20), (159, 20), width=0.6)
        elif mode == "seam":
            page.draw_line((22, 20), OUTER[1], width=0.6)
            page.draw_polyline([*OUTER[1:], (20, 22)], closePath=False, width=0.6)
        elif mode == "transparent":
            page.draw_line((20, 20), (140, 20), width=0.6, stroke_opacity=0.95)
        elif mode == "clip":
            page.draw_line((20, 20), (140, 20), width=0.6)
            xref = page.get_contents()[-1]
            doc.update_stream(
                xref, b"q 30 120 90 20 re W n\n" + doc.xref_stream(xref) + b"\nQ"
            )
        elif mode != "absent":
            page.draw_line((20, 20), (140, 20), width=0.6)
        if mode == "duplicate":
            page.draw_line((20, 20), (140, 20), width=0.6)
        if mode in {"black", "white", "absent"}:
            color = (1,) * 3 if mode == "white" else (0,) * 3
            page.draw_rect((20, 19, 140, 21), color=None, fill=color)
        if mode != "seam":
            page.insert_text((32, 24), "A                     A")
        if mode == "stroke":
            page.draw_line((28, 20), (117, 20), width=0.2)
        if mode == "glyph":
            page.insert_text((32, 24), "MMMMMMMMM")
        page.set_rotation(rotation)
        record = visibility.inspect(page, CLIP, Polygon(OUTER), True)[0]
        assert page.rotation == rotation
        before, after = record["before"], record["after"]
        assert isinstance(before, dict) and isinstance(after, dict)
        assert before["witnesses"] == after["witnesses"]
        assert before["vector"] == after["vector"]
        return before, after, record


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_empty_between_glyphs(rotation: int) -> None:
    before, after, record = _case("clear", rotation)
    for metric in ("stable", "transition"):
        old, new = before[metric], after[metric]
        assert isinstance(old, float) and isinstance(new, float)
        assert old < new
    runs = record["runs_pt"]
    assert isinstance(runs, list) and runs
    assert all(40 < 20 + a < 20 + z < 104 for a, z in runs)
    stable = after["stable"]
    assert isinstance(stable, float) and stable < 120 / 420
    assert not after["supported"]


@pytest.mark.parametrize(
    "mode",
    [
        "black",
        "white",
        "glyph",
        "stroke",
        "absent",
        "duplicate",
        "neighbor",
        "overrun",
        "transparent",
        "clip",
    ],
)
def test_no_false_positive(mode: str) -> None:
    before, after, record = _case(mode)
    assert before == after
    assert not record["gains"]
    if mode in {"absent", "neighbor", "overrun", "transparent", "clip"}:
        assert after["stable"] == 0


def test_wrap() -> None:
    before, after, _ = _case("seam")
    assert before == after
    assert after["gaps_pt"] == [(418, 422)]
    assert after["holds"] == ["continuous_gap"]


def test_binding() -> None:
    with pdf.open() as doc:
        page = doc.new_page()
        page.insert_text((32, 24), "A    A")
        with pytest.raises(ValueError, match="binding"):
            visibility._glyphs(page, [])


@pytest.mark.parametrize("gid", [-1, 0, 654, 700])
def test_unknown_glyph(gid: int) -> None:
    assert not visibility._known(gid, 654)


def test_notdef_blocks_whole_operation() -> None:
    with pdf.open() as doc:
        page = doc.new_page(width=200, height=150)
        page.draw_polyline(OUTER, fill=(0.879,) * 3, color=None)
        page.draw_line((20, 20), (140, 20), width=0.6)
        page.insert_font(fontname="F1", fontbuffer=pdf.Font("helv").buffer)
        page.insert_text((32, 24), "A                     A", fontname="F1")
        xref = page.get_contents()[-1]
        stream = doc.xref_stream(xref)
        assert visibility._glyphs(page, page.get_bboxlog())
        doc.update_stream(xref, stream.replace(b"0001", b"0000", 1))
        assert any(c[1] == 0 for c in page.get_texttrace()[0]["chars"])
        assert not visibility._glyphs(page, page.get_bboxlog())
        record = visibility.inspect(page, CLIP, Polygon(OUTER), True)[0]
        assert record["before"] == record["after"]
        assert not record["gains"]


@pytest.mark.parametrize("length", [20, 116])
def test_shared_even_when_second_projection_weak(length: int) -> None:
    hole = [(22, 20.1), (22 + length, 20.1), (22 + length, 50), (22, 50)]
    with pdf.open() as doc:
        page = doc.new_page(width=200, height=150)
        path = page.new_shape()
        path.draw_polyline(OUTER)
        path.draw_polyline(hole)
        path.finish(color=None, fill=(0.879,) * 3, even_odd=True)
        path.commit()
        page.draw_line((20, 20), (140, 20), width=0.6)
        page.insert_text((32, 24), "A                     A")
        assert visibility.inspect(page, CLIP, Polygon(OUTER), True)[0]["gains"]
        fill = Polygon(OUTER, [hole])
        outer, inner = visibility.inspect(page, CLIP, fill, True)
        before = inner["before"]
        assert isinstance(before, dict)
        assert before["raw"] and bool(before["vector"]) == (length == 116)
        assert not outer["gains"] and not inner["gains"]
        assert [outer["before"], inner["before"]] == base._inspect(page, CLIP, fill)


def test_dense_preflight_and_shared_budget() -> None:
    tree = sh.STRtree([sh.box(0, 0, 2, 2)] * 7)
    points = np.array([sh.Point(1, 1)] * 5, dtype=object)
    small = visibility._Pairs(left=100, batch=6)
    with pytest.raises(ValueError, match="visibility_pair_budget"):
        visibility._Bounded(tree, small, 100).query(points[:1])
    assert small.left == 100
    budget = visibility._Pairs(left=40, batch=14)
    index = visibility._Bounded(tree, budget, 35)
    assert np.array_equal(index.query(points), tree.query(points))
    assert budget.left == 5
    with pytest.raises(ValueError, match="visibility_pair_budget"):
        visibility._Bounded(tree, budget, 35).query(points[:1])
    assert budget.left == 5
    cap = visibility._Pairs(left=100, batch=14)
    with pytest.raises(ValueError, match="visibility_pair_budget"):
        visibility._Bounded(tree, cap, 15).query(points)
    assert cap.left == 86


@pytest.mark.parametrize("mode", ["matches", "covers", "rings"])
def test_inherited_queries_bounded(mode: str) -> None:
    with pdf.open() as doc:
        page = doc.new_page(width=200, height=150)
        page.draw_polyline(OUTER, fill=(0.879,) * 3, color=None)
        holes = []
        if mode == "matches":
            for _ in range(5):
                page.draw_line((20, 20), (140, 20), width=0.6)
        else:
            for _ in range(5 if mode == "covers" else 1):
                page.draw_rect((10, 10, 150, 120), color=None, fill=(0, 0, 0))
            if mode == "rings":
                holes = [[(30, 30), (45, 30), (45, 45), (30, 45)]]
        # 1050 проб внешнего кольца исчерпывают общий бюджет перед внутренним.
        with pytest.raises(ValueError, match="visibility_pair_budget"):
            visibility.inspect(
                page,
                CLIP,
                Polygon(OUTER, holes),
                False,
                pair_limit=1050 if mode == "rings" else 4,
            )
