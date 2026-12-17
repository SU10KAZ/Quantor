"""Пара маршей не становится 3D-лестницей только по полосам ступеней."""

import pymupdf
import pytest
from mask_inputs import rect
from monolith_opening_reviews import openings
from monolith_stairs import StairPair, _stations


@pytest.mark.parametrize("reverse", [True, False])
def test_double_terminal_stroke_keeps_both_pitch_checks(reverse: bool) -> None:
    def row(first: float, second: float) -> list[float]:
        values = [first, second, 70, 80, 90, 100, 110]
        return [-v for v in reversed(values)] if reverse else values

    # 1,13 шага снаружи и 1,06 внутри. Допуск 20 % только на краю.
    marks, gaps = _stations(row(58.7, 59.4), 10)
    assert len(marks) == 6 and not gaps
    assert not _stations(row(58.4, 59.1), 10)[0]  # 1,09 внутри
    assert not _stations(row(57.9, 58.8), 10)[0]  # 1,21 снаружи


@pytest.mark.parametrize("transpose", [True, False])
@pytest.mark.parametrize("reverse", [True, False])
@pytest.mark.parametrize(
    ("hold", "reason"),
    [
        ("", None),
        ("arrow", "arrows"),
        ("same", "arrows"),
        ("wall", "overlap"),
        ("back", "landing"),
        ("back_repeat", None),
        ("back_far_first", "landing"),
        ("back_near_first", "landing"),
        ("gap", "pitch"),
        ("edge_gap", "pitch"),
        ("edge_gap_reordered", "pitch"),
        ("drift", "pitch"),
        ("short_step", "pitch"),
        ("wide_step", "pitch"),
        ("edge_tolerance", "pitch"),
        ("extra", "count"),
        ("offset", "alignment"),
        ("full", "break"),
        ("cut", "outside"),
    ],
)
def test_stair_evidence(
    transpose: bool, reverse: bool, hold: str, reason: str | None
) -> None:
    backs = {
        "back": (),
        "back_repeat": (25, 25),
        "back_far_first": (25, 35),
        "back_near_first": (35, 25),
    }.get(hold, (25,))
    _check_stair(transpose, reverse, hold, reason, backs, 25)


@pytest.mark.parametrize("transpose", [True, False])
@pytest.mark.parametrize("reverse", [True, False])
@pytest.mark.parametrize("far_first", [True, False])
@pytest.mark.parametrize(
    ("hold", "backs", "reason"),
    [
        ("far_wall", (35, 25), None),
        ("far_outside", (35, 25), None),
        ("far_hole", (35, 25), None),
        ("far_wall", (35, 25, 15), None),
        ("wall", (35, 25), "overlap"),
        ("cut", (35, 25), "outside"),
        ("dilution", (35, 25), "overlap"),
        ("middle_wall", (35, 25, 5), "landing"),
        ("far_outside", (35, *range(25, 0, -1)), "landing"),
        ("double_turn", (40.25, 25), "outside"),
        ("clear_double_turn", (35,), None),
        ("double_front", (35,), "overlap"),
        ("pens", (35, 25), "landing"),
    ],
)
def test_landing_candidates(
    transpose: bool,
    reverse: bool,
    far_first: bool,
    hold: str,
    backs: tuple[float, ...],
    reason: str | None,
) -> None:
    _check_stair(
        transpose, reverse, hold, reason, backs[::-1] if far_first else backs, 35
    )


def _check_stair(
    transpose: bool,
    reverse: bool,
    hold: str,
    reason: str | None,
    backs: tuple[float, ...],
    expected_back: int,
) -> None:
    def pt(x: float, y: float) -> tuple[float, float]:
        if reverse:
            y = 200 - y
        return (y, x) if transpose else (x, y)

    def bounds(a: float, b: float, c: float, d: float) -> list[float]:
        x, y = pt(a, b)
        u, v = pt(c, d)
        return [min(x, u), min(y, v), max(x, u), max(y, v)]

    with pymupdf.open() as pdf:
        page = pdf.new_page(width=250, height=250)
        lower: list[float] = [60, 70, 80, 90, 130, 140, 150]
        if hold in ("double_turn", "clear_double_turn"):
            lower.append(60.5)
        if hold == "double_front":
            lower.append(150.5)
        pens = [1.0, 0.5] if hold == "pens" else [1.0]
        if backs and backs[0] == 25:
            pens.reverse()
        for pen in pens:
            for y in (70 if pen == 1 else 70.25, 60, *range(80, 151, 10)):
                page.draw_line(pt(75, y), pt(115, y), width=pen)
        if hold == "full":
            lower = list(range(60, 151, 10))
        elif hold in ("edge_gap", "edge_gap_reordered"):
            lower = [60, 60.5, 100, 110, 120, 130, 140, 150]
            if hold == "edge_gap_reordered":
                lower.reverse()
        elif hold == "drift":
            lower = [60, 70, 79.4, 80, 80.6, 90, 130, 140, 150]
        elif hold == "short_step":
            lower = [60, 70, 80, 80.9, 90, 130, 140, 150]
        elif hold == "wide_step":
            lower = [60, 70, 80, 80.5, 90.9, 130.9, 140.9, 150.9]
        elif hold == "edge_tolerance":
            lower = [60, 60.5, 71.5, 81.5, 91.5, 131.5, 141.5, 151.5]
        for pos in lower:
            if hold == "gap" and pos == 90:
                pos += 3
            if hold == "offset":
                pos += 4
            for pen in pens:
                page.draw_line(pt(30, pos), pt(70, pos), width=pen)
        if hold == "extra":
            page.draw_line(pt(30, 160), pt(70, 160))
        for back in backs:
            width = 0.5 if hold == "pens" and back == 35 else 1
            page.draw_line(pt(30, back), pt(115, back), width=width)
        page.draw_polyline([pt(47, 68), pt(50, 60), pt(53, 68)], width=0.25)
        if hold != "arrow":
            a, b = (68, 60) if hold == "same" else (142, 150)
            page.draw_polyline([pt(92, a), pt(95, b), pt(98, a)], width=0.25)
        page.set_rotation(90)
        pairs: list[StairPair] = []
        edge = {"cut": 40, "far_outside": 30, "double_turn": 27, "pens": 27}.get(
            hold, 0
        )
        slab = rect(bounds(0, edge, 210, 200))
        if hold == "far_hole":
            slab.extend(rect(bounds(55, 27, 65, 32)))
        # Допуск 0,1% для граней 35, 25 и 5: 9,775, 10,625 и 12,325 pt².
        wall = {
            "wall": (55, 30, 65, 50),
            "far_wall": (55, 27, 65, 32),
            "dilution": (55, 40, 65, 41),
            "middle_wall": (55, 27, 66, 28),
            "double_front": (55, 25, 64.8, 36),
        }.get(hold)
        found = openings(
            page,
            slab,
            [rect(bounds(*wall))] if wall else [],
            [rect(bounds(75, 60, 115, 150))],
            30,
            pairs,
        )
        assert len(found) == 1 and found[0]["kind"] == "stairs"
        assert found[0].get("stair_hold") == reason
        if reason is not None:
            assert not pairs
            return
        (pair,) = pairs
        assert pair["axis"] == int(not transpose)
        assert pair["lower_pt"] == [
            pt(30, y)[pair["axis"]] for y in range(150, 59, -10)
        ]
        assert pair["upper_pt"] == pair["lower_pt"][::-1]
        assert pair["back_pt"] == pt(30, expected_back)[pair["axis"]]
        assert pair["inferred"] == [3, 4, 5]
