"""Линейный знак — повод для проверки, не автоматический вырез плиты."""

import pymupdf
import pytest
from mask_inputs import OpeningPlan, Sheet, extra_openings, opening_notes, rect
from monolith_opening_reviews import openings
from shapely.geometry import Polygon


@pytest.mark.parametrize("rotation", [0, 90])
def test_supplement_does_not_replace_voids_or_cross_walls(rotation: int) -> None:
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=320, height=240)
        slab = rect([0, 0, 300, 160])
        for x in (10, 50, 90, 130, 170, 210, 250):
            if x != 250:
                page.draw_polyline(
                    [(x, 30), (x + 4, 14), (x + 30, 10)],
                    width=0.5,
                    dashes="[2 2] 0" if x == 210 else None,
                )
            frame = rect([x, 10, x + 30, 30])[0]
            if x in (10, 50):
                slab.append(frame)
            if x == 130:
                page.draw_polyline(frame[:-1], width=1)
            elif x == 90:
                page.draw_polyline(frame, width=1)
            else:
                page.draw_rect(pymupdf.Rect(x, 10, x + 30, 30), width=1)
        page.set_rotation(rotation)
        results = openings(page, slab, [rect([170, 10, 175, 30])], [], 35)
        assert [(hit["kind"], Polygon(hit["ring_pt"]).bounds) for hit in results] == [
            ("symbol", (90, 10, 120, 30)),
            ("partial", (130, 10, 160, 30)),
        ]
        assert len(slab) == 3 and all(hit["witnesses"] == 2 for hit in results)
        assert not openings(page, slab[:2], [], [], 35)


@pytest.mark.parametrize("bridge", [True, False])
def test_outward_step_requires_exact_return_edges(bridge: bool) -> None:
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        slab = rect([0, 0, 200, 200])
        for x in (10, 50, 90):
            page.draw_polyline([(x, 50), (x + 4, 14), (x + 30, 10)], width=0.5)
            if x < 90:
                slab.extend(rect([x, 10, x + 30, 50]))
        page.draw_polyline(
            [
                (125, 20),
                (120, 20),
                (120, 10),
                (90, 10),
                (90, 50),
                (120, 50),
                (120, 40),
                (125, 40),
            ],
            width=1,
        )
        page.draw_line((125, 20), (125, 40 if bridge else 39), width=1)
        (hit,) = openings(page, slab, [], [], 35)
        assert hit["kind"] == ("symbol" if bridge else "partial")
        assert Polygon(hit["ring_pt"]).area == (1300 if bridge else 1200)
        (blocked,) = openings(page, slab, [rect([120, 20, 125, 40])], [], 35)
        assert blocked["kind"] == "partial"
        assert Polygon(blocked["ring_pt"]).area == 1200


def test_hatch_dimension_ticks_and_duplicate_anchor_do_not_confirm_a_symbol() -> None:
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        slab = rect([0, 0, 250, 100])
        for x in (10, 50):
            slab.extend(rect([x, 10, x + 30, 30]))
        for x in (10, 10, 90):
            page.draw_polyline([(x, 30), (x + 4, 14), (x + 30, 10)], width=0.5)
        for x in (90, 130, 170, 210):
            page.draw_rect(pymupdf.Rect(x, 10, x + 30, 30), width=1)
        assert not openings(page, slab, [], [], 35)
        page.draw_polyline([(50, 30), (54, 14), (80, 10)], width=0.5)
        for x in range(130, 151, 4):
            page.draw_line((x, 30), (x + 10, 10), width=0.5)
        page.draw_line((165, 20), (205, 20), width=0.5)
        for x in (170, 200):
            page.draw_line((x - 3, 23), (x + 3, 17), width=0.5)
        page.draw_polyline(
            [(210, 30), (214, 14), (240, 10)], width=0.5, stroke_opacity=0
        )
        (hit,) = openings(page, slab, [], [], 35)
        assert Polygon(hit["ring_pt"]).bounds == (90, 10, 120, 30)


def test_paired_flights_need_matching_pitch_and_room_in_slab() -> None:
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        slab = rect([0, 0, 240, 240])
        runs = [rect([10, 20, 50, 110])]
        for y in range(20, 111, 10):
            page.draw_line((10, y), (50, y))
        assert not openings(page, slab, [], runs, 30)
        for y in (20, 30, 40, 50, 100, 110):
            page.draw_line((55, y), (95, y))
        (hit,) = openings(page, slab, [], runs, 30)
        assert hit["kind"] == "stairs"
        assert Polygon(hit["ring_pt"]).bounds == (10, 20, 95, 110)
        assert not openings(page, slab, [rect([50, 20, 55, 110])], runs, 30)
        assert not openings(page, slab, [], runs, 60)


def test_stepped_sign_keeps_corner_excludes_wall_and_rejects_duplicate() -> None:
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        plate = rect([0, 0, 200, 200])
        known = [[10.0, 10.0, 40.0, 30.0], [50.0, 10.0, 80.0, 30.0]]
        for x in (10, 50, 90, 130):
            page.draw_polyline([(x, 30), (x + 4, 14), (x + 30, 10)], width=0.5)
        for x in (90, 130):
            page.draw_polyline(
                [
                    (x, 30),
                    (x, 10),
                    (x + 30, 10),
                    (x + 30, 20),
                    (x + 20, 20),
                    (x + 20, 30),
                    (x, 30),
                ],
                width=1,
            )
        wall = rect([130, 10, 140, 30])
        assert not extra_openings(page, plate, [wall], known[:1])
        (hit,) = extra_openings(page, plate, [wall], known)
        assert hit["state"] == "review"
        assert Polygon(hit["ring"]).area == 500
        assert not extra_openings(page, plate, [wall], [*known, hit["bounds"]])


def test_plan_tags_require_matching_floor_grid_and_unambiguous_axis_shift() -> None:
    with pymupdf.open() as pdf:
        sheet = Sheet(pdf.new_page(), False)
        sheet.add("shaft_review", [rect([1, 2, 5, 6])])
        sheet.add("slab_hole", [rect([8, 2, 12, 6])])
        x = {"1": 10.0, "2": 20.0, "3": 30.0}
        y = {"А": 40.0, "Б": 50.0, "В": 60.0}
        axes = {
            **{k: [v + 20] for k, v in x.items()},
            **{k: [v + 10] for k, v in y.items()},
        }
        plan = OpeningPlan(
            page=8,
            grid="2",
            floors={5, 6},
            axes=axes,
            tags=[("СС", 13, 24), ("К", 20, 24)],
        )
        title = "Схема расположения несущих конструкций 4 и 6 этажей"
        opening_notes([plan], title, "1", x, y, 30, sheet.elements)
        opening_notes(
            [plan], title.replace("4 и 6", "4"), "2", x, y, 30, sheet.elements
        )
        axes["В"] = [71]
        opening_notes([plan], title, "2", x, y, 30, sheet.elements)
        assert sheet.elements[0]["details"] == {"view": ""}
        axes["В"] = [70]
        opening_notes([plan], title, "2", x, y, 30, sheet.elements)
        assert sheet.elements[0]["details"] == {
            "view": "",
            "opening_notes": ["PDF 8: СС"],
        }
        assert sheet.elements[1]["details"] == {"view": ""}
