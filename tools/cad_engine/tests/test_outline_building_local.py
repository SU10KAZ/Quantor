"""Граница, вырезы и двухсторонняя проверка на синтетических следах в мм."""

import pytest
from outline_building_local import material, project
from shapely import MultiPolygon, Polygon, box
from shapely.affinity import translate

HOLE = box(100, 100, 120, 120)
NOTCH = box(200, 0, 250, 50)
OUTER = Polygon([(0, 0), (200, 0), (200, 50), (250, 50), (250, 0), (400, 0), (400, 400), (0, 400)])
PLATE = Polygon(OUTER.exterior, [HOLE.exterior])


def test_no_second_deduction() -> None:
    result = material(PLATE, (HOLE,), (NOTCH,))
    assert result.outer_mm2 == 157500 and result.holes_mm2 == 400
    assert result.net_mm2 == 157100
    assert material(PLATE, (HOLE,), ()) == result


@pytest.mark.parametrize(
    "holes,notches",
    [
        ((), ()),
        ((HOLE, HOLE), ()),
        ((NOTCH,), ()),
        ((HOLE,), (HOLE,)),
        ((HOLE,), (NOTCH, NOTCH)),
        ((translate(HOLE, 1, 0),), ()),
        ((HOLE,), (translate(NOTCH, 0, -80),)),
    ],
)
def test_wrong_annotation(holes: tuple[Polygon, ...], notches: tuple[Polygon, ...]) -> None:
    with pytest.raises(ValueError):
        material(PLATE, holes, notches)


@pytest.mark.parametrize(
    "foot", [HOLE, NOTCH, box(-5, 0, 0, 10), box(-5, -5, 0, 0), box(101, 101, 110, 110)]
)
def test_buffer_does_not_create_contact(foot: Polygon) -> None:
    result = project(foot, PLATE)
    assert not result.positive and not result.within_edge and not result.exact


def test_every_component_and_both_planes() -> None:
    foot = box(101, 101, 109, 109)
    assert project(foot, OUTER).exact
    assert not project(foot, PLATE).positive
    combined = project(MultiPolygon([foot, box(20, 20, 30, 30)]), PLATE)
    assert combined.intersection_mm2 > 0 and not combined.positive and not combined.within_edge


def test_edge_limit() -> None:
    foot = box(0, 20, 40, 40)
    assert project(foot, PLATE).exact and project(foot, PLATE).margin_mm == 0
    contact = project(translate(foot, -25, 0), PLATE)
    assert contact.within_edge and not contact.exact and contact.outside_mm2 == 500
    assert not project(translate(foot, -25.001, 0), PLATE).within_edge


@pytest.mark.parametrize(
    "bad", [Polygon(), Polygon([(0, 0), (8, 8), (0, 8), (8, 0)]), Polygon([(0, 0), (1, 0), (2, 0)])]
)
def test_invalid(bad: Polygon) -> None:
    with pytest.raises(ValueError):
        project(bad, PLATE)
    with pytest.raises(ValueError):
        project(HOLE, bad)
