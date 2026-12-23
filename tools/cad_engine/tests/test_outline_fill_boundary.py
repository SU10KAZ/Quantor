"""Проверка внешней кромки, происхождения и непрерывности штрихов."""

from itertools import pairwise

import numpy as np
import outline_fill_boundary as boundary
import pymupdf as pdf
import pytest
from shapely import Polygon

CLIP = (0.0, 0.0, 160.0, 130.0)
OUTER = [(20, 20), (140, 20), (140, 110), (20, 110), (20, 20)]
INNER = [(50, 50), (100, 50), (100, 80), (50, 80), (50, 50)]
GRAY = (0.879,) * 3


def _fill(page: pdf.Page) -> None:
    shape = page.new_shape()
    shape.draw_polyline(OUTER)
    shape.draw_polyline(INNER)
    shape.finish(color=None, fill=GRAY, even_odd=True)
    shape.commit()


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("inner", [False, True])
def test_independent_rings(rotation: int, inner: bool) -> None:
    with pdf.open() as doc:
        page = doc.new_page(width=160, height=130)
        _fill(page)
        for a, b in pairwise(OUTER):
            page.draw_line(a, b, width=0.6)
            page.draw_line(a, b, width=0.6)
        if inner:
            page.draw_polyline(INNER, width=0.6)
        page.set_rotation(rotation)
        outer, hole = boundary._inspect(page, CLIP, Polygon(OUTER, [INNER]))
        assert outer["supported"] and outer["stable"] == 1
        assert outer["max_supported_pt"] == 420
        assert hole["supported"] == inner
        assert hole["max_gap_pt"] == (0 if inner else 160)


@pytest.mark.parametrize(
    "reason",
    [
        "background",
        "axis",
        "thin",
        "hidden",
        "red",
        "shift",
        "dash",
        "sign",
        "before",
        "mixed",
        "neighbor",
    ],
)
def test_false_support(reason: str) -> None:
    with pdf.open() as doc:
        page = doc.new_page(width=200, height=160)
        if reason == "before":
            page.draw_polyline(OUTER, width=0.6)
        _fill(page)
        if reason == "axis":
            page.draw_line((1, 20), (159, 20), width=0.6)
        if reason == "thin":
            page.draw_polyline(OUTER, width=0.24)
        if reason == "red":
            page.draw_polyline(OUTER, color=(1, 0, 0), width=0.6)
        if reason == "hidden":
            page.draw_polyline(OUTER, width=0.6)
            page.draw_rect((19, 19, 141, 111), fill=(0, 0, 0), color=None)
        if reason == "dash":
            page.draw_polyline(OUTER, width=0.6, dashes="[2 2] 0")
        if reason == "shift":
            page.draw_polyline([(x + 0.5, y + 0.5) for x, y in OUTER], width=0.6)
        if reason == "sign":
            page.draw_circle((30, 30), 10, width=0.6)
        if reason == "mixed":
            page.draw_polyline(OUTER, width=0.6, fill=GRAY)
        if reason == "neighbor":
            page.draw_line((20, 20), (161, 20), width=0.6)
        outer, _ = boundary._inspect(page, CLIP, Polygon(OUTER, [INNER]))
        assert not outer["supported"] and outer["stable"] == 0


def test_long_gap_even_at_high_total() -> None:
    with pdf.open() as doc:
        page = doc.new_page(width=160, height=130)
        _fill(page)
        page.draw_polyline([(64, 20), *OUTER[1:3]], width=0.6)
        page.draw_polyline([*OUTER[2:], (60, 20)], width=0.6)
        outer, _ = boundary._inspect(page, CLIP, Polygon(OUTER, [INNER]))
        assert outer["stable"] == pytest.approx(416 / 420)
        assert outer["max_gap_pt"] == pytest.approx(4)
        assert outer["holds"] == ["continuous_gap"]


def test_internal_heavy_border_not_a_cut() -> None:
    with pdf.open() as doc:
        page = doc.new_page(width=160, height=130)
        page.draw_polyline(OUTER, color=None, fill=GRAY)
        page.draw_polyline(INNER, width=0.6)
        _, hole = boundary._inspect(page, CLIP, Polygon(OUTER, [INNER]))
        assert hole["stable"] == 1 and hole["transition"] == 0
        assert not hole["supported"]


def test_gap_wraps_at_path_origin() -> None:
    assert boundary._runs(
        np.array([0.0, 2.0, 6.0, 9.0]), np.array([True, False, True])
    ) == [(6.0, 11.0)]
