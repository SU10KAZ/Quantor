"""Синтетические проверки геометрии, без файлов заказчика."""

import pytest
from app.services.model_ifc import ModelSolid
from kr_review_profiles import prepare, remove_repeat
from shapely import box


def outline(x, y, w=1000, h=1000):
    return [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]


def test_repeated_strip_keeps_union_and_hole():
    s = ModelSolid(
        "test", "floor_slab", outline(800, 0), 0, 300, [outline(1300, 300, 200, 200)]
    )
    s, shape = prepare(s, "a")
    owner = box(0, 0, 1000, 1000)
    out, rest = remove_repeat(s, shape, owner, 0.2, "1")
    assert shape.union(owner).equals(rest.union(owner))
    assert rest.area == 760000 and rest.intersection(owner).area == 0
    assert len(out.holes) == 1 and out.key == s.key
    with pytest.raises(ValueError):
        remove_repeat(s, shape, owner, 0.19, "1")


def test_outside_or_subprecision_opening_requires_review():
    for hole in (outline(1500, 500, 4, 4), outline(100, 100, 0.5, 0.5)):
        with pytest.raises(ValueError):
            prepare(
                ModelSolid("test", "floor_slab", outline(0, 0), 0, 300, [hole]), "g"
            )


def test_self_touch_does_not_join_islands():
    ring = [
        (0, 0),
        (100, 0),
        (100, 100),
        (200, 100),
        (200, 200),
        (100, 200),
        (100, 100),
        (0, 100),
    ]
    s, shape = prepare(ModelSolid("a", "floor_slab", ring, 0, 300), "g")
    assert len(s.extra_profiles) == 1 and shape.area == 20000 and shape.is_valid
