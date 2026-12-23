"""Analytical controls independent of the private sample."""

from collections import Counter
from dataclasses import replace
from math import nan
from typing import cast

import pytest
from outline_quantity_audit import (
    Balance,
    Body,
    Expected,
    ExpectedPart,
    Key,
    Part,
    reconcile,
    same_shape,
)
from outline_quantity_audit_08 import (
    Details,
    Element,
    Floor,
    Local,
    Page,
    Preview,
    Scale,
    Vertical,
    consistent_layout,
    inspect_page,
    inverse_error,
    preview_check,
    projection,
)
from shapely import MultiPolygon, Polygon, box

HOLE = Part("opening", "hole", box(1, 1, 3, 3))
NOTCH = Part("recess", "notch", box(9, 0, 10, 2))
PAD = Part("pad", "thickening", box(4, 1, 7, 3), 0.375)
SLAB = Body(
    ("A", 1, "deck"),
    "sheet:1.1",
    "pub",
    "KR",
    "slab",
    box(0, 0, 10, 8),
    (HOLE, NOTCH, PAD),
    (0, 0.25),
    True,
)
WALL = Body(
    ("A", 1, "wall"),
    "sheet:2.1",
    "pub",
    "KR",
    "vertical",
    box(0, 0, 4, 0.25),
    (),
    (0.25, 3),
    True,
)
MANIFEST: dict[Key, Expected] = {
    ("A", 1, "deck"): Expected(
        "sheet:1.1",
        "slab",
        (
            ExpectedPart("recess", "notch", box(9, 0, 10, 2), None, -0.5),
            ExpectedPart("pad", "thickening", box(4, 1, 7, 3), 0.375, 0.75),
            ExpectedPart("opening", "hole", box(1, 1, 3, 3), None, -1),
        ),
        (0, 0.25),
        box(0, 0, 10, 8),
        20,
    ),
    ("A", 1, "wall"): Expected("sheet:2.1", "vertical", (), (0.25, 3), box(0, 0, 4, 0.25), 2.75),
}


@pytest.mark.parametrize(
    "bad",
    [
        ("A", True, "deck"),
        ("A", False, "deck"),
        ("A", 1.0, "deck"),
        ("A", "1", "deck"),
        ("A", 1),
        ("A", 1, "deck", "extra"),
        "A1d",
        ("", 1, "deck"),
        (7, 1, "deck"),
        ("A", 1, " "),
        ("A", 1, 7),
    ],
)
def test_invalid_key_on_either_side(bad: object) -> None:
    key = cast(Key, bad)
    inventory = {key: MANIFEST[SLAB.key], WALL.key: MANIFEST[WALL.key]}
    for result in (
        reconcile([SLAB, WALL], inventory, "pub"),
        reconcile([replace(SLAB, key=key), WALL], MANIFEST, "pub"),
    ):
        assert result.reason == "scope"
        assert result.building is None and not result.floors and not result.bodies


@pytest.mark.parametrize("number", [-1, 0, 1])
def test_integer_floor_key(number: int) -> None:
    slab = replace(SLAB, key=("A", number, "deck"))
    wall = replace(WALL, key=("A", number, "wall"))
    inventory = {slab.key: MANIFEST[SLAB.key], wall.key: MANIFEST[WALL.key]}
    result = reconcile([slab, wall], inventory, "pub")
    assert result.reason is None
    assert result.building == result.floors["A", number] == Balance(22.75, 1.5, 0.75, 22)


