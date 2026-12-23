"""Synthetic target geometry only. No generator data and no extracted plans."""

from dataclasses import replace
from math import cos, pi, sin
from unittest import TestCase

from shapely.geometry import LineString, Point, Polygon, box

from tools.cad_engine.zones_kr13 import Row, Sheet, Zone
from tools.cad_engine.zones_kr13_boundaries import (
    Ink,
    Plan,
    Target,
    Witness,
    frame_check,
    quarter_arc,
    verify,
)
from tools.cad_engine.zones_kr13_boundaries_replay import split_screen

WALLS = (
    box(0, 0, 2, 104),
    box(102, 0, 104, 104),
    box(2, 0, 102, 2),
    box(2, 102, 45, 104),
    box(55, 102, 102, 104),
)
DOOR = box(45, 102, 55, 104)
PLAN = Plan(100, WALLS, (DOOR,), (), (), Ink())
CENTER = (22.0, 32.0)
ROW = Row("A/1", "Комната", 100)
SHEET = Sheet("sha", 0, (200, 200), 100, (), (("1", CENTER),), (), (), (), (ROW,))


def witnesses(target: Target) -> list[Witness]:
    return [
        Witness(2, "B/1", box(2, 2, 101, 102), target),
        Witness(1, "C/1", box(2, 2, 102, 101), target),
    ]


def test_target_is_neither_witness_and_order_is_irrelevant() -> None:
    target = Target(PLAN)
    for peers in (witnesses(target), witnesses(target)[::-1]):
        cell, result = verify(target, SHEET, ROW, CENTER, peers)
        assert cell is not None and cell.hausdorff_distance(box(2, 2, 102, 102)) < 1e-8
        assert not result["reasons"]
        assert len(result["supports"]) == 2
        assert all(not cell.equals(p.poly) for p in peers)


def test_arc_furniture_and_dimension_cannot_bridge_gap() -> None:
    points = [
        (45 + 10 * cos(i * pi / 16), 102 - 10 * sin(i * pi / 16)) for i in range(9)
    ]
    assert quarter_arc(points, 100)
    assert not quarter_arc([(45 + i, 102.0) for i in range(11)], 100)
    ink = Ink(
        (),
        (LineString(points),),
        (LineString([(45, 102), (55, 102)]),),
        (Point(50, 102),),
    )
    target = Target(replace(PLAN, doors=(), gaps=(DOOR,), ink=ink))
    cell, result = verify(target, SHEET, ROW, CENTER, witnesses(Target(PLAN)))
    assert cell is None
    assert {"no_closed_cell", "opening_changed"} <= set(result["reasons"])
    data = target.evidence(box(2, 2, 102, 102))
    assert data["unsupported"] > 0 and data["gap_contacts"] == 1
    assert data["dimension_text_near"] == data["furniture_like_near"] == 1
    assert target.evidence(Polygon([*points, (45, 102)]))["arc_like"] > 0


def test_numerical_closing_cannot_confirm_real_seam() -> None:
    target = Target(replace(PLAN, doors=(box(45.06, 102, 55, 104),)))
    _, result = verify(target, SHEET, ROW, CENTER, witnesses(target))
    assert "open_seam" in result["reasons"]


def test_foreign_manual_duplicate_and_bad_peers() -> None:
    target = Target(PLAN)
    foreign = Zone(ROW, box(20, 20, 40, 40), "B", "unknown")
    sheet = replace(
        SHEET, zones=(foreign,), circles=SHEET.circles * 2, mop=(("03.1", (5, 5)),)
    )
    peers = witnesses(target)
    _, result = verify(target, sheet, ROW, CENTER, [peers[0], peers[0]])
    assert {
        "foreign_label",
        "foreign_zone",
        "protected",
        "ambiguous_mark",
        "insufficient_peers",
        "ambiguous_assignment",
    } <= set(result["reasons"])
    _, result = verify(
        target,
        SHEET,
        ROW,
        CENTER,
        [peers[0], replace(peers[1], poly=box(2, 2, 60, 102))],
    )
    assert "peer_disagreement" in result["reasons"]


def test_split_needs_two_independent_cells_and_common_wall() -> None:
    pts = {"A/1": CENTER, "A/2": (80.0, 32.0)}
    merged = Zone(Row("A/1+A/2", "Комнаты", 98), box(2, 2, 102, 102), "A", "auto")
    sheet = replace(SHEET, circles=(("1", CENTER), ("2", pts["A/2"])), zones=(merged,))
    assert "same_cell" in str(split_screen(Target(PLAN), sheet, pts)[0]["reasons"])
    walls = (
        *WALLS[:3],
        box(2, 102, 20, 104),
        box(30, 102, 70, 104),
        box(80, 102, 102, 104),
        box(51, 2, 53, 102),
    )
    target = Target(
        replace(PLAN, walls=walls, doors=(box(20, 102, 30, 104), box(70, 102, 80, 104)))
    )
    assert split_screen(target, sheet, pts)[0]["reasons"] == []


def test_misaligned_frame_rejected() -> None:
    walls = tuple(box(i * 60, 0, i * 60 + 30, 30) for i in range(6))

    def strokes(offset: float) -> Ink:
        return Ink(
            tuple(
                LineString([(a[0] + offset, a[1]), (b[0] + offset, b[1])])
                for wall in walls
                for a, b in zip(wall.exterior.coords, list(wall.exterior.coords)[1:])
            )
        )

    assert frame_check(walls, strokes(0)) == (24, 24)
    with TestCase().assertRaisesRegex(ValueError, "unverified"):
        frame_check(walls, strokes(3))
