"""Спорный край по частям и посадка соседа через листы его тома. PYTHONPATH — как у соседних."""

from copy import deepcopy
from types import SimpleNamespace
from typing import Any

import pymupdf
import pytest
from cad_monolith.elements import El
from shapely import union_all
from shapely.geometry import Polygon, box
from test_monolith_edge_neighbours import (
    LEVEL,
    TURNED,
    K,
    _element,
    _levels,
    _neighbour,
    _own,
    _record,
    _run,
    _titled,
    _view_neighbour,
    drawing,
)

import monolith_edge_views as views
from monolith_edge_neighbours import Neighbour
from monolith_sheet_places import DISPUTED, SUPPORTED, centre_line

__all__ = ["drawing"]


def _linked(third: float) -> Neighbour:
    """Плита — на листе, где из ряда цифр спорному виду известна одна «3»; «4» и «5» знает сосед."""
    marks = TURNED["y_pt"]
    whole = {**TURNED, "y_pt": {**marks, "4": 1000.0, "5": 1100.0}}
    end = {**TURNED, "y_pt": {"3": third, "4": 1000.0, "5": 1100.0}}
    plate = _element("p1", "foundation", box(100, 800, 650, 1000))
    pages = (_record([], {}, whole, page=7), _record([plate], {"p1": LEVEL}, end, page=8))
    return Neighbour("e" * 64, "other", pages)


def test_neighbour_sheet_is_seated_through_its_own_volume(drawing: pymupdf.Document) -> None:
    (row,) = _run(drawing, _own(), _linked(900.0))
    assert row["accepted"], row
    (source,) = row["sources"]
    assert (source["page"], source["marks"], source["linked_marks"]) == (8, [3, 1], [3, 3])
    assert row["cut_m2"] == pytest.approx(100 * 550 * K**2 / 1e6, abs=0.3)
    alone = Neighbour("e" * 64, "other", _linked(900.0).pages[1:])
    (row,) = _run(drawing, _own(), alone)
    assert row["reason"] == "few_marks" and row["marks"] == [3, 1]


def test_link_that_disagrees_with_a_common_mark_is_refused(drawing: pymupdf.Document) -> None:
    # «3» на листе соседа сдвинута на 210 мм: «4» и «5» сошлись, а общая со спорным видом — нет.
    (row,) = _run(drawing, _own(), _linked(894.0))
    assert row["reason"] == "no_accepted_plate" and not row["accepted"]


def _split(*shapes: Polygon) -> Neighbour:
    other = _neighbour(shape=shapes[0])
    for i, shape in enumerate(shapes[1:], 2):
        other.pages[0]["elements"].append(_element(f"p{i}", "slab", shape))
    tops = {f"p{i}": LEVEL for i in range(1, len(shapes) + 1)}
    other.pages[0]["diagnostics"]["plan_views"] = _levels(tops)
    return other


def _shapes(record: dict[str, Any], cls: str) -> list[Polygon]:
    return [
        Polygon(r[0], r[1:])
        for e in record["elements"]
        if e["class"] == cls
        for r in e["polygons_pt"]
    ]


def test_proven_part_is_accepted_and_the_other_stays_disputed(drawing: pymupdf.Document) -> None:
    """Чужая плита делит край: слева он доказан весь, справа одна сторона листом не показана."""
    pages = _own()
    pages[1]["elements"].append(_element("v2", "vertical", box(600, 300, 608, 400)))
    (row,) = _run(drawing, pages, _split(box(100, 400, 650, 450)))
    assert row["accepted"] and row["reason"] == "edge_mismatch"
    assert [(p["confirmed"], p["failed"]) for p in row["pieces"]] == [
        (True, []),
        (False, ["edge_not_proven"]),
    ]
    (slab,) = _shapes(pages[1], "slab")
    assert slab.area == pytest.approx(300 * 550, rel=1e-3)
    (rest,) = [e for e in pages[1]["elements"] if e["class"] == "review"]
    assert rest["id"] == "e0" and rest["details"]["reason"] == DISPUTED
    assert rest["details"]["neighbour_edge"]["reason"] == "edge_mismatch"
    line = centre_line(rest["polygons_pt"][0])
    assert line is not None and line.symmetric_difference(box(450, 150, 900, 700)).area < 20
    # Второй раз ни часть соседа, ни принятая часть в спорный край не попадают.
    assert line.intersection(slab).area < 1
    assert pages[1]["totals"]["review"]["n"] == 1
    # Повторный запуск: оставшаяся часть спорна по той же причине, принятая не тронута.
    (again,) = _run(drawing, pages, _split(box(100, 400, 650, 450)))
    assert again["reason"] == "edge_mismatch" and not again["accepted"]
    assert len(_shapes(pages[1], "slab")) == 1


