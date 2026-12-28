"""Опора спорного края плиты соседними листами. PYTHONPATH как у test_monolith_scale."""

import itertools
import json
import os
from copy import deepcopy
from pathlib import Path
from typing import Any

import pymupdf
import pytest
from cad_monolith import line_plans, zone_beams
from cad_monolith.params import load_params
from shapely.geometry import LineString, Polygon, box

import monolith_edge_review as review
import monolith_sheet_places as places
from monolith_edge_support import Check, Ink, as_details, check, propose
from monolith_sheet_places import DISPUTED, Sheet, load_volume, seat, volume_grid

PLACE = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
FLOOR = box(0, 0, 30_000, 20_000)
SMALL = box(0, 0, 24_000, 20_000)
# Колонна внутри этажа: лист без вертикалей обязан повторить край другого листа.
POST = box(5_000, 5_000, 5_500, 5_500)
K = 35.0


def _sheet(page: int, *plates: Polygon, walls: tuple[Polygon, ...] = (POST,), **more: Any) -> Sheet:
    fields: dict[str, Any] = {
        "volume": "A",
        "view": None,
        "order": page,
        "levels_mm": (),
        "disputed": (),
        "place": PLACE,
        **more,
    }
    return Sheet(page=page, plates=plates, walls=walls, **fields)


def _sides(shape: Polygon) -> list[LineString]:
    ring = list(shape.exterior.coords)
    return [LineString(p) for p in itertools.pairwise(ring)]


def _ink(shape: Polygon, medium: int = 0, *more: LineString) -> Ink:
    """Край толстой линией, первые `medium` сторон — средней."""
    sides = _sides(shape)
    return Ink((*sides[medium:], *more), tuple(sides[:medium]))


def test_every_part_needs_its_own_line_and_a_medium_one_needs_a_neighbour() -> None:
    own, near = _sheet(1), _sheet(2, FLOOR)
    assert check(FLOOR, own, [own], _ink(FLOOR)).confirmed
    alone = check(FLOOR, own, [own], _ink(FLOOR, medium=1))
    assert alone.failed == ("edge_not_proven",)
    both = check(FLOOR, own, [own, near], _ink(FLOOR, medium=1))
    assert both.confirmed and both.support == 1 and both.sources == (("плита:2", 1.0),)
    # Сосед повторяет край полностью, но на своём листе одной стороны нет.
    blank = Ink(tuple(_sides(FLOOR)[1:]), ())
    assert check(FLOOR, own, [own, near], blank).failed == ("edge_not_proven",)
    assert check(FLOOR, own, [own, near], None).failed == ("no_ink",)


@pytest.mark.parametrize("shift", [100, 200, 300, 500])
def test_shifted_contour_is_not_confirmed(shift: int) -> None:
    own, near = _sheet(1), _sheet(2, FLOOR)
    moved = box(shift, shift, 30_000 + shift, 20_000 + shift)
    result = check(moved, own, [own, near], _ink(FLOOR, medium=2))
    assert not result.confirmed and result.support < 0.1


def test_unsupported_parts_are_listed() -> None:
    own, near = _sheet(1), _sheet(2, SMALL)
    result = check(FLOOR, own, [own, near], _ink(FLOOR))
    # У меньшего этажа совпали три стороны до 24 м.
    assert result.confirmed and result.support == pytest.approx(0.68, abs=0.01)
    assert [round(g.length_mm, -3) for g in result.gaps] == [32_000]
    row = json.loads(json.dumps(as_details(result, PLACE)))
    assert row["gaps"][0]["length_m"] == pytest.approx(32, abs=0.2)


def test_smaller_floor_is_rejected_when_its_edge_is_not_the_outermost() -> None:
    own, near = _sheet(1), _sheet(2, SMALL)
    # На листе толстой линией начерчены и край этажа, и граница на 24 м.
    ink = _ink(FLOOR, 0, LineString([(24_000, 0), (24_000, 20_000)]))
    assert check(SMALL, own, [own, near], ink).failed == ("not_outermost",)
    assert check(FLOOR, own, [own, near], ink).confirmed


