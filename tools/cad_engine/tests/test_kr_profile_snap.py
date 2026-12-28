"""Синтетические проверки переноса контура на сетку, без файлов заказчика."""

from copy import deepcopy

import pytest
from kr_profile_snap import snap
from shapely import Polygon, box


def outline(x, y, w=1000, h=800):
    return [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]


def refused(raw, code):
    result = snap(raw)
    assert result["code"] == code
    assert result["shape"] is None and result["accepted"] is False
    return result


def dumbbell(low, high):
    """Две части 100 × 100 мм, соединённые перешейком."""
    return [
        (0, 0),
        (100, 0),
        (100, low),
        (200, low),
        (200, 0),
        (300, 0),
        (300, 100),
        (200, 100),
        (200, high),
        (100, high),
        (100, 100),
        (0, 100),
    ]


def test_clean_profile_is_only_rounded():
    holes = [outline(600.0003, 100, 50, 50), outline(100.0003, 100, 80, 80)]
    raw = [outline(0.0002, 0.0001), *holes]
    source = deepcopy(raw)
    result = snap(raw)
    assert result["code"] == "ok" and result["method"] == "rounded"
    assert result["accepted"] is False and raw == source
    shape = result["shape"]
    assert shape.equals(
        box(0, 0, 1000, 800) - box(600, 100, 650, 150) - box(100, 100, 180, 180)
    )
    # Порядок отверстий исходный, по нему их сопоставляют с маской.
    assert [Polygon(r).area for r in shape.interiors] == pytest.approx([2500, 6400])
    assert result["shift_mm"] < 0.0008 and result["spikes"] == 0
    assert result["vertices"] == [12, 12]


def test_closed_ring_gives_same_shape():
    ring = outline(0.0002, 0.0001)
    assert snap([ring])["shape"].equals(snap([[*ring, ring[0]]])["shape"])


@pytest.mark.parametrize("offset", [0, 250000])
@pytest.mark.parametrize("tip", [1300, 700])
def test_zero_width_spike_or_slit_is_removed(tip, offset):
    ring = [
        (0, 0),
        (1000, 0),
        (1000, 400.0001),
        (tip, 400.0002),
        (1000, 400.0003),
        (1000, 800),
        (0, 800),
    ]
    result = snap([[(x + offset, y + offset) for x, y in ring]])
    assert result["code"] == "ok" and result["method"] == "snapped"
    assert result["shape"].equals(box(offset, offset, offset + 1000, offset + 800))
    assert result["spikes"] == 1 and result["spike_mm"] == pytest.approx(300, abs=0.01)
    assert result["difference_mm2"] == pytest.approx(0.03, abs=0.001)


@pytest.mark.parametrize("width", [0.4, 0.002])
def test_real_neck_survives(width):
    result = snap([dumbbell(50.0001, 50.0001 + width)])
    assert result["code"] == "ok"
    neck = result["shape"].intersection(box(140, 0, 160, 100))
    assert neck.area == pytest.approx(20 * width, rel=0.001)


def test_neck_below_precision_does_not_split():
    refused([dumbbell(50.0001, 50.0004)], "split_profile")


def test_vanishing_hole_is_refused():
    hole = outline(100.0001, 100.0001, 0.0003, 0.0003)
    refused([outline(0, 0), hole], "changed_holes")


def test_hole_comparable_with_precision_is_refused():
    refused([outline(0, 0), outline(100.0004, 100.0004, 0.05, 0.05)], "ring_size")


def test_closed_slit_does_not_make_new_hole():
    ring = [
        (0, 0),
        (1000, 0),
        (1000, 400.0001),
        (700, 400.0001),
        (700, 300),
        (500, 300),
        (500, 500),
        (700, 500),
        (700, 400.0004),
        (1000, 400.0004),
        (1000, 800),
        (0, 800),
    ]
    refused([ring], "changed_holes")


def test_hole_does_not_reach_shell():
    refused([outline(0, 0), outline(0.0004, 100, 50, 50)], "changed_holes")
    corner = [(0.0004, 150), (50, 100), (100, 150), (50, 200)]
    refused([outline(0, 0), corner], "changed_contact")


def test_existing_contact_is_kept():
    shell = [(0, 0), (1000, 0), (1000, 1000)]
    result = snap([shell, [(300, 300), (500, 100), (600, 200)]])
    assert result["code"] == "ok" and result["holes"] == 1
    shape = result["shape"]
    assert (300, 300) in shape.exterior.coords
    assert shape.interiors[0].distance(shape.exterior) == 0
    assert result["delta_mm2"] == pytest.approx(0, abs=1e-6)


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        ([], "bad_input"),
        ([[(0, 0), (1, 1)]], "bad_input"),
        ([[(0, 0), (float("nan"), 0), (1, 1)]], "coordinate_range"),
        ([[(0, 0), (10, 10), (10, 0), (0, 10)]], "invalid_source"),
    ],
)
def test_wrong_input_is_refused(raw, code):
    refused(raw, code)