def test_two_floors_independent_of_order() -> None:
    upper = replace(SLAB, key=("A", 2, "deck"), z=(3, 3.25), parts=(PAD, NOTCH, HOLE))
    inventory = {**MANIFEST, upper.key: replace(MANIFEST[SLAB.key], interval=(3, 3.25))}
    result = reconcile([WALL, upper, SLAB], inventory, "pub")
    assert result == reconcile([SLAB, upper, WALL], inventory, "pub")
    assert result.bodies[SLAB.key] == Balance(20, 1.5, 0.75, 19.25)
    assert result.bodies[WALL.key] == Balance(2.75, 0, 0, 2.75)
    assert result.floors[("A", 1)] == Balance(22.75, 1.5, 0.75, 22)
    assert result.building == Balance(42.75, 3, 1.5, 41.25)
    assert reconcile([SLAB, WALL], inventory, "pub").building is None
    wrong = replace(upper, z=(6, 6.25))
    assert reconcile([SLAB, WALL, wrong], inventory, "pub").reason == "wrong_instance_z"


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (replace(SLAB, gross=None), "missing_or_non_gross_boundary"),
        (replace(SLAB, scale_checked=False), "scale"),
        (replace(SLAB, z=None), "unknown_z"),
        (replace(SLAB, parts=None), "composition"),
        (replace(SLAB, parts=(PAD, HOLE)), "inventory"),
        (replace(SLAB, source="other"), "source"),
        (replace(SLAB, publication="other"), "mixed_sources"),
        (replace(SLAB, discipline="AR"), "mixed_sources"),
        (replace(SLAB, parts=(HOLE, NOTCH, replace(PAD, thickness=nan))), "unknown_part_or_depth"),
        (
            replace(SLAB, parts=(HOLE, NOTCH, replace(PAD, footprint=HOLE.footprint))),
            "part_reference",
        ),
        (
            replace(SLAB, parts=(HOLE, replace(NOTCH, footprint=box(5, 5, 6, 6)), PAD)),
            "part_reference",
        ),
        (
            replace(SLAB, parts=(HOLE, replace(NOTCH, footprint=box(9, 0, 11, 1)), PAD)),
            "part_reference",
        ),
        (replace(SLAB, parts=(HOLE, NOTCH, replace(PAD, thickness=3))), "part_reference"),
        (replace(SLAB, gross=box(0, 0, 20, 8)), "gross_reference"),
        (
            replace(SLAB, parts=(HOLE, replace(NOTCH, footprint=box(9, 5, 10, 7)), PAD)),
            "part_reference",
        ),
        (
            replace(SLAB, gross=Polygon(box(0, 0, 10, 8).exterior, [box(1, 1, 3, 3).exterior])),
            "missing_or_non_gross_boundary",
        ),
    ],
)
def test_fail_closed(change: Body, reason: str) -> None:
    result = reconcile([change, WALL], MANIFEST, "pub")
    assert result.reason == reason
    assert result.building is None and not result.floors


@pytest.mark.parametrize(
    "other",
    [
        box(0, 0, 4, 0.25),
        Polygon([(4, 0), (2, 0), (0, 0), (0, 0.25), (4, 0.25)]),
        box(3, 0, 5, 1),
    ],
)
def test_alias_and_zone_overlap(other: Polygon) -> None:
    clone = replace(WALL, key=("A", 1, "alias"), gross=other)
    inventory = {**MANIFEST, clone.key: MANIFEST[WALL.key]}
    result = reconcile([clone, WALL, SLAB], inventory, "pub")
    assert result.building is None and result.reason in {"physical_collision", "gross_reference"}
    assert reconcile([WALL, SLAB, WALL], MANIFEST, "pub").building is None


def test_adjacent_zones_and_underside() -> None:
    adjacent = replace(WALL, key=("A", 1, "next"), gross=box(4, 0, 8, 0.25))
    inventory = {**MANIFEST, adjacent.key: replace(MANIFEST[WALL.key], gross=box(4, 0, 8, 0.25))}
    assert reconcile([WALL, SLAB, adjacent], inventory, "pub").building == Balance(
        25.5, 1.5, 0.75, 24.75
    )
    below = replace(WALL, z=(-1, 0), gross=box(4, 1, 5, 2))
    inventory = {
        **MANIFEST,
        WALL.key: replace(MANIFEST[WALL.key], interval=(-1, 0), gross=box(4, 1, 5, 2), gross_m3=1),
    }
    assert reconcile([below, SLAB], inventory, "pub").reason == "physical_collision"


def test_duplicate_cut_alias() -> None:
    alias = replace(HOLE, ref="new")
    body = replace(SLAB, parts=(HOLE, alias, NOTCH, PAD))
    spec = MANIFEST[SLAB.key]
    inventory = {
        SLAB.key: replace(
            spec, parts=(*spec.parts, ExpectedPart("new", "hole", box(1, 1, 3, 3), None, -1))
        )
    }
    assert reconcile([body], inventory, "pub").reason == "overlapping_parts"


@pytest.mark.parametrize("k", [1, 35.28, 1000])
def test_triangle_and_multipart(k: float) -> None:
    g = MultiPolygon([Polygon([(0, 0), (4, 0), (0, 3)]), box(8, 8, 10, 10)])
    assert projection(g, k).net == pytest.approx(10 * k * k / 1e6)
    transformed = MultiPolygon(
        [Polygon([(0, 0), (4 * k, 0), (0, 3 * k)]), box(8 * k, 8 * k, 10 * k, 10 * k)]
    )
    error = inverse_error(g, transformed, k)
    assert error is not None and error < 1e-12