def test_inner_face_of_the_edge_wall_is_rejected() -> None:
    inner = box(300, 300, 29_700, 19_700)
    ring = Polygon(FLOOR.exterior, [inner.exterior])
    ink = Ink((*_sides(FLOOR), *_sides(inner)), ())
    own = _sheet(1, walls=(ring,))
    assert set(check(inner, own, [own], ink).failed) == {"second_line_outside", "walls_outside"}
    assert check(FLOOR, own, [own], ink).confirmed


def test_mix_of_two_floors_is_not_a_contour_of_this_sheet() -> None:
    own = _sheet(3)
    tall = box(0, 0, 24_000, 26_000)
    mixed = SMALL.union(box(24_000, 0, 30_000, 20_000)).union(tall)
    assert isinstance(mixed, Polygon)
    result = check(mixed, own, [own, _sheet(2, FLOOR), _sheet(4, tall)], _ink(FLOOR))
    assert result.support > 0.99 and result.failed == ("edge_not_proven",)


def test_wall_of_the_next_sheet_supports_only_by_its_outer_face() -> None:
    own = _sheet(2)
    wall = box(0, 0, 30_000, 300)
    ink = _ink(FLOOR, medium=4)
    good = check(FLOOR, own, [own, _sheet(1, walls=(wall,))], ink)
    assert good.sources == (("стены:1", pytest.approx(0.3, abs=0.02)),)
    outside = box(0, -300, 30_000, 0)
    assert not check(FLOOR, own, [own, _sheet(1, walls=(outside,))], ink).sources
    # Стена через лист от спорного ничего о нём не говорит.
    far = _sheet(1, walls=(wall,), order=0)
    assert not check(FLOOR, own, [own, far], ink).sources


def test_neighbour_volume_counts_only_on_the_same_level() -> None:
    own = _sheet(1, levels_mm=(3000, 6600))
    beside = box(30_000, 0, 50_000, 20_000)

    def volume(level: float) -> Check:
        other = _sheet(1, beside, volume="B", levels_mm=(level,))
        return check(FLOOR, own, [own, other], _ink(FLOOR))

    assert volume(3100).sources == (("плита:B:1", pytest.approx(0.2, abs=0.01)),)
    assert volume(5000).sources == ()


def test_guess_is_not_confirmed_by_the_sheet_it_came_from() -> None:
    own, twin = _sheet(1), _sheet(3, FLOOR)
    ((name, shape, result),) = propose(own, [own, _sheet(2, FLOOR), twin], _ink(FLOOR, medium=1))
    assert name == "плита:2" and shape.equals(FLOOR)
    assert result.failed == ("edge_not_proven",) and not result.sources
    ((_, _, drawn),) = propose(own, [own, twin], _ink(FLOOR))
    assert drawn.confirmed


def test_two_fitting_guesses_contradict_each_other() -> None:
    own = _sheet(2, walls=())
    # Два разнесённых контура начерчены на листе целиком, и каждый повторён стенами с другого листа.
    left, right = box(0, 0, 9_000, 9_000), box(50_000, 0, 59_000, 9_000)

    def ring(shape: Polygon) -> Polygon:
        return Polygon(shape.exterior, [shape.buffer(-300).exterior])

    sheets = [own, _sheet(1, left, walls=(ring(right),)), _sheet(3, right, walls=(ring(left),))]
    ink = Ink((*_sides(left), *_sides(right)), ())
    assert [r.failed for _, _, r in propose(own, sheets, ink)] == [("ambiguous",), ("ambiguous",)]


def test_sheet_without_walls_needs_a_second_witness() -> None:
    own = _sheet(1, walls=())
    assert check(FLOOR, own, [own], _ink(FLOOR)).failed == ("no_second_witness",)
    assert check(FLOOR, own, [own, _sheet(2, FLOOR)], _ink(FLOOR)).confirmed


