"""Vector grammar controls, separate from the archived holdout."""

from dataclasses import replace
from math import cos, pi, sin

import pymupdf
from shapely.geometry import Point, box

from tools.cad_engine.zones_kr13_boundaries import Ink, Plan, Target
from tools.cad_engine.zones_kr13_local import (
    Bar,
    Strokes,
    door_bands,
    glazing,
    recover,
    strokes,
)
from tools.cad_engine.zones_kr13_local_replay import Compare

SCALE = 100.0
ARC = tuple((19 - 8 * cos(i * pi / 16), 1 + 8 * sin(i * pi / 16)) for i in range(9))
JAMBS = (Bar(1, 0, 1, 10.5), Bar(1, 0, 1, 19.5))
HOST = (
    Bar(0, 0, 10.5, 0),
    Bar(0, 0, 10.5, 1),
    Bar(0, 19.5, 30, 0),
    Bar(0, 19.5, 30, 1),
)
LEAF = (Bar(1, 1, 9, 19), Bar(1, 1, 9, 18.6))
SYMBOL = Strokes(JAMBS + HOST + LEAF, (), (ARC,))
RAILS = (Bar(0, 0, 20, 0), Bar(0, 0, 20, 0.4))
FRAMES = tuple(Bar(1, 0, 2, x) for x in (-0.5, 0, 20, 20.5))
RETURNS = (box(-5, 0, -0.5, 2), box(20.5, 0, 25, 2))


def test_door_not_swing_and_rotation() -> None:
    transposed = Strokes(
        tuple(replace(b, axis=1 - b.axis) for b in SYMBOL.heavy),
        (),
        (tuple((y, x) for x, y in ARC),),
    )
    for data, expected in [
        (SYMBOL, box(10.5, 0, 19.5, 1)),
        (transposed, box(0, 10.5, 1, 19.5)),
    ]:
        (door,) = door_bands(data, SCALE)
        assert door.equals(expected)
        assert not door.contains(Point(15, 4))


def test_no_arbitrary_gap_closure() -> None:
    for data in (
        Strokes((), (), (ARC,)),
        Strokes(HOST + JAMBS, (), (ARC,)),
        Strokes(HOST + LEAF, (), (ARC,)),
        Strokes(JAMBS + LEAF, (), (ARC,)),
        Strokes(HOST + LEAF + JAMBS[:1], (), (ARC,)),
        replace(SYMBOL, arcs=()),
    ):
        assert not door_bands(data, SCALE)


def test_glazing_requires_two_returns_and_both_posts() -> None:
    sash = Strokes(FRAMES, RAILS, ())
    (glass,) = glazing(sash, RETURNS, SCALE)
    assert glass.equals(box(-0.5, 0, 20.5, 2))
    for posts, rails, walls in [
        (FRAMES, RAILS, RETURNS[:1]),
        (FRAMES[1:], RAILS, RETURNS),
        (FRAMES, RAILS[:1], RETURNS),
        ((), RAILS, RETURNS),
    ]:
        assert not glazing(Strokes(posts, rails, ()), walls, SCALE)


def test_isolated_heavy_cabinet_and_dimension_line() -> None:
    cabinet = Strokes(
        (Bar(0, 0, 12, 0), Bar(0, 0, 12, 3), Bar(1, 0, 3, 0), Bar(1, 0, 3, 12)),
        (Bar(0, 0, 12, 6),),
        (),
    )
    local = recover(cabinet, SCALE)
    assert not local.walls and not local.glass and not local.doors


def test_gray_leaf_and_black_thin_dimension_are_not_walls() -> None:
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.draw_line((10, 20), (50, 20), color=(0.5, 0.5, 0.5), width=0.6)
        page.draw_line((10, 30), (50, 30), color=(0, 0, 0), width=0.2)
        data = strokes(page, SCALE)
        assert not data.heavy and len(data.light) == 1
        assert not recover(data, SCALE).walls


def test_existing_gap_veto_and_deduplication_survive_pdf_evidence() -> None:
    local = recover(SYMBOL, SCALE)
    (door,) = local.doors
    old = Target(Plan(SCALE, (), (door,), (door,), (), Ink()))
    comparison = Compare(old, local)
    assert comparison.new.plan.gaps == (door,)
    assert comparison.new.plan.doors == (door,)
    assert comparison.additions == ()
