import kr_interstorey as module
import pytest
from kr_interstorey import seat_plate, section_depth, supports
from shapely import Polygon, box


def run(p, q):
    return supports("V", (0, 3000), {"a": p}, p, q)


def test_matching_profiles():
    p = box(0, 0, 500, 700)
    q = box(1, 0, 501, 700)
    (row,) = run(p, {"x": q})
    assert row["shape"].equals(q) and row["snap_mm"] == 1 and not row["accepted"]
    assert run(p, {"x": box(2, 0, 502, 700)})[0]["shape"].equals(p)
    assert not run(p, {"x": box(500, 0, 800, 400)})


def test_no_contact_no_base():
    p = box(0, 0, 500, 500)
    assert not supports("v", (0, 2), {"a": p}, box(600, 0, 900, 400), {"u": p})
    assert not run(p, {"x": box(100, 100, 150, 150)})


@pytest.mark.parametrize("p", [Polygon(), box(0, 0, 100, 500)])
def test_bad_profiles(p):
    with pytest.raises(ValueError):
        run(box(0, 0, 300, 500), {"a": p, "b": box(0, 0, 500, 600)})


def test_never_fill_void():
    outer = box(0, 0, 600, 800)
    p = outer.difference(box(5, 5, 6, 9))
    assert run(p, {"a": outer})[0]["shape"].equals(p)
    assert run(p, {"a": box(0, 0, 100, 800), "b": box(101, 0, 600, 800)})[0][
        "shape"
    ].equals(p)


def test_no_join_without_second_support():
    q = box(0, 0, 500, 1000)

    def span(p):
        return {"z0": 0, "z1": 1000, "shape": p}

    a = span(box(0, -100, 500, 100))
    b = span(box(0, 900, 500, 1100))
    slab = box(1, 0, 1000, 1000)
    for walls, full in [([a, b], True), ([a], False)]:
        result, net = seat_plate(slab, 100, 1000, walls, {"x": q})
        assert net.covers(box(0, 100, 500, 900)) == full
        assert all(w["shape"].intersection(net).area == 0 for w in result)
    assert not seat_plate(box(2, 0, 1000, 1000), 100, 1000, [a, b], {"x": q})[1].covers(
        box(0, 100, 500, 900)
    )


def test_stop_below_slab():
    p = box(100, 100, 200, 200)
    walls = run(p, {"x": p})
    adjusted, slab = seat_plate(box(0, 0, 300, 300), 200, 3000, walls, {"x": p})
    assert adjusted[0]["z1"] == 2800 and slab.area == 90000 and walls[0]["z1"] == 3000
    with pytest.raises(ValueError):
        seat_plate(slab, 200, 3100, walls, {})


def test_independent_sections(monkeypatch):
    def cut(n, g):
        return (n, {}, [], {"grid": g}, 1, [], [])

    monkeypatch.setattr(module, "measure", lambda *a: [True])
    x = cut(1, "x")
    y = cut(2, "y")
    assert section_depth([], 200, [100], [x, y])["mm"] == 100
    assert not section_depth([], 200, [100, 110], [x, y])
    assert not section_depth([], 200, [100], [x, cut(1, "y")])
    assert not section_depth([], 200, [100], [x, cut(2, "x")])