def _record(page: int, elements: list[dict[str, Any]], **axes: Any) -> dict[str, Any]:
    return {
        "page": page,
        "scale": {"mm_per_pt": K},
        "axes": {
            "x_pt": {"1": 100.0, "2": 500.0, "3": 900.0},
            "y_pt": {"А": 700.0, "Б": 400.0, "В": 150.0},
            "rotation_deg": 0,
            **axes,
        },
        "diagnostics": {
            "window_pt": [100, 150, 900, 700],
            "hatch_signature_matched_hint": True,
            "hatch_selected": {"pen": 0.24},
        },
        "elements": elements,
        "totals": {},
    }


def _element(name: str, cls: str, shape: Polygon, **details: Any) -> dict[str, Any]:
    rings = [[list(p) for p in r.coords] for r in (shape.exterior, *shape.interiors)]
    return {
        "id": name,
        "class": cls,
        "area_pt2": round(shape.area, 2),
        "polygons_pt": [rings],
        "details": details,
    }


SLAB = box(100, 150, 900, 700)


def _volume() -> dict[int, dict[str, Any]]:
    band = SLAB.exterior.buffer(1)
    wall = box(100, 150, 108, 400)
    return {
        1: _record(1, [_element("s1", "slab", SLAB)]),
        2: _record(
            2,
            [
                _element("v1", "vertical", wall),
                _element("e0", "review", band, reason=DISPUTED),
                _element("e1", "review", box(99, 699, 300, 701), reason="slab_edge_gap"),
            ],
        ),
    }


def test_disputed_band_gives_back_its_centre_line() -> None:
    first, second = load_volume("A", list(_volume().values()))
    ((name, shape),) = second.disputed
    assert name == "e0" and not second.plates
    assert shape.symmetric_difference(first.plates[0]).area < 1e-3 * shape.area


def test_accepted_by_support_never_supports() -> None:
    pages = _volume()
    pages[1]["elements"][0]["details"]["perimeter"] = "supported_edge"
    first, second = load_volume("A", list(pages.values()))
    assert not first.plates
    result = check(second.disputed[0][1], second, [first, second], None)
    assert result.support_gap_mm > 0 and all("плита" not in s for s, _ in result.sources)


def test_mirrored_or_foreign_axes_have_no_place() -> None:
    axes = _record(1, [])["axes"]
    grid = volume_grid([(axes, K)])
    place = seat(axes, grid, K)
    assert place is not None and place[:4] == pytest.approx((K, 0, 0, -K))
    turned = {**axes, "x_pt": {"1": 900.0, "2": 500.0, "3": 100.0}}
    assert seat(turned, grid, K) is None
    assert seat({**axes, "x_pt": {"7": 1.0, "8": 2.0}}, grid, K) is None
    # Масштаб вдвое мельче не сходится с сеткой.
    assert seat(axes, grid, K / 2) is None


@pytest.fixture
def drawing(monkeypatch: pytest.MonkeyPatch) -> pymupdf.Document:
    """Два листа: на втором нижний край начерчен средней линией."""
    monkeypatch.setattr(line_plans, "is_line_plan", lambda page: True)
    pdf = pymupdf.open()
    for _ in range(2):
        page = pdf.new_page(width=1000, height=800)
        corners = list(SLAB.exterior.coords)
        for i, (a, b) in enumerate(itertools.pairwise(corners)):
            page.draw_line(a, b, width=0.48 if i == 1 else 1.08)
    return pdf


def _params() -> Any:
    root = Path(os.environ.get("CAD_MONOLITH_ROOT") or Path(line_plans.__file__).parents[1])
    return load_params(root / "params/v1.json")


def test_by_default_only_the_ground_is_written(drawing: pymupdf.Document) -> None:
    pages = _volume()
    before = deepcopy(pages)
    (row,) = review.review(drawing, _params(), pages)
    assert row["confirmed"] and not row["accepted"] and row["support"] > 0.99
    details = pages[2]["elements"][1]["details"]
    assert details.pop("edge_support")["sources"][0] == {"source": "плита:1", "share": 1.0}
    assert pages == before