def test_scrap_smaller_than_any_plate_is_not_accepted(drawing: pymupdf.Document) -> None:
    """Обрезок у чужого края доказан целиком, но меньше наименьшей плиты движка."""
    pages = _own()
    pages[1]["elements"].append(_element("v2", "vertical", box(830, 170, 838, 180)))
    # Вырез чужой плиты у нижней линии листа: x 820…870, y 150…200.
    notched = box(100, 800, 650, 1000).difference(box(600, 820, 650, 870))
    (row,) = _run(drawing, pages, _split(notched))
    assert row["accepted"] and row["reason"] == "too_small"
    scrap = min(row["pieces"], key=lambda p: p["area_m2"])
    assert scrap["failed"] == [] and not scrap["confirmed"]
    assert len(_shapes(pages[1], "slab")) == 1 and len(_shapes(pages[1], "review")) == 1


def test_nothing_proven_changes_nothing(drawing: pymupdf.Document) -> None:
    pages = _own()
    del pages[1]["elements"][0]
    before = deepcopy(pages[1]["elements"][0]["polygons_pt"])
    (row,) = _run(drawing, pages, _split(box(100, 400, 650, 450)))
    assert not row["accepted"] and not any(p["confirmed"] for p in row["pieces"])
    (rest,) = pages[1]["elements"]
    assert rest["id"] == "e0" and rest["polygons_pt"] == before


def test_accepted_view_gets_its_thickness_from_the_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    """Вид был без плит, и толщину движок не разбирал: разбор тот же, что у обычного вида."""
    calls: list[tuple[int, float]] = []

    def extract(doc: Any, page: Any, allowed: Any, slabs: Any, walls: Any, *_: Any) -> Any:
        calls.append((len(slabs), union_all(slabs).area))
        zone = El("z1", "zone", box(200, 300, 260, 360), {"mm": 900})
        return SimpleNamespace(items=[zone], log={"plates": [{"mm": 700, "top_mm": LEVEL}]})

    monkeypatch.setattr(views.view_parts, "extract", extract)
    pdf, pages = _titled([box(600, 300, 610, 310)])
    (row,) = _run(pdf, pages, _view_neighbour())
    assert row["accepted"] and len(calls) == 1
    record = pages[1]
    (slab,) = [e for e in record["elements"] if e["class"] == "foundation"]
    assert slab["details"]["index"] == 0 and slab["details"]["perimeter"] == SUPPORTED
    assert record["diagnostics"]["view_profiles"]["1"]["parts"]["plates"][0]["mm"] == 700
    (zone,) = [e for e in record["elements"] if e["class"] == "zone"]
    assert zone["id"] == "1-z1" and zone["details"] == {"roi": 1, "mm": 900}
    assert record["totals"]["zone"] == {"n": 1}


def test_view_with_plates_keeps_its_thickness(monkeypatch: pytest.MonkeyPatch) -> None:
    """Сведения о толщине стоят по номерам плит: у вида, где они уже есть, их не переписываем."""

    def extract(*_: Any) -> Any:
        raise AssertionError("разбор толщины вызван второй раз")

    monkeypatch.setattr(views.view_parts, "extract", extract)
    pdf, pages = _titled([box(600, 300, 610, 310)])
    ready = _element("1-foundation-0", "foundation", box(10, 720, 40, 760), index=0, roi=1)
    pages[1]["elements"].append(ready)
    (row,) = _run(pdf, pages, _view_neighbour())
    assert row["accepted"]
    ids = [e["id"] for e in pages[1]["elements"] if e["class"] == "foundation"]
    assert ids == ["1-foundation-0", "1-foundation-1"]


def test_failed_thickness_does_not_undo_the_plate(monkeypatch: pytest.MonkeyPatch) -> None:
    def extract(*_: Any) -> Any:
        raise ValueError("bad_label")

    monkeypatch.setattr(views.view_parts, "extract", extract)
    pdf, pages = _titled([box(600, 300, 610, 310)])
    (row,) = _run(pdf, pages, _view_neighbour())
    assert row["accepted"]
    assert pages[1]["diagnostics"]["view_profiles"]["1"]["parts"] == {"failed": "ValueError"}
