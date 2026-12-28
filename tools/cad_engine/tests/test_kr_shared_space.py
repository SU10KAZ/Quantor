"""Объёмы участков с точным составом тел и сверка с объединением по слоям."""

from math import fsum

import pytest
from kr_occupied import occupied
from kr_pair_check import Item, clashes
from kr_shared_space import Split, split
from shapely import MultiPolygon, Point, Polygon, box, get_precision, set_precision


def _check(items: list[Item]) -> Split:
    rows: list[dict[str, object]] = [
        {"gid": g, "z0": lo, "z1": hi, "volume": p.area * (hi - lo) / 1e9}
        for g, p, lo, hi in items
    ]
    profiles = {g: p for g, p, _, _ in items}
    original = [dict(r) for r in rows]
    result = split(rows, profiles)
    assert rows == original
    assert profiles == {g: p for g, p, _, _ in items}
    assert result["accepted"] is False
    unique, shared = result["unique_m3"], result["shared"]
    assert unique.keys() == profiles.keys()
    assert all(v >= 0 for v in unique.values())
    keys = [tuple(part["gids"]) for part in shared]
    assert keys == sorted(set(keys))
    assert all(len(k) >= 2 and list(k) == sorted(set(k)) for k in keys)
    assert all(part["volume_m3"] > 0 for part in shared)
    for g, p, lo, hi in items:
        common = fsum(s["volume_m3"] for s in shared if g in s["gids"])
        assert unique[g] + common == pytest.approx(p.area * (hi - lo) / 1e9, abs=1e-11)

    expected = occupied(rows, list(profiles.values()), clashes(items))
    union = fsum(unique.values()) + fsum(s["volume_m3"] for s in shared)
    repeat = fsum((len(s["gids"]) - 1) * s["volume_m3"] for s in shared)
    assert result["union_m3"] == pytest.approx(union, abs=1e-11)
    assert union == pytest.approx(expected["union_m3"], abs=1e-11)
    assert repeat == pytest.approx(expected["repeat_m3"], abs=1e-11)
    return result


def test_exact_members_across_steps_and_plan() -> None:
    items: list[Item] = [
        ("c", box(500, 0, 2500, 1000), 0, 500),
        ("a", box(0, 0, 2000, 1000), -500, 1000),
        ("b", box(1000, 0, 3000, 1000), -500, 1000),
    ]
    result = _check(items)
    assert result == _check(items[::-1])
    assert result["unique_m3"] == {"a": 1.25, "b": 1.25, "c": 0}
    assert result["shared"] == [
        {"gids": ["a", "b"], "volume_m3": 1.0},
        {"gids": ["a", "b", "c"], "volume_m3": 0.5},
        {"gids": ["a", "c"], "volume_m3": 0.25},
        {"gids": ["b", "c"], "volume_m3": 0.25},
    ]


def test_coincident_bodies_have_no_owner() -> None:
    p = box(0, 0, 1000, 1000)
    result = _check([(g, p, 0, 1000) for g in "dcba"])
    assert result["unique_m3"] == dict.fromkeys("abcd", 0.0)
    assert result["shared"] == [{"gids": list("abcd"), "volume_m3": 1.0}]


def test_hole_islands_and_contacts() -> None:
    hole = box(1000, 1000, 2000, 2000)
    ring = box(0, 0, 3000, 3000).difference(hole)
    islands = MultiPolygon([box(0, 0, 1000, 1000), box(2000, 2000, 3000, 3000)])
    result = _check(
        [
            ("a", ring, 0, 1000),
            ("b", islands, 0, 1000),
            ("inside", hole, 0, 1000),
            ("above", ring, 1000, 2000),
            ("side", box(3000, 0, 4000, 1000), 0, 1000),
            ("corner", box(-1000, -1000, 0, 0), 0, 1000),
        ]
    )
    assert result["shared"] == [{"gids": ["a", "b"], "volume_m3": 2.0}]
    assert result["unique_m3"]["a"] == 6
    assert result["unique_m3"]["inside"] == 1


def test_sloping_edge_and_small_positive_overlap() -> None:
    p = box(0, 0, 1000, 1000)
    triangle = Polygon([(999.99, 0), (1010, 400), (1200, 0)])
    result = _check([("a", p, 0, 1000), ("b", triangle, 999, 2000)])
    assert 0 < result["shared"][0]["volume_m3"] < 1e-7


def test_fractional_levels_and_intersection_off_grid() -> None:
    shapes = {
        "a": set_precision(box(0, 0, 1000, 1000), 1),
        "b": set_precision(Polygon([(999, 0), (1010, 2), (1200, 0)]), 1),
    }
    rows: list[dict[str, object]] = [
        {"gid": "a", "z0": -0.25, "z1": 999.75, "volume": 1},
        {"gid": "b", "z0": 999.5, "z1": 1999.5, "volume": 201 / 1e6},
    ]
    result = split(rows, shapes)
    assert result["shared"] == [
        {"gids": ["a", "b"], "volume_m3": pytest.approx(0.25 / 11e9, abs=1e-20)}
    ]
    assert all(get_precision(p) == 1 for p in shapes.values())


def test_sparse_group_at_limit() -> None:
    p = box(0, 0, 1000, 1000)
    items: list[Item] = [(str(i), p, i * 1000, i * 1000 + 1000) for i in range(4999)]
    items.append(("extra", p, -500, 500))
    result = _check(items)
    assert result["shared"] == [{"gids": ["0", "extra"], "volume_m3": 0.5}]


@pytest.mark.parametrize(
    "change",
    [
        {"gid": " "},
        {"gid": 1},
        {"z0": True},
        {"z0": float("nan")},
        {"z1": float("inf")},
        {"z1": 0},
        {"z1": -1},
        {"volume": "1"},
        {"volume": float("nan")},
        {"volume": 0},
        {"volume": 2},
    ],
)
def test_bad_record(change: dict[str, object]) -> None:
    row: dict[str, object] = {"gid": "a", "z0": 0, "z1": 1000, "volume": 1.0}
    with pytest.raises(ValueError):
        split([row | change], {"a": box(0, 0, 1000, 1000)})


def test_bad_profiles_and_registry() -> None:
    row: dict[str, object] = {"gid": "a", "z0": 0, "z1": 1000, "volume": 1.0}
    p = box(0, 0, 1000, 1000)
    crossed = Polygon([(0, 0), (2, 2), (2, 0), (0, 2)])
    for shapes in (
        {},
        {"a": p, "b": p},
        {"a": Point()},
        {"a": Polygon()},
        {"a": crossed},
    ):
        with pytest.raises(ValueError):
            split([row], shapes)
    with pytest.raises(ValueError):
        split([row, row], {"a": p})
    with pytest.raises(ValueError):
        split([{}], {"a": p})
