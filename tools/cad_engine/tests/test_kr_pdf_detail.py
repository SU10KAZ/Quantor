import pytest
from kr_pdf_detail import THRESHOLD, compare
from shapely import Polygon, box


def ident(p):
    return p


def rings(p):
    return [[list(p.exterior.coords), *[list(r.coords) for r in p.interiors]]]


plan = box(0, 0, 100, 100)
hole = box(30, 40, 45, 55)
cut = plan.difference(hole)


@pytest.mark.parametrize(
    "shift,passes", [(0, True), (2, True), (3, False), (200, False)]
)
def test_transfer(shift, passes):
    score, _ = compare(
        "vertical", rings(plan), ident, [(0, 1, box(shift, 0, 100 + shift, 100))]
    )
    assert (score >= THRESHOLD) == passes


def test_missing_host_keeps_hole_in_denominator():
    assert compare("slab", rings(cut), None, []) == (0, [0])


def test_filled():
    assert compare("slab", rings(cut), ident, [(1, 2, plan)]) == (1, [0])


def test_step():
    assert compare(
        "slab",
        rings(cut),
        ident,
        [(0, 1, cut.intersection(box(0, 0, 48, 100))), (2, 3, box(48, 0, 100, 100))],
    ) == (1, [1])


def test_hole_counted_once():
    ring = rings(cut)
    ring[0].append(ring[0][1])
    assert compare("foundation", ring, ident, [(0, 1, cut)]) == (1, [1, 0])


def test_collapsed():
    assert compare("beam", rings(plan), ident, [(1, 1, plan)]) == (0, [])


def test_invalid():
    assert compare(
        "column",
        rings(Polygon([(0, 0), (2, 2), (0, 2), (2, 0)])),
        ident,
        [(0, 2, plan)],
    ) == (0, [])


def test_unmodeled_class():
    assert compare("stairs", rings(plan), ident, []) == (0, [])
