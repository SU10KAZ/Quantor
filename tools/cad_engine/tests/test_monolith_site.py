"""Контуры на границе сетки и разделение зон площадки без двойной плиты."""

from unittest.mock import patch

import pymupdf
from monolith_site import (
    Frame,
    Patch,
    _adjacent,
    _span,
    _unconfirmed_heights,
    build,
    geometry,
    partition,
    parts,
    supports,
)
from shapely import union_all
from shapely.geometry import box


def test_local_height_schedule_is_not_a_slab_or_level_number() -> None:
    quote = "Плиты на отм. +5.350 с утолщениями (капителями) толщиной 450 и 750мм; -300,350мм"
    assert _unconfirmed_heights([350, 450, 700, 750], quote) == [350, 700]
    assert _unconfirmed_heights([500, 750], "капителями толщиной 500 мм | -300мм") == [750]


def test_shared_roof_keeps_a_distinct_slab_in_the_same_projection() -> None:
    lower = box(0, 0, 6, 4)
    repeated = box(0, 0, 4, 4)
    upper = box(4, 0, 8, 4)
    rows = [
        {
            "slab_view": key,
            "vertical_view": None,
            "zone": "underground",
            "separate": False,
            "top_mm": z,
            "thickness_mm": None,
        }
        for key, z in [("1.1", -2000), ("2.1", -500)]
    ]
    records = [
        {"page": i, "sheet": {"title": "План", "mode": "revit_raster_tiles", "kind": "slab"}}
        for i in [1, 2]
    ]
    views = {
        k: {"slabs_m": parts(s), "verticals_m": []}
        for k, s in [("1.1", lower), ("2.1", repeated.union(upper))]
    }
    data = {
        "site": {"levels": rows, "views": views},
        "overrides": {},
        "text": {"titles": {"1": ["план"], "2": ["план"]}, "sections": {}},
    }
    scans = [
        ([Patch(lower, -2000, 350, "fill")], [], [], {}),
        ([Patch(repeated, -2000, 350, "fill"), Patch(upper, -500, 250, "fill")], [], [], {}),
    ]
    with pymupdf.open() as pdf, patch("monolith_site._scan", side_effect=scans):
        trial = build(pdf, records, data)
    (first,) = trial["1.1"]["patches"]
    (second,) = trial["2.1"]["patches"]
    assert geometry(first["parts_m"]).equals(lower)
    assert second["top_mm"] == -500 and geometry(second["parts_m"]).equals(upper)


def test_outside_grid_is_not_enough_to_add_a_column() -> None:
    slab = box(0, 0, 10, 10)
    col = box(1, 1, 1.4, 1.9)
    wall = box(2, 1, 2.2, 4)
    other = box(7, 1, 7.4, 1.9)
    items = supports(
        {"a": col, "b": wall, "c": other, "duplicate": box(1, 6, 2, 7)},
        [box(1, 6, 1.5, 7)],
        {"3.1": [col, wall]},
        slab,
        slab,
        [[400, 900]],
        40,
        [],
    )
    assert [(s["id"], s["kind"]) for s in items] == [
        ("a", "column"),
        ("b", "vertical"),
        ("c", "unresolved"),
    ]
    for below, above, through, expected in [
        (other, slab, [], "unresolved"),
        (other, slab, [col], "column"),
        (slab, other, [col], "unresolved"),
    ]:
        (item,) = supports({"a": col}, [], {"3.1": [col]}, below, above, [[400, 900]], 40, through)
        assert item["kind"] == expected


def test_local_height_replaces_only_its_footprint() -> None:
    slab = box(0, 0, 10, 10).difference(box(1, 1, 2, 2))
    inner = box(3, 3, 5, 5)
    shapes = partition(
        slab,
        [Patch(slab, 5000, 300, "fill")],
        [(500, inner), (600, box(0, 0, 2, 2))],
        5000,
    )
    assert [(p.thickness, p.shape.area) for p in shapes] == [(500, 4), (300, 95)]
    assert union_all([p.shape for p in shapes]).equals(slab)
    split = partition(
        slab,
        [Patch(box(0, 0, 4, 10), 5000, 300, "fill"), Patch(box(4, 0, 10, 10), 5050, 350, "fill")],
        [(500, inner)],
        5000,
    )
    assert all(p.source != "frame" for p in split)


def test_raw_rotation_and_visual_labels_share_the_same_origin() -> None:
    f = Frame((500, 300), (200, 400), 50, [0, 0, 1, 1], 90)
    raw = f.project(box(10, 100, 30, 200), raw=True)
    assert raw.equals(f.project(box(300, 10, 400, 30)))
    assert f.visual(raw).equals_exact(box(300, 10, 400, 30), 1e-8, normalize=True)


def test_partial_level_blocks_only_the_occupied_part_of_the_next_plan() -> None:
    g = box(0, 0, 1, 1)
    slab = box(-5, -5, 5, 5)
    other = box(2, 2, 4, 4)
    row = {"slab_view": "1.1", "top_mm": 0, "vertical_top_mm": 3000}
    tech = {
        "zone": "podium",
        "slab_view": "2.1",
        "vertical_view": "2.1",
        "top_mm": 3000,
        "thickness_mm": 250,
    }
    main = {
        "zone": "podium",
        "slab_view": "3.1",
        "vertical_view": "4.1",
        "top_mm": 4000,
        "thickness_mm": 300,
    }
    slabs = {"2.1": other, "3.1": slab}
    original = {"2.1": [], "4.1": [g]}
    rows = [tech, main]
    assert _span(g, row, {}, rows, slabs, original) == (0, 3700)
    peers, barriers = _adjacent(rows, slabs, original, {})
    assert supports({"c": g}, [], peers, slab, slab, [], 40, [], barriers)[0]["peer"] == "4.1"
    original["2.1"].append(g)
    assert _span(g, row, {}, rows, slabs, original) == (0, 3000)
    original["2.1"].clear()
    slabs["2.1"] = box(0, 0, 0.8, 1)
    peers, barriers = _adjacent(rows, slabs, original, {})
    assert (
        supports({"c": g}, [], peers, slab, slab, [], 40, [], barriers)[0]["kind"] == "unresolved"
    )
    assert _span(g, row, {}, rows, slabs, original) == (0, 2750)


def test_sibling_towers_are_checked_without_skipping_a_floor() -> None:
    g = box(0, 0, 1, 1)
    row = {"slab_view": "1.1", "top_mm": 0, "vertical_top_mm": 2800}
    first = {"zone": "tower", "slab_view": "2.1", "top_mm": 3000, "thickness_mm": 200}
    second = {**first, "slab_view": "3.1"}
    slabs = {"2.1": box(2, 2, 3, 3), "3.1": g}
    assert _span(g, row, {}, [first, second], slabs, {}) == (0, 2800)
    assert _span(g, row, {}, [first, {**second, "top_mm": 6000}], slabs, {}) is None
