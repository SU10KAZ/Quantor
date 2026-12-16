"""Линейный знак — повод для проверки, не автоматический вырез плиты."""

import pymupdf
from mask_inputs import OpeningPlan, Sheet, extra_openings, opening_notes, rect
from shapely.geometry import Polygon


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
