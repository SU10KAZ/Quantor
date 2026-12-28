"""Синтетические стыки планов в мм."""

from math import sqrt, ulp

import pytest
from kr_contact_seam import align
from shapely import MultiPolygon, Polygon, box


@pytest.mark.parametrize("width", [1.0, sqrt(2), 1.415, 20.0])
def test_confirmed_long_edge_uses_displacement_not_area(width: float) -> None:
    base = box(-300, 0, 0, 10000)
    top = box(-300, 0, width, 10000)
    lower = {"base": base}
    result = align(lower, {"unrelated": top})
    assert result is not lower and lower["base"] is base
    assert result["base"].equals(top if width <= sqrt(2) else base)
    assert align(result, {"x": top})["base"] is result["base"]


def test_internal_corner_with_independent_step_and_hole() -> None:
    shell = box(0, 0, 200, 200)
    hole = box(20, 20, 80, 80)
    opening = box(120, 120, 121, 121)
    base = Polygon(shell.exterior, [hole.exterior, opening.exterior])
    # Верхний план с фаской в углу шахты, без второго проёма и со ступенью.
    bevel = Polygon([(20, 21), (21, 20), (80, 20), (80, 80), (20, 80)])
    top = Polygon(box(-35, 0, 200, 200).exterior, [bevel.exterior])
    result = align({"base": base}, {"top": top})["base"]
    assert result.equals(Polygon(shell.exterior, [bevel.exterior, opening.exterior]))
    assert result.is_valid and result.covers(base)
    assert result.area - base.area == pytest.approx(0.5)


def test_straight_edge_without_lower_vertices_is_insufficient() -> None:
    base = box(0, 0, 100, 200)
    top = box(80, 50, 101, 150)
    assert align({"a": base}, {"b": top})["a"] is base


def test_unconfirmed_edge_on_top_cannot_seal_a_narrow_slot() -> None:
    top = box(0, 0, 300, 500)
    base = top.difference(box(-1, 90, 1, 110))
    assert align({"a": base}, {"b": top})["a"] is base


def test_closed_ring_is_not_a_seam_even_when_displacement_is_small() -> None:
    shell = box(0, 0, 300, 500)
    base = shell.difference(box(30, 60, 120, 190))
    top = shell.difference(box(31, 61, 119, 189))
    assert align({"a": base}, {"b": top})["a"] is base


def test_step_and_real_notch_survive_even_at_small_area() -> None:
    top = box(0, 0, 300, 500)
    notch = Polygon([(0, 10), (0, 17), (3, 15)])
    base = top.difference(notch)
    assert align({"a": base}, {"b": top})["a"] is base


@pytest.mark.parametrize("offset", [1000.0, 65536.0])
def test_roundoff_at_slanted_edge_requires_exact_coverage(offset: float) -> None:
    a = offset
    corner = (a, a)
    split = (a + 0.3 + ulp(a), a + 0.7)
    top = Polygon([corner, (a + 10, a), (a + 10, a + 7), (a + 3, a + 7)])
    base = Polygon(
        [
            corner,
            split,
            (a - 3, a + 0.7),
            (a - 3, a + 10),
            (a + 10, a + 10),
            (a + 10, a),
        ]
    )
    assert not base.covers(top)
    result = align({"a": base}, {"b": top})["a"]
    assert result.covers(top) and result.covers(base)
    assert result.boundary.hausdorff_distance(base.boundary) < 1e-9
    assert result.is_valid


def test_seam_must_not_cross_another_support() -> None:
    base = box(0, 0, 100, 200)
    obstacle = box(100.5, 10, 120, 30)
    top = box(0, 0, 101, 200)
    lower = {"x": base, "y": obstacle}
    assert align(lower, {"x": top}) == lower
    combined = MultiPolygon([base, obstacle])
    assert align({"z": combined}, {"x": top})["z"] is combined


def test_multipart_with_two_contacts_keeps_keys_and_unrelated_parts() -> None:
    left = box(0, 0, 20, 500)
    right = box(300, 0, 320, 500)
    other = box(600, 0, 700, 10)
    lower = {"z": MultiPolygon([left, right]), "a": other}
    top = MultiPolygon([box(-1, 0, 20, 500), box(300, 0, 321, 500)])
    result = align(lower, {"q": top})
    assert list(result) == list(lower)
    assert isinstance(result["z"], MultiPolygon) and result["z"].equals(top)
    assert result["a"] is other
    assert align(lower, {}) == lower and align({}, {"q": top}) == {}


def test_two_contacts_are_reproducible_in_either_order() -> None:
    base = box(0, 0, 100, 100)
    left = box(-1, 0, 10, 100)
    right = box(90, 0, 101, 100)
    first = align({"a": base}, {"b": left, "c": right})["a"]
    second = align({"a": base}, {"c": right, "b": left})["a"]
    assert first.equals(box(-1, 0, 101, 100))
    assert first.wkb == second.wkb


def test_invalid_profile_is_not_repaired() -> None:
    with pytest.raises(ValueError, match="invalid_profile"):
        align({"a": Polygon([(0, 0), (3, 3), (0, 3), (3, 0)])}, {})