def test_equal_net_does_not_hide_ring_drift() -> None:
    a = MultiPolygon([Polygon(box(0, 0, 5, 5).exterior, [box(1, 1, 2, 2).exterior])])
    b = MultiPolygon([Polygon(box(0, 0, 5, 5.2).exterior, [box(1, 1, 3, 2).exterior])])
    assert a.area == b.area
    assert inverse_error(a, b, 1) == pytest.approx(1)


def test_mask_ignores_aggregate_and_local_is_not_global() -> None:
    ring = [(1.0, 1.0), (2.0, 1.0), (2.0, 2.0), (1.0, 2.0)]
    local = Local(
        poly_pt=[(3, 3), (4, 3), (4, 4), (3, 4)], t_local_mm=400, t_zone_mm=200, area_m2=9
    )
    slab = Element(
        {
            "id": "a",
            "class": "slab",
            "polygons_pt": [[[(0, 0), (6, 0), (6, 6), (0, 6)], ring]],
            "area_pt2": 900,
            "details": Details(local_thickenings=[local]),
        }
    )
    hole = Element(
        {
            "id": "b",
            "class": "slab_hole",
            "polygons_pt": [[ring]],
            "area_pt2": 800,
            "details": Details(kind="hole", zone="a"),
        }
    )
    page = Page(
        page=1,
        status="ok",
        elements=[hole, slab],
        scale=Scale(status="confirmed", mm_per_pt=1000, file_sha256="fixture"),
    )
    counts: Counter[str] = Counter()
    rows = inspect_page(page, counts)["elements"]
    assert isinstance(rows, dict)
    assert rows["a"]["projection_m2"]["net"] == 35
    assert rows["a"]["conditional_base_m3"] is None
    assert rows["a"]["local"][0]["conditional_increment_m3"] is None
    assert rows["b"]["relation"] == "already_ring"
    page["scale"]["status"] = "unconfirmed"
    blocked = inspect_page(page, Counter())["elements"]
    assert isinstance(blocked, dict) and blocked["a"]["projection_m2"] is None


def test_vertical_shaft_and_repeat_without_inventory() -> None:
    shaft = Part("shaft", "hole", box(1, 1, 2, 2))
    core = replace(WALL, gross=box(0, 0, 3, 3), parts=(shaft,))
    spec = replace(
        MANIFEST[WALL.key],
        gross=box(0, 0, 3, 3),
        gross_m3=24.75,
        parts=(ExpectedPart("shaft", "hole", box(1, 1, 2, 2), None, -2.75),),
    )
    assert reconcile([core], {core.key: spec}, "pub").building == Balance(24.75, 2.75, 0, 22)
    repeat = replace(core, key=("A", 2, "wall"), z=(3.25, 6))
    assert reconcile([core, repeat], {core.key: spec}, "pub").building is None
    no_evidence = replace(spec, interval=None)
    assert reconcile([core], {core.key: no_evidence}, "pub").reason == "unknown_z"


def test_preview_is_not_an_inventory_or_a_source_of_totals() -> None:
    slab = Element(
        {
            "id": "a",
            "class": "slab",
            "polygons_pt": [[[(0, 0), (6, 0), (6, 6), (0, 6)]]],
            "area_pt2": 900,
            "details": Details(view="1.1"),
        }
    )
    wall = Element(
        {
            "id": "b",
            "class": "vertical",
            "polygons_pt": [[[(0, 0), (2, 0), (2, 1), (0, 1)]]],
            "area_pt2": 800,
            "details": Details(view="1.1"),
        }
    )
    page = Page(
        page=1,
        status="ok",
        elements=[wall, slab],
        scale=Scale(status="confirmed", mm_per_pt=1000, file_sha256="fixture"),
    )
    floor = Floor(
        grid="A",
        floor=1,
        view="1.1",
        thickness_mm=250,
        top_mm=0,
        vertical_top_mm=None,
        area_m2=999,
        volume_m3=888,
    )
    api = Preview(
        floors=[floor],
        shapes_m={"1.1": slab["polygons_pt"]},
        verticals_m={"1.1": [Vertical(id="b", polygons_m=wall["polygons_pt"])]},
        total_m3=123,
        by_grid_m3={"A": 321},
        source_sha256="pdf",
        snapshot_sha256="fixture",
        accepted=False,
    )
    report = preview_check(api, [page])
    assert report["delta_total_m3"] == -114
    assert report["confirmed_m3"] is None
    floors = report["floors"]
    assert isinstance(floors, list)
    assert floors[0]["conditional_frame_m3"] is None
    assert floors[0]["vertical_holds"] == ["no_next_level"]
    lower, upper = floor.copy(), floor.copy()
    lower["floor"], upper["floor"] = 12, 99
    api["floors"] = [lower, upper]
    with pytest.raises(ValueError, match="duplicate_or_overlapping_level"):
        preview_check(api, [page])
    api["floors"] = [floor]
    for bad in ("0", False, nan, float("inf")):
        floor["top_mm"] = cast(float, bad)
        with pytest.raises(ValueError, match="preview_interval"):
            preview_check(api, [page])
    floor["top_mm"] = 0
    floor["thickness_mm"] = cast(float, "250")
    with pytest.raises(ValueError, match="preview_interval"):
        preview_check(api, [page])
    floor["thickness_mm"] = 250
    api["shapes_m"]["1.1"] = [[[(0, 0), (12, 0), (12, 3), (0, 3)]]]
    with pytest.raises(ValueError, match="relative_layout"):
        preview_check(api, [page])
    api["shapes_m"]["1.1"] = slab["polygons_pt"]
    floor["vertical_top_mm"] = 3000
    with pytest.raises(ValueError, match="gap"):
        preview_check(api, [page])
    api["floors"].append(floor)
    with pytest.raises(ValueError, match="unexpected_preview"):
        preview_check(api, [page])


