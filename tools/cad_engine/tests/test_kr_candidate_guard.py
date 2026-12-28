"""Отсев новых тел КР: негодные, дубли, наложения и касания. Только синтетика."""

import math

import pytest
from kr_candidate_guard import guard
from shapely import MultiPolygon, Polygon, box


def body(x0, y0, x1, y1, z0=0, z1=3000):
    return [(z0, z1, box(x0, y0, x1, y1))]


WALL = body(0, 0, 1000, 200)


def test_empty_input():
    assert guard({}, {}) == {}
    assert guard({"w": WALL}, {}) == {}
    assert guard({}, {"a": WALL}) == {"a": "ok"}


@pytest.mark.parametrize(
    ("bad", "code"),
    [
        ([], "bad_body"),
        (None, "bad_body"),
        ([(0, 3000)], "bad_body"),
        (body(0, 0, 10, 10, 5, 5), "bad_height"),
        (body(0, 0, 10, 10, 0, math.inf), "bad_height"),
        (body(0, 0, 10, 10, math.nan, 10), "bad_height"),
        ([(0, 10, Polygon())], "bad_polygon"),
        ([(0, 10, box(0, 0, 10, 10).exterior)], "bad_polygon"),
        ([(0, 10, Polygon([(0, 0), (9, 9), (9, 0), (0, 9)]))], "bad_polygon"),
        ([(0, 10, Polygon([(0, 0), (math.inf, 0), (9, 9)]))], "bad_polygon"),
        (body(0, 0, 1, 1, 0, 1), "bad_volume"),
    ],
)
def test_bad_candidate_does_not_block_others(bad, code):
    assert guard({}, {"bad": bad, "good": WALL}) == {"bad": code, "good": "ok"}


def test_bad_existing_is_an_error():
    with pytest.raises(ValueError, match="bad_existing:w:bad_body"):
        guard({"w": []}, {"a": WALL})


def test_touching_is_allowed():
    candidates = {
        "side": body(1000, 0, 2000, 200),
        "corner": body(1000, 200, 2000, 400),
        "above": body(0, 0, 1000, 200, 3000, 6000),
    }
    assert set(guard({"w": WALL}, candidates).values()) == {"ok"}


def test_overlap_tolerance():
    candidates = {
        "under": body(999.9999, 0, 2000, 1, 0, 1000),  # общий объём 0,1 мм³
        "over": body(999.99, 100, 2000, 200),  # 3000 мм³
    }
    assert guard({"w": WALL}, candidates) == {"under": "ok", "over": "overlap_existing"}


def test_duplicates_of_existing():
    split = [(0, 1000, WALL[0][2]), (1000, 3000, WALL[0][2])]
    candidates = {"w": body(5000, 0, 6000, 200), "copy": split}
    assert guard({"w": WALL}, candidates) == {
        "w": "duplicate_key",
        "copy": "duplicate_existing",
    }


def test_self_overlap():
    candidate = body(0, 0, 100, 100) + body(50, 0, 150, 100)
    stacked = body(500, 0, 600, 100) + body(500, 0, 600, 100, 3000, 6000)
    assert guard({}, {"a": candidate, "b": stacked}) == {"a": "self_overlap", "b": "ok"}


def test_conflicting_candidates_are_both_rejected():
    candidates = {
        "a": WALL,
        "b": body(900, 0, 1900, 200),
        "c": body(5000, 0, 6000, 200),
        "d": body(5000, 0, 6000, 200),
        "e": body(9000, 0, 9500, 200),
    }
    assert guard({}, candidates) == {
        "a": "overlap_candidate",
        "b": "overlap_candidate",
        "c": "duplicate_candidate",
        "d": "duplicate_candidate",
        "e": "ok",
    }


def test_rejected_candidate_does_not_block_good_one():
    candidates = {"bad": body(900, 0, 1900, 200), "good": body(1500, 0, 2500, 200)}
    assert guard({"w": WALL}, candidates) == {"bad": "overlap_existing", "good": "ok"}


def test_holes_and_multipolygon_gaps_are_free():
    ring = Polygon(
        box(0, 0, 1000, 1000).exterior.coords,
        [box(200, 200, 800, 800).exterior.coords],
    )
    pair = MultiPolygon([box(2000, 0, 2100, 100), box(2900, 0, 3000, 100)])
    existing = {"ring": [(0, 200, ring)], "pair": [(0, 200, pair)]}
    candidates = {
        "hole": body(200, 200, 800, 800, 0, 200),
        "gap": body(2100, 0, 2900, 100, 0, 200),
        "hit": body(2950, 0, 3100, 100, 0, 200),
    }
    assert guard(existing, candidates) == {
        "hole": "ok",
        "gap": "ok",
        "hit": "overlap_existing",
    }


def test_order_does_not_matter():
    candidates = {"a": WALL, "b": body(900, 0, 1900, 200), "c": WALL}
    expected = {
        "a": "duplicate_candidate",
        "b": "overlap_candidate",
        "c": "duplicate_candidate",
    }
    assert guard({}, candidates) == expected
    assert guard({}, dict(reversed(candidates.items()))) == expected
