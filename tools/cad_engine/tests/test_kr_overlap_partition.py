"""Разделение пересечений на части. Все тела синтетические, размеры в мм."""

from itertools import combinations, pairwise
from math import fsum
from random import Random

import kr_overlap_partition
import pytest
from kr_overlap_partition import partition
from shapely import MultiPolygon, Point, Polygon, box, intersection_all, union_all
from shapely.affinity import rotate


def row(gid, z0, z1, kind="wall"):
    return {"gid": gid, "kind": kind, "z0": z0, "z1": z1}


def exact_union(rows, shapes):
    """Независимый расчёт: включения и исключения по всем наборам тел."""
    terms = []
    for size in range(1, len(rows) + 1):
        for chosen in combinations(rows, size):
            height = min(r["z1"] for r in chosen) - max(r["z0"] for r in chosen)
            if height > 0:
                area = intersection_all([shapes[r["gid"]] for r in chosen]).area
                terms.append((-1) ** (size + 1) * area * height)
    return fsum(terms)


def check(rows, shapes, area=1e-2):
    """Части не пересекаются, каждое тело восстанавливается из своих частей на каждой высоте."""
    result = partition(rows, shapes)
    assert result["accepted"] is False
    assert result["code"] in {"partitioned", "no_overlap"}
    parts = result["parts"]
    for a, b in combinations(parts, 2):
        if max(a["z0"], b["z0"]) < min(a["z1"], b["z1"]):
            assert a["shape"].intersection(b["shape"]).area <= area
    levels = sorted({r[key] for r in rows for key in ("z0", "z1")})
    for low, high in pairwise(levels):
        middle = (low + high) / 2
        for r in rows:
            pieces = [
                p["shape"]
                for p in parts
                if r["gid"] in p["gids"] and p["z0"] < middle < p["z1"]
            ]
            if r["z0"] < middle < r["z1"]:
                delta = union_all(pieces).symmetric_difference(shapes[r["gid"]])
                assert delta.area <= area
            else:
                assert not pieces
    volume = area * (levels[-1] - levels[0])
    assert result["union_mm3"] == pytest.approx(
        exact_union(rows, shapes), rel=1e-9, abs=volume
    )
    assert result["gross_mm3"] == pytest.approx(
        result["union_mm3"] + result["excess_mm3"], rel=1e-9, abs=volume
    )
    return result


def by_owner(result):
    return {
        (tuple(p["gids"]), p["z0"], p["z1"]): p["shape"].area for p in result["parts"]
    }


def test_partial_overlap_in_plan_and_height():
    rows = [row("A", 0, 100), row("B", 50, 150, "slab")]
    shapes = {"A": box(0, 0, 100, 100), "B": box(50, 0, 150, 100)}
    result = check(rows, shapes)
    assert result["code"] == "partitioned"
    assert result["gross_mm3"] == pytest.approx(2_000_000)
    assert result["union_mm3"] == pytest.approx(1_750_000)
    assert result["excess_mm3"] == pytest.approx(250_000)
    assert by_owner(result) == pytest.approx(
        {
            (("A",), 0, 50): 10_000,
            (("A",), 50, 100): 5_000,
            (("A", "B"), 50, 100): 5_000,
            (("B",), 50, 100): 5_000,
            (("B",), 100, 150): 10_000,
        }
    )


def test_triple_overlap_keeps_all_owners():
    rows = [row(gid, 0, 10) for gid in "ABC"]
    shapes = {
        "A": box(0, 0, 100, 100),
        "B": box(50, 0, 150, 100),
        "C": box(0, 50, 150, 150),
    }
    result = check(rows, shapes)
    areas = {gids: area for (gids, _, _), area in by_owner(result).items()}
    assert areas[("A", "B", "C")] == pytest.approx(2_500)
    assert (
        areas[("A", "B")]
        == areas[("A", "C")]
        == areas[("B", "C")]
        == pytest.approx(2_500)
    )
    assert result["union_mm3"] == pytest.approx(225_000)
    assert result["excess_mm3"] == pytest.approx(125_000)


