"""Контуры фрагментов и высоты по разрезам. Только синтетика."""

import pymupdf
from cad_monolith.directed_dimensions import Dimension
from monolith_site import geometry
from shapely import box
from site_fragment_scale import _fit, _overlaps, _spans
from site_fragments import Paints, _contours
from site_pair_masks import Pair, _chain_hold
from site_pair_publication import height_sources
from site_sections import Word


def test_oblique_dimension_uses_tick_centers_not_pen_endpoints() -> None:
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=200, height=200)
        page.draw_line((37, 36), (103, 124), width=0.25)
        page.draw_line((38, 40), (102, 120), width=0.25)
        page.draw_line((37.6, 36.8), (102.4, 123.2), width=0.25)
        for x, y in ((40, 40), (100, 120)):
            page.draw_line((x, y), (x - 0.48, y + 3.36), width=0.84)
            page.draw_line((x, y), (x + 0.48, y - 3.48), width=0.84)
        assert _spans(page, page.rect) == {(40 + 40j, 100 + 120j)}


def test_no_scale_from_shared_span_print_or_majority() -> None:
    first = Dimension((0, 0), (100, 0), 3500)
    second = Dimension((100, 0), (200, 0), 3500)
    rows = [first, second, Dimension((0, 0), (0, 100), 3500)]
    assert _overlaps(second, (120, -5, 130, 5))
    assert _fit(rows * 2, 35, [100]) is None
    rows.append(Dimension((0, 100), (0, 200), 3500))
    assert _fit(rows, 35, [100]) == 35
    assert _fit(rows, 34, []) is None
    assert _fit(rows, None, [200]) is None
    assert _fit([*rows, Dimension((0, 200), (0, 300), 3450)], None, []) is None


def test_no_legend_or_clipped_paint_and_no_majority_depth() -> None:
    area = box(0, 0, 200, 200)
    legend = box(10, 10, 60, 20)
    wall = box(70, 10, 80, 90)
    shapes: Paints = [(100, legend), (100, wall), (100, box(100, 50, 230, 60))]
    found = _contours(shapes, [(100, legend.bounds)], area, [], 0, True, 35)
    assert len(found) == 1 and geometry(found[0]["parts_pt"]).equals(wall)
    slab = box(30, 30, 170, 170).difference(box(60, 60, 85, 100))
    labels: list[Word] = [
        (x, y, t)
        for x, d in ((40, 300), (75, 250), (100, 300), (150, 600))
        for y, t in ((70, "-3,500"), (82, f"t={d}"))
    ]
    rows = _contours([(230, slab)], [], area, labels, 0, False, None)
    assert len(rows) == 1 and geometry(rows[0]["parts_pt"]).equals(slab)
    assert rows[0]["labels"] == [(-3500, 300), (-3500, 300), (-3500, 600)]


def test_same_step_different_sections_suspend_and_do_not_recommend() -> None:
    lo = Pair(
        floor=1,
        top_mm=3000,
        slab_view="1.1",
        vertical_view="1.2",
        intermediate_pages=[],
    )
    hi = Pair(
        floor=2,
        top_mm=6300,
        slab_view="2.1",
        vertical_view="2.2",
        intermediate_pages=[],
    )
    chains: list[dict[str, int | float]] = [
        {"floor": 1, "mark_mm": 3000, "short_mm": 200, "long_mm": 3100, "x_pt": 20},
        {"floor": 2, "mark_mm": 6300, "short_mm": 250, "long_mm": 3050, "x_pt": 40},
    ]
    assert _chain_hold({3: chains}, lo, hi, 200) is None
    chains.append({**chains[1], "floor": 1, "mark_mm": 3000})
    held = _chain_hold({3: chains}, lo, hi, 200)
    assert held and held["reason"] == "section_depth_conflict"
    levels = [
        {**p, "label": f"Этаж {p['floor']}", "vertical_top_mm": None, "grid": None}
        for p in (lo, hi)
    ]
    plans = {
        str(i): {"schedule": {"page": 4, "target": i, "quote": t}}
        for i, t in ((1, "+3,000"), (2, "+6,300"))
    }
    review = {
        "section_levels": {"3": {"1": [3000], "2": [6300]}},
        "section_chains": {"3": chains},
        "held": [held],
    }
    source = height_sources(levels, plans, review)["1.1:3000"]
    assert not source["matched"] and source["clear_mm"] == [3050, 3100]
    review["held"] = []
    assert not height_sources(levels, plans, review)["1.1:3000"]["matched"]
    chains.pop()
    assert height_sources(levels, plans, review)["1.1:3000"]["matched"]
