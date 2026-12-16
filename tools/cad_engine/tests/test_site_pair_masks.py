"""Проверки в окружении CAD без частных PDF и внешних зависимостей тестового раннера."""

from itertools import pairwise

import pymupdf
from shapely.geometry import box
from site_contacts_check import Scene, View, check
from site_pair_masks import (
    Adjacent,
    Source,
    _adjacent_rows,
    _cutouts,
    _parity,
    _placement,
    _side_slab,
    _thickness,
    _wall_marks,
)
from site_pair_publication import Caption, side_levels, side_masks


def test_side_slab_requires_schedule_and_own_mark_and_keeps_raw_holes() -> None:
    src: Source = {
        "page": 2,
        "size_pt": (500, 300),
        "bounds": [0, 0, 1, 1],
        "rotation": 90,
        "mm_per_pt": 20,
        "offset_mm": (0, 5000),
        "residual_mm": 0,
        "role": "slab",
        "marks": [3000, 6000],
    }
    title = "Плиты на отм. +3,000 и +6,000"
    schedule: Caption = {"page": 1, "target": 2, "quote": title}
    assert side_levels(src, title, schedule, [(6000, 200)]) == {3000: None, 6000: 200}
    assert not side_levels(src, title, None, [])
    assert not side_levels(src, "Плита +3,000", schedule, [])
    assert side_levels(src, title, schedule, [(6000, 200), (6000, 250)])[6000] is None
    part = {
        "parts_m": [
            [
                list(box(0, 0, 5, 5).exterior.coords),
                list(box(1, 1, 2, 2).exterior.coords),
            ]
        ],
        "inside_hull": False,
        "complete": True,
        "separate_slab": True,
        "labels": [(6000, 200)],
    }
    (mask,) = side_masks("2.1", src, {"other_contours": [part]})
    assert mask["id"] == "2.1:side:1"
    outer, hole = mask["polygons_pt"][0]
    assert (250, 500) in outer and (200, 450) in hole


def test_side_slab_is_not_a_void_or_clipped_fragment() -> None:
    region = box(-1, -1, 21, 21)
    primary = box(0, 0, 10, 10) - box(1, 1, 8, 8)
    assert _side_slab(primary, box(0, 10.1, 20, 20), region)
    assert not _side_slab(primary, box(2, 2, 7, 7), region)
    assert not _side_slab(primary, box(0, 11, 20, 22), region)
    assert not _side_slab(primary, box(11, 11, 12, 12), region)


def test_touching_loop_and_hole_keep_pdf_even_odd_semantics() -> None:
    path = [(0, 0), (4, 0), (4, 4), (7, 4), (7, 7), (4, 7), (4, 4), (0, 4), (0, 0)]
    items: list[tuple[object, ...]] = [
        ("l", pymupdf.Point(*a), pymupdf.Point(*b)) for a, b in pairwise(path)
    ]
    items.append(("re", pymupdf.Rect(1, 1, 3, 3)))
    result = _parity(items)
    assert result.equals((box(0, 0, 4, 4) - box(1, 1, 3, 3)) | box(4, 4, 7, 7))


def test_cannot_infer_missing_mark_or_choose_between_thicknesses() -> None:
    words = [(1.0, 1.0, "+2,000"), (1.0, 2.0, "t=250"), (12.0, 8.0, "t=150")]
    slab = box(0, 0, 10, 10)
    assert _thickness(words, [2000], slab)[0] == 250
    for labels, marks in [
        (words, [2000, 5000]),
        ([*words, (2.0, 2.0, "t=200")], [2000]),
    ]:
        try:
            _thickness(labels, marks, slab)
        except ValueError as exc:
            assert str(exc) in {"incomplete_level_labels", "unknown_thickness"}
        else:
            raise AssertionError("ambiguous_slab")


def test_distinct_wall_views_and_void_are_not_merged_or_filled() -> None:
    outer = list(box(0, 0, 5, 5).exterior.coords)
    hole = list(box(2, 2, 3, 3).exterior.coords)
    slab: View = {"slabs_m": [[outer, hole]], "verticals_m": []}
    wall: View = {"slabs_m": [], "verticals_m": [[hole]]}
    inside: View = {
        "slabs_m": [],
        "verticals_m": [[list(box(0, 0, 1, 1).exterior.coords)]],
    }
    assert _placement(slab, wall) == {"at_edge": 1}
    assert _placement(slab, inside) == {"inside": 1}
    assert _cutouts(slab, wall) == [{"slab": 0, "hole": 0, "wall": 0, "overlap": 1}]
    assert not _cutouts(slab, inside)
    assert not _cutouts(slab, {"slabs_m": [], "verticals_m": [[hole], [hole]]})
    shifted = list(box(2.03, 2, 3.03, 3).exterior.coords)
    assert not _cutouts(slab, {"slabs_m": [], "verticals_m": [[shifted]]})
    scene: Scene = {
        "accepted": False,
        "views": {"2.1": slab, "2.2": wall, "2.3": inside},
        "levels": [
            {
                "slab_view": "2.1",
                "vertical_view": key,
                "top_mm": z,
                "thickness_mm": 250,
                "vertical_top_mm": z + 2750 if z < 6000 else None,
            }
            for z, key in [(0, "2.2"), (3000, "2.3"), (6000, None)]
        ],
    }
    result = check(scene)
    assert result["unique_links"] == 2
    review = result["review"]
    assert isinstance(review, list) and len(review) == 1
    assert review[0]["vertical"] == "2.2" and review[0]["outside"][0]["above_m2"] == 1


def test_adjacent_requires_local_marks_and_never_extends_a_floor_range() -> None:
    src: Source = {
        "page": 2,
        "size_pt": (500, 300),
        "bounds": [0, 0, 1, 1],
        "rotation": 0,
        "mm_per_pt": 20,
        "offset_mm": (0, 0),
        "residual_mm": 0,
        "role": "vertical",
        "marks": [3000, 6000, 9000],
    }
    pair: Adjacent = {
        "slab_view": "1.1",
        "vertical_view": "2.1",
        "floors": [2, 3],
        "marks": src["marks"],
        "residual_mm": 3,
    }
    slab: View = {
        "slabs_m": [[list(box(0, -6, 8, 0).exterior.coords)]],
        "verticals_m": [],
    }
    wall: View = {
        "slabs_m": [],
        "verticals_m": [[list(box(1, -5, 5, -1).exterior.coords)]],
    }
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=500, height=300)
        for x in (100, 350):
            page.insert_text((x, 120), "+3,000\n+6,000")
        observed = _wall_marks(page, src, wall)
        rows = _adjacent_rows(pair, slab, wall, observed, {"2": [9]})
        assert [r["top_mm"] for r in rows] == [3000, 6000]
        assert rows[0]["intermediate_pages"] == [9]
        page.insert_text((350, 170), "+9,000\n+9,000")
        try:
            _wall_marks(page, src, wall)
        except ValueError as exc:
            assert str(exc) == "ambiguous_wall_marks"
        else:
            raise AssertionError("foreign_section")
    for marks in ([3000], [3000, 9000], [3000, 6000, 9000]):
        try:
            _adjacent_rows(pair, slab, wall, marks, {})
        except ValueError as exc:
            assert str(exc) == "different_wall_marks"
        else:
            raise AssertionError("incorrect_floor_range")