def test_identical_bodies_give_one_part():
    shape = box(0, 0, 100, 50)
    rows = [row(gid, 0, 10) for gid in "ABC"]
    result = check(rows, dict.fromkeys("ABC", shape))
    assert [p["gids"] for p in result["parts"]] == [["A", "B", "C"]]
    assert result["excess_mm3"] == pytest.approx(100_000)


def test_body_inside_another_leaves_a_hole():
    rows = [row("A", 0, 10), row("B", 0, 10)]
    result = check(rows, {"A": box(0, 0, 100, 100), "B": box(40, 40, 60, 60)})
    assert by_owner(result) == pytest.approx(
        {(("A",), 0, 10): 9_600, (("A", "B"), 0, 10): 400}
    )
    outer = next(p["shape"] for p in result["parts"] if p["gids"] == ["A"])
    assert len(outer.interiors) == 1


def test_source_hole_stays_empty():
    ring = box(0, 0, 100, 100) - box(30, 30, 70, 70)
    rows = [row("A", 0, 10), row("B", 0, 10)]
    result = check(rows, {"A": ring, "B": box(0, 0, 20, 100)})
    assert result["union_mm3"] == pytest.approx(84_000)
    assert not any(p["shape"].covers(Point(50, 50)) for p in result["parts"])


def test_hole_covered_by_another_body():
    ring = box(0, 0, 100, 100) - box(30, 30, 70, 70)
    rows = [row("A", 0, 10), row("B", 0, 10)]
    result = check(rows, {"A": ring, "B": box(20, 20, 80, 80)})
    assert by_owner(result) == pytest.approx(
        {
            (("A",), 0, 10): 6_400,
            (("A", "B"), 0, 10): 2_000,
            (("B",), 0, 10): 1_600,
        }
    )


@pytest.mark.parametrize(
    ("shape", "z0", "z1"),
    [
        (box(100, 0, 200, 100), 0, 10),  # грань
        (box(100, 100, 200, 200), 0, 10),  # угол
        (box(0, 0, 100, 100), 10, 20),  # тело сверху
        (box(300, 0, 400, 100), 0, 10),  # отдельно
    ],
)
def test_touching_is_not_overlap(shape, z0, z1):
    source = box(0, 0, 100, 100)
    result = check([row("A", 0, 10), row("B", z0, z1)], {"A": source, "B": shape})
    assert result["code"] == "no_overlap"
    assert result["excess_mm3"] == 0
    assert [p["gids"] for p in result["parts"]] == [["A"], ["B"]]
    assert result["parts"][0]["shape"].equals(source)
    assert result["parts"][1]["shape"].equals(shape)


def test_plug_in_hole_is_contact():
    plug = box(30, 30, 70, 70)
    rows = [row("A", 0, 10), row("B", 0, 10)]
    result = check(rows, {"A": box(0, 0, 100, 100) - plug, "B": plug})
    assert result["code"] == "no_overlap"
    assert result["union_mm3"] == pytest.approx(100_000)


def test_negative_levels():
    rows = [row("A", -300, -100), row("B", -200, 50)]
    shapes = {"A": box(-100, -100, 0, 0), "B": box(-50, -100, 50, 0)}
    result = check(rows, shapes)
    assert result["excess_mm3"] == pytest.approx(500_000)
    assert (("A", "B"), -200, -100) in by_owner(result)


def test_multipolygon_owner():
    pair = MultiPolygon([box(0, 0, 10, 100), box(50, 0, 60, 100)])
    rows = [row("A", 0, 10), row("B", 0, 10)]
    result = check(rows, {"A": pair, "B": box(0, 40, 60, 60)})
    shared = next(p["shape"] for p in result["parts"] if p["gids"] == ["A", "B"])
    assert isinstance(shared, MultiPolygon)
    assert shared.area == pytest.approx(400)


def test_foreign_level_does_not_cut_a_part():
    rows = [row("A", 0, 100), row("B", 0, 100), row("C", 40, 60), row("D", 30, 70)]
    shapes = {
        "A": box(0, 0, 100, 100),
        "B": box(50, 0, 150, 100),
        "C": box(0, 0, 20, 20),
        "D": box(500, 0, 600, 100),
    }
    owners = by_owner(check(rows, shapes))
    assert owners[(("A", "B"), 0, 100)] == pytest.approx(5_000)
    assert owners[(("B",), 0, 100)] == pytest.approx(5_000)
    assert owners[(("D",), 30, 70)] == pytest.approx(10_000)


