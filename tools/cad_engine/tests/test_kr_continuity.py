"""Регрессии на границах планов, заливок и прямых призм."""

from types import SimpleNamespace

import pytest
from kr_continuity import match, outline
from kr_pair_check import clashes
from shapely import MultiPolygon, Polygon, box


def test_clipped_rings():
    path = {
        "items": [("re", (0, 0, 20, 20)), ("re", (1, 1, 6, 6)), ("re", (30, 1, 40, 2))],
        "even_odd": True,
    }
    assert outline(path).area == 385
    with pytest.raises(ValueError):
        outline(dict(path, even_odd=False))
    with pytest.raises(ValueError):
        outline({"items": [("l", (0, 0), (1, 0)), ("l", (1, 0), (1, 1))]})


def test_continuation():
    q = box(0, 0, 400, 400)
    upper = SimpleNamespace(kind="vertical", z_bottom=900, key="next")
    candidates = [(upper, box(1, 1, 401, 401))]

    barrier = box(500, 500, 700, 700)

    def run(base=q, shield=barrier, above=candidates, existing=()):
        return match(q, 100, 900, "vertical", base, shield, above, existing)

    assert run()["next"] == "next"
    for kw, code in [
        ({"above": candidates * 2}, "ambiguous_continuation"),
        ({"above": [(upper, box(6, 0, 406, 400))]}, "profile_mismatch"),
        ({"shield": box(399, 0, 401, 100)}, "possible_technical_plate"),
        ({"base": box(0, 0, 398, 400)}, "base_incomplete"),
        ({"existing": [(SimpleNamespace(z_bottom=120, z_top=121), q)]}, "body_clash"),
    ]:
        with pytest.raises(ValueError, match=code):
            run(**kw)


def test_positive_volume_only():
    frame = box(0, 0, 50, 50).difference(box(5, 5, 45, 45))
    cases = [
        ("x", frame, 0, 400),
        ("b", box(5, 5, 45, 45), 1, 3),
        ("a", frame, 400, 800),
        ("y", MultiPolygon([box(0, 0, 1, 1), box(49, 49, 50, 50)]), -10, 800),
    ]
    assert clashes(reversed(cases)) == {("a", "y"): 8e-7, ("x", "y"): 8e-7}
    for bad in (
        cases[0],
        ("z", Polygon(), 1, 2),
        ("z", frame, 1, 1),
        (" ", frame, 1, 2),
        ("z", frame, False, 2),
    ):
        with pytest.raises(ValueError):
            clashes([cases[0], bad])
