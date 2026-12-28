"""Векторные планы в памяти. Координаты задаются до поворота страницы."""

import json

import pymupdf
import pytest
from kr_multiplate_plan import recover
from shapely import Point, box


@pytest.fixture
def page():
    with pymupdf.open() as doc:
        yield doc.new_page(width=600, height=480)


def mask() -> dict:
    return {
        "diagnostics": {"window_pt": [20, 20, 560, 430]},
        "scale": {"status": "confirmed", "mm_per_pt": 25},
        "elements": [],
    }


def label(page, x, y, level="+3,250", thickness=180):
    page.insert_text((x, y), level, fontsize=8)
    page.insert_text((x, y + 11), f"t={thickness}", fontsize=8)
    page.draw_rect((x - 3, y - 9, x + 30, y + 2), width=0.2)
    page.draw_rect((x - 3, y + 2, x + 30, y + 13), width=0.2)


def test_separate_plates_and_opening(page):
    page.set_rotation(90)
    page.draw_rect((50, 50, 230, 290), width=0.9)
    page.draw_rect((105, 130, 155, 190), width=0.9)
    page.draw_line((105, 130), (115, 180), width=0.2)
    page.draw_line((115, 180), (155, 190), width=0.2)
    label(page, 75, 80)
    label(page, 155, 240)
    page.draw_rect((310, 110, 480, 310), width=0.9)
    label(page, 350, 140, "-1.250", 280)
    rows = sorted(recover(page, mask()), key=lambda r: r["mm"])
    assert [(r["top"], r["mm"]) for r in rows] == [(3250, 180), (-1250, 280)]
    assert rows[0]["shape"].equals(
        box(50, 50, 230, 290).difference(box(105, 130, 155, 190))
    )
    assert rows[0]["evidence"]["opening_signs_near"] == 1
    assert len(rows[0]["evidence"]["labels"]) == 2
    assert all(r["accepted"] is False and r["shape"].is_valid for r in rows)
    json.dumps([r["evidence"] for r in rows], allow_nan=False)


def test_only_tip_of_bent_leader_assigns_label(page):
    page.draw_rect((50, 50, 230, 290), width=0.9)
    page.draw_rect((300, 50, 450, 290), width=0.9)
    label(page, 120, 80)
    page.draw_line((150, 82), (175, 82), width=0.2)
    page.draw_line((175, 82), (340, 175), width=0.2)
    (row,) = recover(page, mask())
    assert row["shape"].contains(Point(340, 175))
    assert not row["shape"].contains(Point(120, 80))


def test_beam_gap_requires_both_sides(page):
    page.draw_polyline(
        [(135, 60), (50, 60), (50, 250), (300, 250), (300, 60), (155, 60)], width=0.9
    )
    label(page, 90, 150)
    page.draw_line((135, 60), (135, 32), width=0.5)
    assert recover(page, mask()) == []
    page.draw_line((155, 60), (155, 32), width=0.5)
    (row,) = recover(page, mask())
    assert row["shape"].equals(box(50, 60, 300, 250))
    assert "beam_edge_interpolated" in row["evidence"]["reasons"]


def test_no_mask_scale_or_duplicate(page):
    page.draw_rect((50, 50, 230, 290), width=0.9)
    label(page, 110, 170)
    assert not recover(page, {})
    assert not recover(page, {**mask(), "elements": [{"class": "slab"}]})
    assert not recover(
        page, {**mask(), "scale": {"status": "assumed", "mm_per_pt": 30}}
    )


def test_conflict_remains_unaccepted(page):
    page.draw_rect((50, 50, 230, 290), width=0.9)
    label(page, 80, 80)
    label(page, 140, 160, "+3,000", 250)
    rows = recover(page, mask())
    assert len(rows) == 2
    assert all(
        "conflicting_labels" in r["evidence"]["reasons"] and not r["accepted"]
        for r in rows
    )


def test_dashed_return_and_background_do_not_duplicate_the_same_mark(page):
    page.draw_polyline(
        [(130, 60), (50, 60), (50, 220), (270, 220), (270, 60), (200, 60)], width=0.9
    )
    for x in (130, 158, 186):
        page.draw_line((x, 60), (x + 14, 60), width=0.5)
    page.draw_rect((110, 90, 310, 170), color=(0.75, 0.75, 0.75), width=0.8)
    label(page, 150, 125)
    label(page, 430, 240, "+7,100", 220)
    (row,) = recover(page, mask())
    assert row["shape"].equals(box(50, 60, 270, 220))
    proof = row["evidence"]
    assert proof["reliability"] == "low"
    assert "dashed_edge_visible_part_only" in proof["reasons"]
    assert "overlapping_background" in proof["reasons"]
    assert proof["unbound_labels"][0]["top"] == 7100


def test_wall_face_joins_only_when_supported_by_mask(page):
    page.draw_rect((60, 60, 290, 260), width=0.9)
    page.draw_rect((130, 60, 140, 260), width=0.9)
    label(page, 75, 100)
    wall = box(130, 60, 140, 260)
    data = mask()
    data["elements"] = [
        {
            "class": "vertical",
            "id": "wall",
            "polygons_pt": [[list(wall.exterior.coords)]],
        }
    ]
    (row,) = recover(page, data)
    assert row["shape"].equals(box(60, 60, 140, 260))
    assert row["evidence"]["vertical_ids"] == ["wall"]
