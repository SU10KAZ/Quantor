"""Целостность разбиения понижения и геометрическая сумма без повторов."""

from types import SimpleNamespace

import pytest
from kr_ifc_audit_contacts import Prism
from kr_occupied import occupied
from kr_pair_check import clashes
from kr_step_review import _proposal, split
from kr_terminal_fit import seat_contact
from shapely import box


def test_partition_preserves_holes_and_islands():
    p = box(0, 0, 500, 700).difference(box(50, 50, 100, 100))
    step = box(150, 0, 200, 700)
    rest = split(p, step)
    assert rest.geom_type == "MultiPolygon"
    assert rest.union(step).equals(p)
    assert rest.intersection(step).area == 0
    for bad in (p, box(50, 50, 200, 200), box(-1, 0, 100, 120)):
        with pytest.raises(ValueError):
            split(p, bad)


def test_no_crossing_lower_body():
    p = box(0, 0, 200, 300)
    host = Prism(0, "volume", True, 100, 350, p, True)
    obstacle = Prism(1, "volume", False, -2000, 0, p, True)
    zone = SimpleNamespace(details={"top_mm": -250, "mm": 200})
    with pytest.raises(ValueError, match="lower_body_clash"):
        _proposal(None, zone, host, box(50, 50, 150, 150), [host, obstacle], [], {}, {})


def test_no_hole_under_support():
    p = box(0, 0, 1000, 1000)
    assert seat_contact(p, p)["support_share"] == 1
    with pytest.raises(ValueError, match="slab_hole"):
        seat_contact(p, p.difference(box(50, 50, 55, 55)))


def test_triple_overlap_counts_space_once():
    shape = box(0, 0, 1000, 1000)
    items = [
        (g, shape, z, z + 1000)
        for g, z in zip("abcd", (0, 200, 400, 1400), strict=True)
    ]
    overlaps = clashes(items)
    records = [{"gid": g, "z0": l, "z1": h, "volume": 1.0} for g, p, l, h in items]
    result = occupied(records, [shape] * 4, overlaps)
    assert sum(overlaps.values()) == pytest.approx(2.2)
    assert result["union_m3"] == pytest.approx(2.4)
    assert result["repeat_m3"] == pytest.approx(1.6)
    assert not result["pair_subtraction_safe"]


def test_separated_and_partial():
    p = box(0, 0, 1000, 1000)
    q = box(500, 500, 1500, 1500)
    rows = [
        {"gid": "a", "z0": -200, "z1": 800, "volume": 1},
        {"gid": "b", "z0": 300, "z1": 1300, "volume": 1},
    ]
    assert occupied(rows, [p, q], {("a", "b"): 0.125})["union_m3"] == pytest.approx(
        1.875
    )
    with pytest.raises(ValueError, match="inconsistent"):
        occupied(rows, [p, q], {("a", "b"): 0.25})


def test_intersections_do_not_resnap_slanted_edges():
    from shapely import Polygon, set_precision

    a = box(0, 0, 500, 700)
    b = Polygon([(490, 300), (520, 311), (450, 944)])
    shapes = [set_precision(set_precision(p, 0.001), 0) for p in (a, b)]
    records = [
        {"gid": str(i), "z0": 0, "z1": 1000, "volume": p.area / 1e6}
        for i, p in enumerate(shapes)
    ]
    hits = clashes([(str(i), p, 0, 1000) for i, p in enumerate(shapes)])
    assert occupied(records, shapes, hits)["union_m3"] == pytest.approx(
        a.union(b).area / 1e6, abs=1e-10
    )
