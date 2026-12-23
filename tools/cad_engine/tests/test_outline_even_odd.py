"""Контроль чётности при касании колец обрезки PDF."""

import math
from itertools import pairwise

import pymupdf as pdf
import pytest
from outline_even_odd import MAX_VERTICES, Vertex, touching_cycles
from outline_fill_review import _path
from shapely import Point

PATH: list[Vertex] = [(0, 0), (8, 0), (8, 8), (0, 8), (0, 0), (3, 1), (1, 3), (0, 0)]


@pytest.mark.parametrize("start", range(len(PATH) - 1))
@pytest.mark.parametrize("reverse", [False, True])
def test_nested_loop(start: int, reverse: bool) -> None:
    path = PATH[start:] + PATH[1 : start + 1]
    shape = touching_cycles(path[::-1] if reverse else path, even_odd=True)
    assert shape is not None and shape.area == 60
    assert shape.contains(Point(5, 5))
    assert not shape.contains(Point(1, 1))


def test_two_exterior_parts() -> None:
    shape = touching_cycles(PATH[:5] + [(-3, -1), (-1, -3), (0, 0)], even_odd=True)
    assert shape is not None and shape.area == 68 and shape.geom_type == "MultiPolygon"


@pytest.mark.parametrize(
    "path",
    [
        PATH[:-1],
        PATH[:5] + [(0, 1), (1, 3), (0, 0)],
        PATH[:5] + [(-2, 1), (2, 2), (0, 0)],
        PATH[:5] + [(math.inf, 1), (1, 3), (0, 0)],
        PATH[:5] + [(1, 1), (2, 2), (0, 0)],
        PATH + PATH[1:],
        PATH[:4] + [(0.00001, 0)] + PATH[5:],
        [(0, 0)] * (MAX_VERTICES + 1),
    ],
)
def test_ambiguous_path(path: list[Vertex]) -> None:
    assert touching_cycles(path, even_odd=True) is None


def test_nonzero_winding_not_applicable() -> None:
    assert touching_cycles(PATH, even_odd=False) is None


@pytest.mark.parametrize("start", range(len(PATH) - 1))
@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("crossing", [False, True])
def test_pdf_clip_invariant_to_start_and_winding(
    start: int, reverse: bool, crossing: bool
) -> None:
    path = PATH[:5] + [(-2, 1), (2, 2), (0, 0)] if crossing else PATH
    loop = path[start:] + path[1 : start + 1]
    if reverse:
        loop.reverse()
    items: list[tuple[object, ...]] = [
        ("l", pdf.Point(a), pdf.Point(b)) for a, b in pairwise(loop)
    ]
    shape = _path(items, True)
    if crossing:
        assert shape is None
    else:
        assert shape is not None and shape.area == 60