@pytest.mark.parametrize(
    "bad",
    [
        (False, 0.25),
        (0, "0.25"),
        [0, 0.25],
        (0,),
        (),
        (0, 0.25, 1),
        (0, float("inf")),
        (nan, 0.25),
        ("0", 0.25),
        "01",
    ],
)
def test_malformed_interval_on_either_side(bad: object) -> None:
    z = cast(tuple[float, float], bad)
    spec = replace(MANIFEST[SLAB.key], interval=z)
    assert reconcile([SLAB, WALL], {**MANIFEST, SLAB.key: spec}, "pub").reason == "interval"
    assert reconcile([replace(SLAB, z=z), WALL], MANIFEST, "pub").reason == "interval"


def test_malformed_part_and_independent_contribution() -> None:
    spec = MANIFEST[SLAB.key]
    a, b, c = spec.parts
    for invalid in [
        replace(b, signed_m3=1),
        replace(b, thickness=cast(float, "0.375")),
        replace(b, signed_m3=cast(float, ".75")),
    ]:
        inventory = {SLAB.key: replace(spec, parts=(a, invalid, c))}
        assert reconcile([SLAB], inventory, "pub").building is None
    parts = (HOLE, NOTCH, replace(PAD, thickness=cast(float, "3")))
    assert reconcile([replace(SLAB, parts=parts), WALL], MANIFEST, "pub").building is None


def test_gross_multipart_without_interiors() -> None:
    gross = MultiPolygon([box(0, 0, 1, 1), box(2, 0, 3, 0.1), box(4, 0, 5, 0.1)])
    control = MultiPolygon([box(4, 0, 5, 0.1), box(2, 0, 3, 0.1), box(0, 0, 1, 1)])
    spec = replace(MANIFEST[WALL.key], gross=control, gross_m3=3.3)
    result = reconcile([replace(WALL, gross=gross)], {WALL.key: spec}, "pub")
    assert result.building is not None and result.building.net == pytest.approx(3.3)


def test_area_is_not_identity_and_order_is_not_geometry() -> None:
    square = MultiPolygon([box(0, 0, 2, 2)])
    rectangle = MultiPolygon([box(0, 0, 4, 1)])
    assert inverse_error(square, rectangle, 1) == 0
    assert not same_shape(square, rectangle)
    assert not consistent_layout([(square, rectangle)], 1)
    a = MultiPolygon(
        [
            Polygon(
                box(0, 0, 10, 10).exterior, [box(1, 1, 2, 2).exterior, box(4, 4, 6, 6).exterior]
            ),
            box(20, 0, 21, 1),
        ]
    )
    b = MultiPolygon(
        [
            box(20, 0, 21, 1),
            Polygon(
                [(0, 10), (10, 10), (10, 0), (0, 0)],
                [box(4, 4, 6, 6).exterior, box(1, 1, 2, 2).exterior],
            ),
        ]
    )
    assert same_shape(a, b) and consistent_layout([(a, b)], 1)
    assert inverse_error(a, b, 1) == 0
    assert not consistent_layout([(a, b), (square, MultiPolygon([box(1, 0, 3, 2)]))], 1)
