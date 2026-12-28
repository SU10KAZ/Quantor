"""Синтетический лист: плита 600×300 pt, два залитых участка со своими подписями."""

import json
from collections.abc import Iterator
from typing import Any

import pymupdf
import pytest
from kr_split_plate import Part, recover
from shapely import Polygon, box

K = 20.0
SLAB = box(100, 100, 700, 400)
HOLE = box(300, 300, 320, 320)
LOW = box(100, 100, 400, 400).difference(HOLE)
HIGH = box(400, 100, 500, 400)
THICK = 1.5


@pytest.fixture
def page() -> Iterator[pymupdf.Page]:
    with pymupdf.open() as doc:
        yield doc.new_page(width=900, height=600)


def draw(
    page: pymupdf.Page,
    *,
    line: bool = True,
    low: str = "+17.600",
    tones: tuple[float, float] = (0.8, 0.9),
) -> None:
    for x0, x1, tone in ((100, 400, tones[0]), (400, 500, tones[1])):
        rect = pymupdf.Rect(x0, 100, x1, 400)
        page.draw_rect(rect, color=None, fill=(tone,) * 3)
    page.draw_rect(
        pymupdf.Rect(*HOLE.bounds), color=(0, 0, 0), fill=(1, 1, 1), width=THICK
    )
    page.draw_rect(pymupdf.Rect(*SLAB.bounds), color=(0, 0, 0), width=THICK)
    page.draw_line((500, 100), (500, 400), color=(0, 0, 0), width=THICK)
    if line:
        page.draw_line((400, 100), (400, 400), color=(0, 0, 0), width=THICK)
    # Размерные линии: самое ходовое перо листа, от него считаются доли остальных.
    for y in range(450, 590, 10):
        page.draw_line((50, y), (850, y), color=(0, 0, 0), width=0.5)
    for x, level, mm in ((200, low, 300), (430, "+17.900", 200)):
        page.insert_text((x, 200), level, fontsize=8)
        page.insert_text((x, 209), f"t={mm}", fontsize=8)


def element(key: str, kind: str, shape: Polygon, **details: object) -> dict[str, Any]:
    rings = [shape.exterior, *shape.interiors]
    return {
        "id": key,
        "class": kind,
        "details": details,
        "polygons_pt": [[[list(p) for p in ring.coords] for ring in rings]],
    }


def zone(
    key: str, shape: Polygon, mm: int, top: int, **changes: object
) -> dict[str, Any]:
    x, y = shape.bounds[0] + 30, 190
    data = {
        "mm": mm,
        "top_mm": top,
        "label_pt": [x, y, x + 30, y + 20],
        "closed_share": 0.8,
        "reason": "open_edge",
    }
    return element(key, "unresolved_zone", shape, **(data | changes))


def mask(
    low: Polygon = LOW, high: Polygon = HIGH, *extra: dict[str, Any], **changes: Any
) -> dict[str, Any]:
    plate = {"mm": None, "zones": [], "unresolved": [1, 2], "reason": "labels_conflict"}
    return {
        "scale": {"status": "confirmed", "mm_per_pt": K},
        "diagnostics": {
            "plan_views": {
                "views": [{"tops_mm": [17900], "plates": {"s1": plate | changes}}]
            }
        },
        "elements": [
            element("s1", "slab", SLAB.difference(HOLE)),
            element("h1", "slab_hole", HOLE),
            zone("uz1", high, 200, 17900),
            zone("uz2", low, 300, 17600),
            *extra,
        ],
    }


def by_code(parts: list[Part]) -> dict[str, Part]:
    result = {p["code"]: p for p in parts}
    assert len(result) == len(parts)
    assert all(p["accepted"] is False for p in parts)
    json.dumps([p["evidence"] for p in parts])
    return result


def test_two_zones_keep_own_thickness_level_and_hole(page: pymupdf.Page) -> None:
    draw(page)
    parts = by_code(recover(page, mask()))
    assert parts.keys() == {"split:uz1", "split:uz2"}
    high, low = parts["split:uz1"], parts["split:uz2"]
    assert (high["mm"], high["top"]) == (200, 17900)
    assert (low["mm"], low["top"]) == (300, 17600)
    assert low["shape"].symmetric_difference(LOW).area < 1
    assert low["shape"].intersection(HOLE).area < 1e-6
    for p in (high, low):
        assert (p["evidence"]["level"], p["evidence"]["reasons"]) == ("high", [])


