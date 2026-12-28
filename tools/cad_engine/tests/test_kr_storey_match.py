import pytest
from kr_interstorey import supports
from kr_storey_match import match
from shapely import MultiPolygon, Polygon, box

BASE = box(-1000, -1000, 6000, 6000)
P = box(0, 0, 500, 700)


def one(lower, shape, footing=BASE):
    return match(lower, {"x": shape}, footing)["x"]


def refused(row, code):
    return row["code"] == code and row["ids"] == [] and not row["full"]


def test_same_profile():
    assert one({"a": P}, P) == {
        "ids": ["a"],
        "coverage": 1.0,
        "code": "full",
        "accepted": False,
        "full": True,
    }


def test_changed_partition():
    lower = {"b": box(0, 2000, 300, 5000), "a": box(0, 0, 300, 2000)}
    upper = {"x": box(0, 0, 300, 3500), "y": box(0, 3500, 300, 5000)}
    rows = match(lower, upper, BASE)
    assert rows["x"]["ids"] == ["a", "b"] and rows["y"]["ids"] == ["b"]
    assert all(r["full"] and not r["accepted"] for r in rows.values())
    chosen = {i: lower[i] for r in rows.values() for i in r["ids"]}
    spans = supports("v", (0, 3300), chosen, BASE, upper)
    assert len(spans) == 2


@pytest.mark.parametrize("shift, code", [(1, "rounding"), (2, "partial")])
def test_rounding_is_not_full(shift, code):
    row = one({"a": P}, box(shift, 0, 500 + shift, 700))
    assert row["ids"] == ["a"] and row["code"] == code and not row["full"]
    assert row["coverage"] == pytest.approx(1 - shift / 500)


def test_gap_between_supports():
    lower = {"a": box(0, 0, 300, 2000), "b": box(0, 3000, 300, 5000)}
    row = one(lower, box(0, 0, 300, 5000))
    assert row["ids"] == ["a", "b"] and row["code"] == "partial"
    assert row["coverage"] == pytest.approx(0.8) and not row["full"]


def test_footing_opening():
    p = box(0, 0, 500, 500)
    hole = BASE.difference(box(100, 100, 200, 200))
    assert refused(one({"a": p}, p, hole), "opening")
    # Опора рядом с проёмом, но верхняя вертикаль выходит на него.
    assert refused(one({"a": box(0, 0, 500, 100)}, p, hole), "opening")


def test_opening_edge_rounding():
    footing = BASE.difference(box(499, 100, 900, 600))
    row = one({"a": P}, P, footing)
    assert row["ids"] == ["a"] and row["code"] == "rounding" and not row["full"]


def test_void_does_not_depend_on_partition():
    walls = {
        "s": box(0, 0, 1000, 200),
        "n": box(0, 800, 1000, 1000),
        "w": box(0, 200, 200, 800),
        "e": box(800, 200, 1000, 800),
    }
    core = box(200, 200, 800, 800)
    outer = box(0, 0, 1000, 1000)
    assert refused(one(walls, outer), "opening")
    assert refused(one({"ring": outer.difference(core)}, outer), "opening")
    row = one({**walls, "c": core}, outer)
    assert row["full"] and row["ids"] == ["c", "e", "n", "s", "w"]


def test_overlap_is_local():
    far = box(3000, 0, 3500, 500)
    lower = {"a": P, "b": box(400, 0, 900, 700), "c": far}
    rows = match(lower, {"x": P, "y": far}, BASE)
    assert refused(rows["x"], "overlap") and rows["y"]["full"]
    rows = match({"a": P}, {"x": P, "y": box(400, 0, 900, 700)}, BASE)
    assert all(refused(r, "overlap") for r in rows.values())


@pytest.mark.parametrize(
    "p, code",
    [
        (box(0, 0, 500, 140), "weak_contact"),
        (box(499, 0, 999, 700), "weak_contact"),
        (box(500, 0, 999, 700), "no_contact"),
        (box(2000, 0, 2500, 700), "no_contact"),
    ],
)
def test_small_contact(p, code):
    assert refused(one({"a": p}, P), code)


def test_neighbour_strip_is_not_support():
    lower = {"a": box(0, 0, 499, 700), "b": box(499, 0, 999, 700)}
    row = one(lower, P)
    assert row["ids"] == ["a"] and not row["full"]


def test_path_to_footing():
    p = box(0, 0, 500, 500)
    assert refused(one({"a": p}, p, box(0, 0, 100, 500)), "weak_base")
    # Верхняя стоит полностью, но нижняя частично свисает с плиты.
    row = one({"a": p}, box(0, 0, 300, 500), box(0, 0, 400, 500))
    assert row["ids"] == ["a"] and row["code"] == "base_partial"
    assert row["coverage"] == pytest.approx(1) and not row["full"]


def test_straddling_two_supports():
    lower = {"a": box(0, 0, 500, 500), "b": box(700, 0, 1200, 500)}
    assert refused(one(lower, box(300, 0, 900, 500)), "ambiguous")


def test_every_part_needs_support():
    a = box(0, 0, 500, 500)
    b = box(1000, 0, 1100, 100)
    pair = MultiPolygon([a, b])
    assert refused(one({"a": a}, pair), "weak_contact")
    assert refused(one({"a": pair}, a, box(0, 0, 900, 900)), "weak_base")
    assert one({"a": a, "b": b}, pair)["full"]


def test_empty_plans():
    assert match({"a": P}, {}, BASE) == {}
    assert refused(one({}, P), "no_contact")


@pytest.mark.parametrize(
    "p", [Polygon(), Polygon([(0, 0), (500, 500), (500, 0), (0, 500)])]
)
def test_invalid_profiles(p):
    for args in [({"a": p}, P, BASE), ({"a": P}, p, BASE), ({"a": P}, P, p)]:
        with pytest.raises(ValueError, match="invalid_profile"):
            one(*args)
