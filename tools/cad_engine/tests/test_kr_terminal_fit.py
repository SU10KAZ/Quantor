"""Синтетические проверки опоры и продолжения вертикали, размеры в мм."""

import json

import pytest
from kr_terminal_fit import Shape, TerminalResult, terminal
from shapely import MultiPolygon, Polygon, box

WALL = box(0, 0, 2000, 400)
SLAB = box(-100, -100, 2200, 500)


def refused(result: TerminalResult, top: float, code: str) -> None:
    assert not result["ok"] and result["code"] == code
    assert result["top_mm"] == top and result["removed_m3"] == 0
    assert json.loads(json.dumps(result, allow_nan=False)) == result


@pytest.mark.parametrize("top", [2801, 3000, 3200])
def test_net_volume_and_unchanged_rings(top: int) -> None:
    hole = box(100, 100, 200, 200)
    profile = WALL.difference(hole)
    slab = MultiPolygon([SLAB.difference(hole), box(3000, 0, 3100, 100)])
    upper = MultiPolygon([profile]) if top > 3000 else None
    before = profile.wkb, slab.wkb
    result = terminal(profile, -500, top, slab, 2800, 3000, upper)
    assert result["ok"] and result["top_mm"] == 2800
    assert result["removed_m3"] == pytest.approx(790000 * (top - 2800) / 1e9)
    proof = result["evidence"]
    assert proof["profile_holes"] == 1 and proof["slab_holes_met"] == 0
    assert proof["support_share"] == 1
    assert proof["above_deck_mm"] == max(0, top - 3000)
    assert (profile.wkb, slab.wkb) == before
    assert json.loads(json.dumps(result, allow_nan=False)) == result


@pytest.mark.parametrize(
    ("bottom", "top", "deck", "code"),
    [
        (2800, 3000, 3000, "outside_height"),
        (0, 2800, 3000, "outside_height"),
        (0, 3000, 2800, "invalid_levels"),
        (0, 3000, float("inf"), "invalid_levels"),
        (0, 3000.01, 3000, "missing_upper"),
    ],
)
def test_levels(bottom: float, top: float, deck: float, code: str) -> None:
    refused(terminal(WALL, bottom, top, SLAB, 2800, deck), top, code)


def test_support_both_limits_inclusive() -> None:
    slab = box(2, -100, 2200, 500)
    result = terminal(WALL, 0, 3000, slab, 2800, 3000)
    assert result["ok"] and result["removed_m3"] == 0.16
    proof = result["evidence"]
    assert proof["support_share"] == 0.999
    assert proof["unsupported_parts_mm2"] == [800] and proof["beyond_gap_mm2"] == 0

    short = box(0, 0, 1999, 400)
    refused(terminal(short, 0, 3000, slab, 2800, 3000), 3000, "insufficient_support")
    long = box(0, 0, 4000, 400)
    result = terminal(long, 0, 3000, box(2.01, -1, 4001, 401), 2800, 3000)
    refused(result, 3000, "support_gap")
    assert result["evidence"]["beyond_gap_mm2"] == pytest.approx(4)


def test_tiny_hole_slit_and_severed_end() -> None:
    for cut, code in [
        (box(1, 100, 2, 110), "slab_hole"),
        (box(900, -200, 901, 50), "internal_cut"),
        (box(1, -200, 2, 600), "split_support"),
    ]:
        result = terminal(WALL, 0, 3000, SLAB.difference(cut), 2800, 3000)
        refused(result, 3000, code)
        assert result["evidence"]["beyond_gap_mm2"] == 0
    assert result["evidence"]["support_parts_mm2"] == [799200, 400]


def test_upper_both_limits_inclusive() -> None:
    column = box(0, 0, 300, 300)
    result = terminal(column, 0, 3100, SLAB, 2800, 3000, box(6, 0, 306, 300))
    assert result["ok"] and result["removed_m3"] == 0.027
    proof = result["evidence"]
    assert proof["lower_share"] == proof["upper_share"] == 0.98
    assert proof["hausdorff_mm"] == 6


@pytest.mark.parametrize(
    ("upper", "code"),
    [
        (box(0, 0, 195, 200), "upper_coverage"),
        (box(0, 0, 205, 200), "upper_coverage"),
        (box(0, 0, 200, 200).difference(box(1, 10, 2, 11)), "upper_cut"),
        (MultiPolygon([box(0, 0, 1, 200), box(2, 0, 200, 200)]), "upper_cut"),
        (MultiPolygon([box(0, 0, 200, 200), box(206, 0, 206.1, 1)]), "upper_deviation"),
    ],
)
def test_continuation_checks_both_shapes(upper: Shape, code: str) -> None:
    result = terminal(box(0, 0, 200, 200), 0, 3200, SLAB, 2800, 3000, upper)
    refused(result, 3200, code)


def test_deep_slit_between_close_vertices() -> None:
    cut = WALL.difference(box(900, -10, 920, 395))
    for lower, upper in [(WALL, cut), (cut, WALL)]:
        result = terminal(lower, 0, 3200, SLAB, 2800, 3000, upper)
        refused(result, 3200, "upper_cut")
        assert result["evidence"]["hausdorff_mm"] == 5


def test_invalid_contours_are_not_repaired() -> None:
    bow = Polygon([(0, 0), (10, 10), (10, 0), (0, 10)])
    refused(terminal(bow, 0, 3000, SLAB, 2800, 3000), 3000, "invalid_profile")
    refused(terminal(WALL, 0, 3000, Polygon(), 2800, 3000), 3000, "invalid_slab")
    refused(terminal(WALL, 0, 3100, SLAB, 2800, 3000, bow), 3100, "invalid_upper")