def test_boundary_seen_only_by_fill_is_medium(page: pymupdf.Page) -> None:
    draw(page, line=False)
    for p in by_code(recover(page, mask())).values():
        assert p["evidence"]["level"] == "medium"
        assert p["evidence"]["reasons"] == ["edge_by_fill"]
        assert p["evidence"]["edge"]["open_mm"] == 0


def test_same_fill_on_both_sides_leaves_the_edge_open(page: pymupdf.Page) -> None:
    draw(page, line=False, tones=(0.8, 0.8))
    for p in by_code(recover(page, mask())).values():
        assert p["evidence"]["level"] == "low"
        assert "open_edge" in p["evidence"]["reasons"]
        assert p["evidence"]["edge"]["max_gap_mm"] > 1000


def test_seam_not_wider_than_the_line_is_closed(page: pymupdf.Page) -> None:
    draw(page)
    narrow = box(101, 101, 400, 400).difference(HOLE)
    low = by_code(recover(page, mask(low=narrow)))["split:uz2"]
    assert low["shape"].symmetric_difference(LOW).area < 1
    assert low["evidence"]["seam_m2"] > 0


def test_wide_gap_is_not_filled(page: pymupdf.Page) -> None:
    draw(page)
    short = box(100, 100, 390, 400).difference(HOLE)
    low = by_code(recover(page, mask(low=short)))["split:uz2"]
    assert low["shape"].symmetric_difference(short).area < 1
    assert low["evidence"]["level"] == "low"
    assert "open_edge" in low["evidence"]["reasons"]


def test_overlap_wider_than_the_line_disputes_both(page: pymupdf.Page) -> None:
    draw(page)
    parts = by_code(recover(page, mask(high=box(380, 100, 500, 400))))
    for p in parts.values():
        assert "zone_overlap" in p["evidence"]["reasons"]
        assert p["evidence"]["level"] == "low"


def test_level_on_the_sheet_must_match_the_mask(page: pymupdf.Page) -> None:
    draw(page, low="+17.500")
    low = by_code(recover(page, mask()))["split:uz2"]
    assert low["evidence"]["level"] == "low"
    assert low["evidence"]["reasons"] == ["label_not_confirmed", "label_conflict"]


def test_area_without_label_is_only_a_hint(page: pymupdf.Page) -> None:
    draw(page)
    parts = by_code(recover(page, mask(candidate_mm=200)))
    rest = parts["split:s1:rest1"]
    assert rest["shape"].symmetric_difference(box(500, 100, 700, 400)).area < 1
    assert (rest["mm"], rest["top"]) == (200, 17900)
    assert rest["evidence"]["level"] == "hint"
    assert rest["evidence"]["reasons"] == ["no_own_label"]


def test_accepted_zone_is_not_offered_again(page: pymupdf.Page) -> None:
    draw(page)
    ready = element("z1", "zone", box(500, 100, 700, 400), mm=250, top_mm=17900)
    parts = by_code(recover(page, mask(LOW, HIGH, ready, zones=[1], candidate_mm=200)))
    assert parts.keys() == {"split:uz1", "split:uz2"}


@pytest.mark.parametrize(
    "change",
    [
        {"mm": None},
        {"mm": True},
        {"top_mm": None},
        {"label_pt": None},
        {"reason": "no_label"},
    ],
)
def test_zone_without_own_values_gives_nothing(
    page: pymupdf.Page, change: dict[str, object]
) -> None:
    draw(page)
    data = mask()
    data["elements"][3]["details"].update(change)
    assert "split:uz2" not in by_code(recover(page, data))


def test_unconfirmed_scale_and_repeated_names(page: pymupdf.Page) -> None:
    draw(page)
    data = mask()
    data["scale"] = {"status": "candidate", "mm_per_pt": K}
    assert recover(page, data) == []
    data = mask()
    data["elements"].append(data["elements"][3])
    assert recover(page, data) == []
