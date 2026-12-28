import pytest
from kr_ring_precision import restore_rings
from shapely import Polygon, box

shell = box(0, 0, 50, 50)
hole = box(2, 2, 6, 6)
raw = box(2.4, 1.65, 5.72, 6.32)
plate = shell.difference(hole)


def test_preserve_boundary():
    s, r = restore_rings(plate, {1: raw})
    assert r == {1: "ok"} and s.equals(shell.difference(raw))
    assert plate.equals(shell.difference(hole))


def test_no_new_opening():
    assert restore_rings(shell, {1: raw}) == (shell, {1: "no_unique_match"})


def test_duplicate():
    assert restore_rings(plate, {1: raw, 2: raw}) == (
        plate,
        {1: "ambiguous", 2: "ambiguous"},
    )


def test_neighbors():
    s = plate.difference(box(2, 6.2, 5, 8))
    assert restore_rings(s, {1: raw}) == (s, {1: "neighbor"})


@pytest.mark.parametrize(
    "bad", [Polygon(), box(2, 2, 2.1, 2.1), Polygon([(2, 2), (4, 4), (2, 4), (4, 2)])]
)
def test_bad(bad):
    assert restore_rings(plate, {1: bad}) == (plate, {1: "degenerate"})


def test_distortion():
    assert restore_rings(plate, {1: box(2.6, 2, 6, 6)}) == (
        plate,
        {1: "no_unique_match"},
    )
