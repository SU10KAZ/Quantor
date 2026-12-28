import json
from math import inf, nan, sqrt

import pytest
from kr_body_review import compare, contact
from shapely import LineString, MultiPolygon, Polygon, box
from shapely.affinity import rotate, translate

PLATE = box(0, 0, 1000, 1000)
OPENING = box(400, 400, 600, 600)
HOLED = Polygon(PLATE.exterior.coords, [OPENING.exterior.coords])
BOWTIE = Polygon([(0, 0), (100, 100), (100, 0), (0, 100)])
BAD_SHAPES = [
    None,
    "POLYGON",
    Polygon(),
    MultiPolygon(),
    BOWTIE,
    LineString([(0, 0), (1, 1)]),
    box(0, 0, 1000, 1e-7),
    translate(PLATE, 1e12, 0),
    MultiPolygon([PLATE, box(500, 500, 1500, 1500)]),
]
BAD_NUMBERS = [None, "0", True, nan, inf, -inf, 1e300, 10**400]


def body(shape, z0=0, z1=3000, gid="a", kind="wall"):
    return {"shape": shape, "z0": z0, "z1": z1, "kind": kind, "gid": gid}


def relation(p, q, za=(0, 3000), zb=(0, 3000)):
    a, b = body(p, *za), body(q, *zb, gid="b", kind="slab")
    result = contact(a, b)
    assert contact(b, a) == pytest.approx(result)
    assert result["accepted"] is False
    json.dumps(result, allow_nan=False)
    return result


# --- compare


def test_same_shape():
    assert compare(HOLED, HOLED, [0, 0]) == {
        "ok": True,
        "code": "equal",
        "equal": True,
        "symmetric_mm2": 0,
        "hausdorff_mm": 0,
        "holes_before": 1,
        "holes_after": 1,
        "accepted": False,
        "reason": None,
    }


def test_vertex_order_and_extra_vertices_do_not_matter():
    after = Polygon([(1000, 1000), (1000, 0), (500, 0), (0, 0), (0, 1000)])
    assert compare(PLATE, after, (0, 0))["equal"]
    assert compare(PLATE, MultiPolygon([after]), (0, 0))["equal"]


def test_shift_is_added_to_after():
    after = translate(HOLED, -100, 50)
    assert compare(HOLED, after, [100, -50])["equal"]
    wrong = compare(HOLED, after, [-100, 50])
    assert (wrong["ok"], wrong["code"], wrong["equal"]) == (True, "different", False)


def test_rounding_is_not_a_difference():
    before = rotate(translate(HOLED, 0.1, 0.7), 17, origin=(0, 0))
    after = translate(before, -12.3, 4.56)
    assert compare(before, after, [12.3, -4.56])["equal"]


def test_small_real_difference_is_kept():
    r = compare(PLATE, box(0, 0, 1000.001, 1000), [0, 0])
    assert not r["equal"]
    assert r["symmetric_mm2"] == pytest.approx(1, rel=1e-3)
    assert r["hausdorff_mm"] == pytest.approx(0.001, rel=1e-3)


def test_lost_hole():
    r = compare(HOLED, PLATE, [0, 0])
    assert (r["code"], r["holes_before"], r["holes_after"]) == ("different", 1, 0)
    assert r["symmetric_mm2"] == pytest.approx(40_000)
    assert r["hausdorff_mm"] == pytest.approx(400)


def test_moved_hole_with_same_area_and_count():
    hole = translate(OPENING, 10, 0)
    after = Polygon(PLATE.exterior.coords, [hole.exterior.coords])
    r = compare(HOLED, after, [0, 0])
    assert (r["equal"], r["holes_before"], r["holes_after"]) == (False, 1, 1)
    assert r["symmetric_mm2"] == pytest.approx(4000)
    assert r["hausdorff_mm"] == pytest.approx(10)


def test_same_vertices_different_edges():
    """Все вершины общие: по ним одним расстояние между границами было бы нулевым."""
    left = Polygon([(0, 0), (100, 0), (100, 100), (0, 100), (50, 50)])
    right = Polygon([(0, 0), (100, 0), (50, 50), (100, 100), (0, 100)])
    r = compare(left, right, [0, 0])
    assert not r["equal"]
    assert r["symmetric_mm2"] == pytest.approx(5000)
    assert r["hausdorff_mm"] == pytest.approx(50 / sqrt(2))


@pytest.mark.parametrize("shape", BAD_SHAPES)
def test_compare_rejects_shape(shape):
    for r, reason in (
        (compare(shape, PLATE, [0, 0]), "before"),
        (compare(PLATE, shape, [0, 0]), "after"),
    ):
        assert (r["ok"], r["code"], r["equal"]) == (False, "invalid", False)
        assert (r["reason"], r["accepted"]) == (reason, False)
        assert r["symmetric_mm2"] is r["hausdorff_mm"] is r["holes_before"] is None


@pytest.mark.parametrize(
    "shift", [None, 5, "00", [], [0], [0, 0, 0], *([0, x] for x in BAD_NUMBERS)]
)
def test_compare_rejects_shift(shift):
    r = compare(PLATE, PLATE, shift)
    assert (r["ok"], r["code"], r["reason"]) == (False, "invalid", "shift")