def test_accepted_edge_becomes_a_slab(drawing: pymupdf.Document) -> None:
    pages = _volume()
    (row,) = review.review(drawing, _params(), pages, accepted=True)
    assert row["accepted"]
    classes = [(e["id"], e["class"]) for e in pages[2]["elements"]]
    assert classes == [("v1", "vertical"), ("s1", "slab")]
    assert pages[2]["elements"][1]["area_pt2"] == pytest.approx(SLAB.area, rel=1e-3)
    assert pages[2]["totals"]["slab"]["n"] == 1 and "review" not in pages[2]["totals"]
    # Происхождение остаётся при плите, а опорой для других листов она не становится.
    assert pages[2]["elements"][1]["details"]["edge_support"]["source"] == "e0"
    assert not load_volume("A", list(pages.values()))[1].plates


def test_accepted_plate_gets_its_thickness_from_the_engine(drawing: pymupdf.Document) -> None:
    pages = _volume()
    # Балку движок нашёл до приёма: объёма ниже плиты у неё не было. По готовой плите её здесь нет.
    pages[2]["elements"].append(_element("bm1", "beam", box(200, 300, 210, 400)))
    drawing[1].insert_text((400, 420), "t=200", fontsize=12)
    (row,) = review.review(drawing, _params(), pages, accepted=True)
    assert row["accepted"]
    assert [e["id"] for e in pages[2]["elements"]] == ["v1", "s1"]
    plate = pages[2]["diagnostics"]["plates"]["s1"]
    assert (plate["mm"], plate["labels_mm"]) == (200, [200])
    assert pages[2]["totals"].keys() == {"slab", "vertical"}


def test_failed_thickness_keeps_the_plate_and_the_beams(
    drawing: pymupdf.Document, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*args: object) -> None:
        raise ValueError("broken")

    monkeypatch.setattr(zone_beams, "_extract", broken)
    pages = _volume()
    beam = _element("bm1", "beam", box(200, 300, 210, 400))
    pages[2]["elements"].append(beam)
    (row,) = review.review(drawing, _params(), pages, accepted=True)
    assert row["accepted"] and beam in pages[2]["elements"]
    assert pages[2]["diagnostics"]["zone_beams_failed"] == "ValueError"
    assert "plates" not in pages[2]["diagnostics"]


def test_sheet_with_two_disputed_edges_is_left_to_a_person(drawing: pymupdf.Document) -> None:
    pages = _volume()
    pages[2]["elements"].append(
        _element("e9", "review", box(300, 300, 400, 400).exterior.buffer(1), reason=DISPUTED)
    )
    rows = review.review(drawing, _params(), pages, accepted=True)
    assert [r["accepted"] for r in rows] == [False, False]
    assert "several_edges" in rows[0]["failed"]
    assert [e["id"] for e in pages[2]["elements"]] == ["v1", "e0", "e1", "e9"]


def test_unproven_edge_stays_disputed_even_when_accepting(drawing: pymupdf.Document) -> None:
    pages = _volume()
    # Соседа нет: средняя линия снизу ничем не подтверждена.
    del pages[1]
    before = deepcopy(pages[2]["elements"])
    (row,) = review.review(drawing, _params(), pages, accepted=True)
    assert row["failed"] == ["edge_not_proven"] and not row["accepted"]
    pages[2]["elements"][1]["details"].pop("edge_support")
    assert pages[2]["elements"] == before


@pytest.mark.parametrize("name", ["load_volume", "is_line_plan"])
def test_failure_of_the_ground_keeps_the_masks(
    drawing: pymupdf.Document, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    def broken(*args: object) -> None:
        raise ValueError("broken")

    monkeypatch.setattr(places if name == "load_volume" else line_plans, name, broken)
    pages = _volume()
    before = deepcopy(pages)
    rows = review.review(drawing, _params(), pages, accepted=True)
    assert rows and all(r["failed"] == ["review_error"] and not r["accepted"] for r in rows)
    assert pages == before


def test_pen_of_a_sheet_without_hatch_comes_from_its_style_family() -> None:
    pages = _volume()
    own = pages[2]["diagnostics"]
    own.update(hatch_selected={"pen": 0.48}, style_pages=[1])
    del own["hatch_signature_matched_hint"]
    assert review.hatch_pen(pages[2], pages) == 0.24
    own["style_pages"] = []
    assert review.hatch_pen(pages[2], pages) is None
