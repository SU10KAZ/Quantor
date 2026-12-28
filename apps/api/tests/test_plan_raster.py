"""Растр плана сверки монолита: допуск, связные участки, предел габарита."""

from __future__ import annotations

import math

import pytest

from app.services import plan_raster
from app.services.plan_raster import Mask, PlanSizeError, Point, fill


def box(x0: float, y0: float, x1: float, y1: float) -> list[list[Point]]:
    return [[(x0, y0), (x1, y0), (x1, y1), (x0, y1)]]


def cells(mask: Mask) -> set[tuple[int, int]]:
    return {
        (mask.left + bit, y)
        for y, row in mask.rows.items()
        for bit in range(row.bit_length())
        if row >> bit & 1
    }


@pytest.mark.parametrize("by_mm", [0, 10, 50, 80])
@pytest.mark.parametrize("shift", [-300, -95, 0, 40, 260])
def test_beyond_is_the_distance_to_the_nearest_cell(by_mm: int, shift: int) -> None:
    own = fill([box(0, 0, 400, 150), box(700, -80, 760, 300)])
    other = fill([box(shift, 60, shift + 200, 200), box(shift + 650, 0, shift + 700, 90)])
    n, theirs = by_mm / plan_raster.STEP_MM + 0.5, cells(other)
    far = {
        (x, y) for x, y in cells(own) if all((x - a) ** 2 + (y - b) ** 2 > n**2 for a, b in theirs)
    }
    assert cells(own.beyond(other, by_mm)) == far


def test_beyond_nothing_is_everything() -> None:
    own = fill([box(0, 0, 400, 150)])
    assert cells(own.beyond(Mask(0), 50)) == cells(own)
    assert not Mask(0).beyond(own, 50).rows


def test_spots_are_joined_by_a_corner_and_the_largest_goes_first() -> None:
    small, large = box(1000, 0, 1100, 100), box(0, 0, 200, 200)
    corner = box(200, 200, 300, 300)
    # Скоба: две ножки сходятся только в последней строке.
    legs = [box(2000, 0, 2050, 400), box(2200, 0, 2250, 400), box(2000, 400, 2250, 450)]
    found = fill([small, large, corner, *legs]).spots()
    assert [round(spot.m2, 4) for spot in found] == [0.0525, 0.05, 0.01]
    assert (found[2].x, found[2].y) == (1050, 55)
    assert math.fsum(spot.m2 for spot in found) == pytest.approx(0.1125)


def test_outside_of_a_rectangle() -> None:
    mask = fill([box(0, 0, 1000, 100)])
    assert mask.outside((200, 0, 600, 100), 50).area_m2 == pytest.approx(0.05)
    assert mask.outside((-10, -10, 1010, 110), 0).area_m2 == 0
    assert mask.outside((5000, 5000, 6000, 6000), 50).area_m2 == pytest.approx(0.1)


@pytest.mark.parametrize(
    "point",
    [(1e6, 0.0), (0.0, 1e9), (math.nan, 0.0), (0.0, math.inf), (-math.inf, math.nan)],
)
def test_impossible_size_is_refused_before_memory_is_taken(point: Point) -> None:
    with pytest.raises(PlanSizeError, match="Габарит контуров"):
        fill([[[(0.0, 0.0), (100.0, 0.0), point, (100.0, 100.0), (0.0, 100.0)]]])


def test_parts_flown_apart_are_refused_together() -> None:
    parts = [fill([box(0, 0, 100, 100)]), fill([box(600_000, 0, 600_100, 100)])]
    with pytest.raises(PlanSizeError, match="600 × 0 м больше предела"):
        plan_raster.merged(parts)
    assert plan_raster.merged([parts[0], Mask(10**9)]).area_m2 == pytest.approx(0.01)