# --- contact


def test_overlap_volume():
    r = relation(PLATE, box(900, 0, 1500, 500), zb=(2800, 3200))
    assert (r["ok"], r["code"], r["gap_mm"]) == (True, "overlap", 0)
    assert r["volume_m3"] == pytest.approx(100 * 500 * 200 / 1e9)


def test_overlap_sums_parts_and_skips_hole():
    r = relation(HOLED, box(0, 450, 1000, 550))
    assert r["volume_m3"] == pytest.approx(800 * 100 * 3000 / 1e9)


def test_small_overlap_is_not_hidden():
    r = relation(PLATE, box(999.99, 999.99, 1200, 1200))
    assert r["code"] == "overlap"
    assert r["volume_m3"] == pytest.approx(0.01 * 0.01 * 3000 / 1e9, rel=1e-3)


@pytest.mark.parametrize(
    ("other", "zb", "code", "touch", "gap"),
    [
        (box(100, 100, 300, 300), (3000, 6000), "contact", "face", 0),
        (box(100, 100, 300, 300), (3020, 6000), "gap", None, 20),
        (box(1000, 100, 1200, 300), (0, 3000), "contact", "side", None),
        (box(1000, 100, 1200, 300), (3000, 6000), "disjoint", "line", None),
        (box(1000, 1000, 1200, 1200), (0, 3000), "disjoint", "line", None),
        (box(1000, 1000, 1200, 1200), (3000, 6000), "disjoint", "point", None),
        (box(1000, 100, 1200, 300), (3020, 6000), "disjoint", None, None),
        (box(1001, 100, 1200, 300), (0, 3000), "disjoint", None, None),
    ],
)
def test_without_overlap(other, zb, code, touch, gap):
    r = relation(PLATE, other, zb=zb)
    assert (r["ok"], r["code"], r["touch"], r["gap_mm"]) == (True, code, touch, gap)
    assert r["volume_m3"] == 0


@pytest.mark.parametrize(
    ("other", "code", "touch"),
    [
        (OPENING, "contact", "side"),
        (box(450, 450, 550, 550), "disjoint", None),
        (box(400, 450, 500, 550), "contact", "side"),
    ],
)
def test_body_in_hole(other, code, touch):
    r = relation(HOLED, other)
    assert (r["code"], r["touch"], r["volume_m3"]) == (code, touch, 0)
    # Над вырезом общего следа нет, вертикальный зазор не выдумывается.
    assert relation(HOLED, other, zb=(3500, 6000))["gap_mm"] is None


@pytest.mark.parametrize("angle", [0, 17, 33.3, 71])
def test_rotated_neighbours_do_not_overlap(angle):
    p = rotate(box(0, 0, 5000, 200), angle, origin=(0, 0))
    q = rotate(box(1300, 200, 1500, 4000), angle, origin=(0, 0))
    r = relation(p, q)
    assert (r["code"], r["touch"], r["volume_m3"]) == ("contact", "side", 0)


def test_height_rounding():
    column = box(100, 100, 300, 300)
    for z in (3000 - 1e-9, 3000 + 1e-9):
        r = relation(PLATE, column, zb=(z, 6000))
        assert (r["code"], r["gap_mm"], r["volume_m3"]) == ("contact", 0, 0)
    assert relation(PLATE, column, zb=(3000.001, 6000))["code"] == "gap"
    assert relation(PLATE, column, zb=(2999.999, 6000))["code"] == "overlap"


def test_multipolygon_overlap_wins_over_touch():
    parts = MultiPolygon([box(1000, 0, 1100, 100), box(900, 500, 1100, 600)])
    r = relation(PLATE, parts)
    assert r["code"] == "overlap"
    assert r["volume_m3"] == pytest.approx(100 * 100 * 3000 / 1e9)


def rejected(a, b):
    r = contact(a, b)
    assert (r["ok"], r["code"], r["accepted"]) == (False, "invalid", False)
    assert r["volume_m3"] is r["gap_mm"] is None
    return r["reason"]


@pytest.mark.parametrize("shape", BAD_SHAPES)
def test_contact_rejects_shape(shape):
    good = body(PLATE, gid="b")
    assert rejected(body(shape), good) == "a_shape"
    assert rejected(good, body(shape)) == "b_shape"


@pytest.mark.parametrize(
    ("z0", "z1"),
    [
        (0, 0),
        (3000, 0),
        *((x, 10) for x in BAD_NUMBERS),
        *((0, x) for x in BAD_NUMBERS),
    ],
)
def test_contact_rejects_levels(z0, z1):
    assert rejected(body(PLATE, z0, z1), body(PLATE, gid="b")) == "a_z"


def test_contact_rejects_identity():
    good = body(PLATE, gid="b")
    assert rejected(body(PLATE, gid=" "), good) == "a_gid"
    assert rejected(body(PLATE, kind=None), good) == "a_kind"
    assert rejected(None, good) == "a_body"
    assert rejected({"gid": "a", "kind": "wall"}, good) == "a_shape"
    assert rejected(good, good) == "same_gid"
