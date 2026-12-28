"""Микросвес у кромки плиты на синтетических контурах, мм."""

import pytest
from kr_edge_joint import edge_joint
from shapely import MultiPolygon, Polygon, box
from shapely.affinity import translate

COLUMN = box(0, 0, 500, 500)
SLAB = box(3, -2000, 5000, 3000)


def check(lower=COLUMN, upper=COLUMN, slab=SLAB, residual=3.0):
    result = edge_joint(lower, upper, slab, residual_mm=residual)
    assert set(result) == {"accepted", "reason", "infill"}
    assert result["accepted"] is False
    assert (result["reason"] is None) == (result["infill"] is not None)
    return result


def refused(reason, **kwargs):
    assert check(**kwargs)["reason"] == reason


@pytest.mark.parametrize("shift", [(0, 0), (200_000, -150_000)])
def test_straight_edge(shift):
    column = translate(COLUMN, *shift)
    result = check(column, column, translate(SLAB, *shift))
    assert result["reason"] is None
    assert result["infill"].equals(translate(box(0, 0, 3, 500), *shift))


def test_outer_corner():
    slab = box(3, 3, 5000, 5000)
    infill = check(slab=slab)["infill"]
    assert infill.equals(COLUMN.difference(slab))
    assert not infill.relate_pattern(slab, "2********")


def test_two_opposite_edges():
    infill = check(slab=box(3, -2000, 497, 3000))["infill"]
    assert isinstance(infill, MultiPolygon)
    assert infill.equals(MultiPolygon([box(0, 0, 3, 500), box(497, 0, 500, 500)]))


def test_rotated_edge():
    # Поворот 3-4-5, все вершины и пересечения целые.
    column = Polygon([(0, 0), (400, 300), (100, 700), (-300, 400)])
    slab = Polygon([(-803, -596), (1597, 1204), (397, 2804), (-2003, 1004)])
    expected = Polygon([(0, 0), (400, 300), (397, 304), (-3, 4)])
    result = check(column, column, slab, residual=5)
    assert result["reason"] is None
    assert result["infill"].symmetric_difference(expected).area < 1e-6


def test_edge_crosses_column_face():
    slab = Polygon([(-10, -900), (5000, -900), (5000, 1100), (10, 1100)])
    result = check(slab=slab)
    assert result["reason"] is None
    expected = Polygon([(0, 100), (4, 500), (0, 500)])
    assert result["infill"].symmetric_difference(expected).area < 1e-6


def test_difference_of_columns_lies_on_slab():
    wide = box(0, 0, 503, 500)
    for lower, upper in ((wide, COLUMN), (COLUMN, wide)):
        result = check(lower, upper)
        assert result["reason"] is None
        assert result["infill"].equals(box(0, 0, 3, 500))


def test_no_infill_outside_common_projection():
    outside = box(-2, 0, 500, 500)
    refused("lower_open", lower=outside)
    refused("upper_open", upper=outside)
    # Сдвиг вдоль кромки оставляет открытым уголок торца.
    refused("lower_open", upper=translate(COLUMN, 0, 2))


def test_columns_must_match():
    refused("columns_differ", upper=translate(COLUMN, 20, 0))
    refused("columns_differ", upper=translate(COLUMN, 3, 0), residual=0)
    refused("columns_differ", upper=box(0, 0, 500, 400))


def test_width_follows_residual():
    slab = box(4, -2000, 5000, 3000)
    assert check(slab=slab, residual=3)["reason"] is None
    refused("wide_gap", slab=slab, residual=2)
    assert check(slab=box(1, -2000, 5000, 3000), residual=0)["reason"] is None


def test_large_residual_does_not_widen_tolerance():
    assert check(residual=6.5)["reason"] is None
    refused("residual_too_large", residual=6.6)
    refused("residual_too_large", residual=100)


def test_real_step():
    refused("wide_gap", slab=box(10, -2000, 5000, 3000))
    # Микросвес на одной половине не оправдывает уступ на другой.
    step = SLAB.difference(box(0, 250, 60, 3000))
    refused("wide_gap", slab=step)


def test_share():
    small = box(0, 0, 100, 100)
    refused("large_gap", lower=small, upper=small, slab=box(4, -2000, 5000, 3000))


@pytest.mark.parametrize(
    "hole",
    [
        box(520, 100, 700, 300),
        box(500, 100, 700, 300),
        box(200, 200, 201, 201),
        box(50, -250, 300, -50),
    ],
)
def test_near_hole(hole):
    refused("near_hole", slab=SLAB.difference(hole))


def test_distant_hole_stays():
    hole = box(600, 100, 800, 300)
    result = check(slab=SLAB.difference(hole))
    assert result["reason"] is None
    assert not result["infill"].intersects(hole)


def test_open_slot_in_front_of_column():
    plate = box(-2000, -2000, 5000, 3000)
    refused("not_outer_edge", slab=plate.difference(box(-5, -1500, 3, 4000)))


def test_open_niche_around_column():
    plate = box(-1000, -2000, 5000, 3000)
    refused("not_outer_edge", slab=plate.difference(box(-2000, 0, 3, 500)))


def test_other_plate_across_joint():
    other = box(-2000, -2000, -20, 3000)
    refused("not_outer_edge", slab=MultiPolygon([SLAB, other]))


def test_distant_plate_is_ignored():
    other = box(-2000, -2000, -500, 3000)
    result = check(slab=MultiPolygon([SLAB, other]))
    assert result["reason"] is None
    assert result["infill"].equals(box(0, 0, 3, 500))


def test_column_over_joint():
    slab = MultiPolygon([box(3, -2000, 5000, 248), box(3, 252, 5000, 3000)])
    refused("split_slab", slab=slab)


def test_short_tooth():
    plate = box(0, -2000, 5000, 3000)
    refused("short_contact", slab=plate.difference(box(0, 200, 4, 220)))


def test_nothing_to_add():
    refused("already_covered", slab=box(0, -2000, 5000, 3000))
    refused("no_slab", slab=box(1000, -2000, 5000, 3000))
    refused("no_slab", slab=box(500, -2000, 5000, 3000))


def test_thinner_than_export_precision():
    refused("unstable_boundary", slab=box(0.005, -2000, 5000, 3000))


@pytest.mark.parametrize("residual", [-1, float("nan"), float("inf"), None, True])
def test_invalid_residual(residual):
    refused("invalid_residual", residual=residual)


def test_invalid_shapes():
    bow = Polygon([(0, 0), (500, 500), (500, 0), (0, 500)])
    hollow = COLUMN.difference(box(100, 100, 200, 200))
    for bad in (None, Polygon(), bow, hollow, MultiPolygon([COLUMN])):
        refused("invalid_profile", lower=bad)
        refused("invalid_profile", upper=bad)
    for bad in (None, Polygon(), bow):
        refused("invalid_slab", slab=bad)
