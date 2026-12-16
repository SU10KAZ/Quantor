"""Пара маршей не становится 3D-лестницей только по полосам ступеней."""

import pymupdf
import pytest
from mask_inputs import rect
from monolith_opening_reviews import openings
from monolith_stairs import StairPair


@pytest.mark.parametrize("transpose", [True, False])
@pytest.mark.parametrize("reverse", [True, False])
@pytest.mark.parametrize("hold", ["", "arrow", "same", "wall", "back", "gap"])
def test_stair_evidence(transpose: bool, reverse: bool, hold: str) -> None:
    def pt(x: float, y: float) -> tuple[float, float]:
        if reverse:
            y = 200 - y
        return (y, x) if transpose else (x, y)

    def bounds(a: int, b: int, c: int, d: int) -> list[float]:
        x, y = pt(a, b)
        u, v = pt(c, d)
        return [min(x, u), min(y, v), max(x, u), max(y, v)]

    with pymupdf.open() as pdf:
        page = pdf.new_page(width=250, height=250)
        for y in range(60, 151, 10):
            page.draw_line(pt(75, y), pt(115, y))
            if y <= 90 or y >= 130:
                pos = y + 3 if hold == "gap" and y == 90 else y
                page.draw_line(pt(30, pos), pt(70, pos))
        if hold != "back":
            page.draw_line(pt(30, 25), pt(115, 25))
        page.draw_polyline([pt(47, 68), pt(50, 60), pt(53, 68)], width=0.25)
        if hold != "arrow":
            a, b = (68, 60) if hold == "same" else (142, 150)
            page.draw_polyline([pt(92, a), pt(95, b), pt(98, a)], width=0.25)
        page.set_rotation(90)
        pairs: list[StairPair] = []
        found = openings(
            page,
            rect([0, 0, 210, 210]),
            [rect(bounds(55, 30, 65, 50))] if hold == "wall" else [],
            [rect(bounds(75, 60, 115, 150))],
            30,
            pairs,
        )
        assert len(found) == 1 and found[0]["kind"] == "stairs"
        if hold:
            assert not pairs
            return
        (pair,) = pairs
        assert pair["axis"] == int(not transpose)
        assert pair["lower_pt"] == [
            pt(30, y)[pair["axis"]] for y in range(150, 59, -10)
        ]
        assert pair["upper_pt"] == pair["lower_pt"][::-1]
        assert pair["back_pt"] == pt(30, 25)[pair["axis"]]
        assert pair["inferred"] == [3, 4, 5]
