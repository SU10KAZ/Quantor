"""Контроли соответствия штатной проекции и выходных граней."""

import json
from dataclasses import replace

import pytest
from app.services.cad_mask_site import Projection, visual
from outline_frame_transfer import XY, Part, _check, _frame, check_cap, contact_holds
from shapely import Polygon, box

A: XY = (0, 0)
B: XY = (4, 0)
C: XY = (4, 4)
D: XY = (0, 4)
PLATE = box(0, 0, 4, 4)


@pytest.mark.parametrize("rotation", [0, 90])
def test_translation_and_hole(rotation: int) -> None:
    projection = Projection((110, 75), 33.25, (-73.75, 1200))
    frame = _frame(projection, rotation)
    pt: Part = [[A, B, C, D, A], [(1, 1), (2, 1), (2, 2), (1, 2), (1, 1)]]
    target: Part = [
        [
            ((u * 33.25 - 73.75) / 1000, (1200 - v * 33.25) / 1000)
            for x, y in r
            for u, v in [visual(x, y, 110, 75, rotation)]
        ]
        for r in pt
    ]
    result = _check("view", "plate", frame, [pt], [target])
    assert result.result.payload and result.delta_m2 < 1e-14
    with pytest.raises(ValueError):
        _check("view", "plate", frame, [pt], [target[:1]])
    with pytest.raises(ValueError, match="preview_changed"):
        _check("view", "plate", frame, [pt], [[[(-x, y) for x, y in r] for r in target]])
    with pytest.raises(ValueError, match="composition"):
        _check("view", "plate", frame, [pt], [[target[0][:-1], target[1]]])


@pytest.mark.parametrize("k", [0, -1, float("nan"), float("inf")])
def test_unusable_projection(k: float) -> None:
    with pytest.raises(ValueError, match="scale_or_offset"):
        _frame(Projection((4, 4), k, (1, 2)), 0)


def test_unknown_rotation() -> None:
    with pytest.raises(ValueError, match="orientation"):
        _frame(Projection((4, 4), 35, (1, 2)), 180)


@pytest.mark.parametrize(
    "patch",
    [
        '{"mm_per_pt":true}',
        '{"mm_per_pt":null}',
        '{"mm_per_pt":"35"}',
        '{"offset_mm":[1,false]}',
        '{"offset_mm":[null,0]}',
        '{"offset_mm":null}',
        '{"size_pt":[true,100]}',
        '{"size_pt":["4",4]}',
        '{"size_pt":[4]}',
        '{"size_pt":null}',
        '{"size_pt":[0,1]}',
    ],
)
def test_untyped_projection(patch: str) -> None:
    frame = replace(Projection((4, 4), 35, (1, 2)), **json.loads(patch))
    with pytest.raises(ValueError, match=r"size|scale_or_offset"):
        _frame(frame, 90)


def test_boolean_rotation() -> None:
    with pytest.raises(ValueError, match="orientation"):
        _frame(Projection((4, 4), 35, (1, 2)), False)


@pytest.mark.parametrize("bad", ['["2", 0]', "[true,1]", "null", "[0, null]", "[1]"])
def test_untyped_point(bad: str) -> None:
    frame = _frame(Projection((4, 4), 35, (1, 2)), 0)
    pt: Part = [[A, B, C, D, A]]
    broken: Part = [[A, json.loads(bad), C, D, A]]
    with pytest.raises(ValueError, match="composition"):
        _check("a", "plate", frame, [broken], [pt])
    with pytest.raises(ValueError, match="composition"):
        _check("a", "plate", frame, [pt], [broken])


def test_contact_must_survive_consumer_coordinates() -> None:
    frame = _frame(Projection((10, 10), 1000, (0, 0)), 0)
    pt: Part = [[A, B, C, D, A]]
    m: Part = [[(x, -y) for x, y in pt[0]]]
    plate = _check("a", "plate", frame, [pt], [m])
    wall = _check("a", "wall", frame, [pt], [m])
    assert not contact_holds(plate, wall)
    assert contact_holds(plate, replace(wall, view="b")) == ("different_view",)
    shifted = [[(x + 1e-14, y) for x, y in m[0]]]
    moved = _check("a", "wall", frame, [pt], [shifted])
    assert contact_holds(plate, moved) == ("preview_relation_changed",)
    fake = box(10, 10, 14, 14)
    assert contact_holds(replace(plate, preview_m=fake), replace(wall, preview_m=fake)) == (
        "preview_changed",
    )
    forged = replace(wall, preview_m=fake, preview_wkb=fake.wkb)
    assert contact_holds(forged, forged) == ("preview_changed",)
    changed = replace(wall, preview_m=moved.preview_m)
    assert contact_holds(changed, changed) == ("preview_changed",)


def test_caps() -> None:
    assert check_cap(PLATE, [(A, B, C), (C, D, A)]) == (0, 0)
    assert check_cap(PLATE, [(C, B, A), (A, D, C)], upper=False) == (0, 0)
    with pytest.raises(ValueError, match="winding"):
        check_cap(PLATE, [(A, B, C), (A, D, C)])
    with pytest.raises(ValueError, match="triangle"):
        check_cap(PLATE, [(A, B, C), (A, D, D)])
    with pytest.raises(ValueError, match="coverage"):
        check_cap(PLATE, [(A, B, C), (A, B, D)])
    with pytest.raises(ValueError, match="cap_topology"):
        check_cap(Polygon(PLATE.exterior, [box(1, 1, 2, 2).exterior]), [(A, B, C), (C, D, A)])
    with pytest.raises(ValueError, match="cap_changed"):
        check_cap(PLATE, [(A, B, C)])


def test_cap_with_opening() -> None:
    e, f, g, h = (1.0, 1.0), (3.0, 1.0), (3.0, 3.0), (1.0, 3.0)
    plate = Polygon(PLATE.exterior, [[e, f, g, h]])
    faces = [(A, B, e), (B, f, e), (B, C, f), (C, g, f)]
    faces.extend([(C, D, g), (D, h, g), (D, A, h), (A, e, h)])
    assert check_cap(plate, faces) == (0, 0)