def test_gap_in_height_is_not_bridged():
    rows = [row("A", 0, 10), row("B", 20, 30)]
    shapes = dict.fromkeys("AB", box(0, 0, 10, 10))
    assert sorted(by_owner(check(rows, shapes))) == [(("A",), 0, 10), (("B",), 20, 30)]


@pytest.mark.parametrize("seed", range(12))
def test_skewed_bodies_far_from_origin(seed):
    random = Random(seed)
    rows, shapes = [], {}
    for gid in "ABCDE":
        x, y = 4e6 + random.uniform(0, 1500), -3e6 + random.uniform(0, 1500)
        body = box(x, y, x + random.uniform(200, 2000), y + random.uniform(200, 2000))
        shapes[gid] = rotate(body, random.uniform(0, 90))
        z0 = random.randrange(-3000, 3000)
        rows.append(row(gid, z0, z0 + random.randrange(500, 4000)))
    check(rows, shapes, area=0.1)


def test_almost_equal_edges_keep_volume():
    rows = [row("A", 0, 1000), row("B", 0, 1000)]
    shapes = {"A": box(0, 0, 100, 100), "B": box(100 - 1e-9, 0, 200, 100)}
    result = check(rows, shapes)
    assert result["union_mm3"] == pytest.approx(20_000_000)
    assert 0 <= result["excess_mm3"] < 1


def test_order_and_input_are_kept():
    rows = [row("B", 50, 150), row("A", 0, 100)]
    shapes = {"A": box(0, 0, 100, 100), "B": box(50, 0, 150, 100)}
    before = [dict(r) for r in rows], {gid: shape.wkb for gid, shape in shapes.items()}
    first, second = partition(rows, shapes), partition(rows[::-1], shapes)
    assert by_owner(first) == by_owner(second)
    assert (rows, {gid: shape.wkb for gid, shape in shapes.items()}) == before


BOX = box(0, 0, 10, 10)


@pytest.mark.parametrize(
    ("rows", "shapes", "code"),
    [
        ([], {}, "empty_rows"),
        ([None], {}, "invalid_row"),
        ([row("", 0, 1)], {"": BOX}, "invalid_row"),
        ([row("A", 0, 1, kind=None)], {"A": BOX}, "invalid_row"),
        ([row("A", 1, 1)], {"A": BOX}, "invalid_height"),
        ([row("A", 2, 1)], {"A": BOX}, "invalid_height"),
        ([row("A", 0.5, 1)], {"A": BOX}, "invalid_height"),
        ([row("A", False, 1)], {"A": BOX}, "invalid_height"),
        ([row("A", 0, 1), row("A", 1, 2)], {"A": BOX}, "duplicate_gid"),
        ([row("A", 0, 1)], {}, "missing_shape"),
        ([row("A", 0, 1)], {"A": None}, "invalid_shape"),
        ([row("A", 0, 1)], {"A": Polygon()}, "invalid_shape"),
        ([row("A", 0, 1)], {"A": BOX.boundary}, "invalid_shape"),
        (
            [row("A", 0, 1)],
            {"A": Polygon([(0, 0), (10, 10), (10, 0), (0, 10)])},
            "invalid_shape",
        ),
    ],
)
def test_bad_input_is_refused(rows, shapes, code):
    assert partition(rows, shapes) == {
        "accepted": False,
        "code": code,
        "gross_mm3": None,
        "union_mm3": None,
        "excess_mm3": None,
        "parts": [],
    }


def test_lost_area_is_refused(monkeypatch):
    original = kr_overlap_partition._cells
    monkeypatch.setattr(
        kr_overlap_partition,
        "_cells",
        lambda slab: dict(list(original(slab).items())[1:]),
    )
    rows = [row("A", 0, 10), row("B", 0, 10)]
    result = partition(rows, {"A": BOX, "B": box(5, 0, 15, 10)})
    assert result["code"] == "partition_mismatch"
    assert result["parts"] == []
