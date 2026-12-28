"""Спорный край против плиты соседнего тома. PYTHONPATH как у test_monolith_scale."""

import itertools
import json
import math
import os
import sys
from copy import deepcopy
from pathlib import Path
from typing import Any

import pymupdf
import pytest
from cad_monolith import line_plans
from cad_monolith.params import load_params
from shapely import union_all
from shapely.geometry import Polygon, box

import monolith_edge_review as review
from monolith_edge_neighbours import Neighbour, confirm, read_neighbours
from monolith_sheet_places import DISPUTED, SUPPORTED

K = 35.0
LEVEL = -10_750
# Спорный край захватил 100 pt плиты соседнего тома справа.
SPAN = box(100, 150, 900, 700)
REST = box(100, 150, 800, 700)
AXES: dict[str, Any] = {
    "x_pt": {"1": 100.0, "2": 500.0, "3": 900.0},
    "y_pt": {"А": 700.0, "Б": 400.0, "В": 150.0},
    "rotation_deg": 0,
}
# Тот же участок на листе, повёрнутом на 90°: u = 800 − y, v = x.
TURNED: dict[str, Any] = {
    "x_pt": {"А": 100.0, "Б": 400.0, "В": 650.0},
    "y_pt": {"1": 100.0, "2": 500.0, "3": 900.0},
    "rotation_deg": 0,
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


def _disputed(name: str, shape: Polygon, **details: Any) -> dict[str, Any]:
    return _element(name, "review", shape.exterior.buffer(1), reason=DISPUTED, **details)


def _levels(tops: dict[str, int], roi: int = 1) -> dict[str, Any]:
    plates = {name: {"top_mm": top} for name, top in tops.items()}
    return {"views": [{"roi": roi, "plates": plates}]}


def _record(
    elements: list[dict[str, Any]], tops: dict[str, int], axes: dict[str, Any], page: int = 1
) -> dict[str, Any]:
    return {
        "page": page,
        "scale": {"mm_per_pt": K, "status": "confirmed"},
        "axes": deepcopy(axes),
        "diagnostics": {
            "window_pt": [0, 0, 1000, 800],
            "hatch_signature_matched_hint": True,
            "hatch_selected": {"pen": 0.24},
            "plan_views": _levels(tops),
        },
        "elements": elements,
        "totals": {},
    }


def _own() -> dict[int, dict[str, Any]]:
    wall = _element("v1", "vertical", box(100, 150, 108, 400))
    return {1: _record([wall, _disputed("e0", SPAN)], {"e0": LEVEL}, AXES)}


def _tilted(shape: Polygon, tilt: float) -> Polygon:
    """Пункты наклонного листа: в повёрнутых на `tilt` осях фигура встаёт на место."""
    c, s = math.cos(math.radians(tilt)), math.sin(math.radians(tilt))
    rings = [
        [(u * c - v * s, u * s + v * c) for u, v in r.coords]
        for r in (shape.exterior, *shape.interiors)
    ]
    return Polygon(rings[0], rings[1:])


def _neighbour(
    *,
    top: int = LEVEL,
    cls: str = "foundation",
    axes: dict[str, Any] = TURNED,
    shape: Polygon | None = None,
    tilt: float = 0.0,
    pdf: str = "other",
    **details: Any,
) -> Neighbour:
    plate = _tilted(shape or box(100, 800, 650, 1000), tilt)
    if cls == "review":
        element = _disputed("p1", plate, **details)
    else:
        element = _element("p1", cls, plate, **details)
    record = _record([element], {"p1": top}, {**axes, "tilt_deg": tilt}, page=7)
    return Neighbour("a" * 64, pdf, (record,))


@pytest.fixture
def drawing(monkeypatch: pytest.MonkeyPatch) -> pymupdf.Document:
    """Три стороны плиты начерчены толстой линией, четвёртой (у соседа) на листе нет."""
    monkeypatch.setattr(line_plans, "is_line_plan", lambda page: True)
    pdf = pymupdf.open()
    page = pdf.new_page(width=1000, height=800)
    corners = [(900, 700), (100, 700), (100, 150), (900, 150)]
    for a, b in itertools.pairwise(corners):
        page.draw_line(a, b, width=1.08)
    return pdf


def _params() -> Any:
    root = Path(os.environ.get("CAD_MONOLITH_ROOT") or Path(line_plans.__file__).parents[1])
    return load_params(root / "params/v1.json")


def _run(
    drawing: pymupdf.Document,
    pages: dict[int, dict[str, Any]],
    *others: Neighbour,
    accepted: bool = True,
) -> list[dict[str, Any]]:
    return confirm(
        drawing, _params(), pages, list(others), accepted=accepted, pdf_sha256="own", volume="B"
    )


@pytest.mark.parametrize("tilt", [0.0, 5.0])
def test_turned_neighbour_volume_confirms_and_cuts(drawing: pymupdf.Document, tilt: float) -> None:
    pages = _own()
    (row,) = _run(drawing, pages, _neighbour(tilt=tilt))
    assert row["confirmed"] and row["accepted"] and row["reason"] is None
    assert row["cut_m2"] == pytest.approx(100 * 550 * K**2 / 1e6, abs=0.3)
    (source,) = row["sources"]
    assert source["masks_sha256"] == "a" * 64 and source["page"] == 7
    assert source["marks"] == [3, 3] and source["residual_mm"] == pytest.approx(0, abs=1)
    wall, slab = pages[1]["elements"]
    assert (wall["id"], slab["id"], slab["class"]) == ("v1", "s1", "slab")
    assert slab["area_pt2"] == pytest.approx(REST.area, rel=1e-3)
    assert slab["details"]["perimeter"] == "supported_edge"
    assert slab["details"]["edge_support"]["sources"] == row["sources"]
    assert pages[1]["totals"]["slab"]["n"] == 1
    assert pages[1]["diagnostics"]["line_warning"] == "supported_perimeter"
    assert pages[1]["diagnostics"]["neighbour_edges"][0]["element"] == "e0"


def test_without_acceptance_only_the_ground_is_written(drawing: pymupdf.Document) -> None:
    pages = _own()
    before = deepcopy(pages)
    (row,) = _run(drawing, pages, _neighbour(), accepted=False)
    assert row["confirmed"] and not row["accepted"]
    (entry,) = pages[1]["diagnostics"].pop("neighbour_edges")
    # Диагностику листа портал при публикации читает по списку полей, сведения края — целиком.
    assert pages[1]["elements"][1]["details"].pop("neighbour_edge") == entry
    assert pages == before


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"top": -6_850}, "level_mismatch"),
        # Плита ниже на ступень — другая плита.
        ({"top": LEVEL - 400}, "level_mismatch"),
        ({"axes": {**TURNED, "x_pt": {"А": 100.0}}}, "few_marks"),
        ({"axes": {**TURNED, "x_pt": {"Ж": 100.0, "И": 400.0}}}, "few_marks"),
        # Источник сам спорный или принят по опоре — не источник.
        ({"cls": "review"}, "no_accepted_plate"),
        ({"perimeter": SUPPORTED}, "no_accepted_plate"),
        # Плита соседа в стороне: правый край так и не начерчен.
        ({"shape": box(100, 1100, 650, 1200)}, "edge_mismatch"),
        # Свой же PDF соседом не является.
        ({"pdf": "own"}, "neighbour_missing"),
    ],
)
def test_refusal_keeps_the_edge_disputed(
    drawing: pymupdf.Document, changes: dict[str, Any], reason: str
) -> None:
    pages = _own()
    before = deepcopy(pages[1]["elements"])
    (row,) = _run(drawing, pages, _neighbour(**changes))
    assert row["reason"] == reason and not row["accepted"]
    assert pages[1]["elements"][1]["details"].pop("neighbour_edge")["reason"] == reason
    assert pages[1]["elements"] == before


def test_unread_level_equals_nothing(drawing: pymupdf.Document) -> None:
    pages = _own()
    del pages[1]["diagnostics"]["plan_views"]
    (row,) = _run(drawing, pages, _neighbour())
    assert row["reason"] == "level_unread"
    other = _neighbour()
    del other.pages[0]["diagnostics"]["plan_views"]
    (row,) = _run(drawing, _own(), other)
    assert row["reason"] == "level_unread"


@pytest.mark.parametrize(
    ("tops", "reason"),
    [([], "level_unread"), ([LEVEL], "level_unread"), ([LEVEL + 3_900], None)],
)
def test_plate_of_an_unread_level_is_not_counted_twice(
    drawing: pymupdf.Document, tops: list[int], reason: str | None
) -> None:
    """Чужая плита без отметки лежит на спорной: другой это этаж или та же плита, неизвестно."""
    other = _neighbour()
    record = _record([_element("p9", "slab", box(100, 200, 650, 500))], {}, TURNED, page=8)
    view = {"roi": 1, "plates": {"p9": {"top_mm": None}}, "tops_mm": tops}
    record["diagnostics"]["plan_views"] = {"views": [view]}
    both = Neighbour(other.sha256, other.pdf_sha256, (*other.pages, record))
    (row,) = _run(drawing, _own(), both)
    assert row["reason"] == reason and row["accepted"] == (reason is None)


def test_only_a_confirmed_scale_is_used(drawing: pymupdf.Document) -> None:
    pages = _own()
    pages[1]["scale"]["status"] = "unconfirmed"
    (row,) = _run(drawing, pages, _neighbour())
    assert row["reason"] == "scale_unconfirmed"
    other = _neighbour()
    other.pages[0]["scale"]["status"] = "unconfirmed"
    (row,) = _run(drawing, _own(), other)
    assert row["reason"] == "few_marks"


def test_solid_spot_is_not_an_edge(drawing: pymupdf.Document) -> None:
    """Незамкнутый проём движок показывает сплошным пятном: соседняя плита о нём молчит."""
    pages = _own()
    pages[1]["elements"][1] = _element("e0", "review", SPAN, reason=DISPUTED)
    (row,) = _run(drawing, pages, _neighbour())
    assert row["reason"] == "not_an_edge" and not row["accepted"]


def test_edge_drawn_by_its_own_sheet_needs_no_neighbour(drawing: pymupdf.Document) -> None:
    drawing[0].draw_line((900, 150), (900, 700), width=1.08)
    (row,) = _run(drawing, _own(), _neighbour())
    assert row["reason"] == "edge_drawn" and not row["accepted"]


def test_plate_accepted_by_support_cuts_but_confirms_nothing(drawing: pymupdf.Document) -> None:
    pages = _own()
    other = _neighbour()
    # Нижняя полоса уже занята плитой, которую сосед принял по опоре.
    taken = _element("p2", "slab", box(600, 100, 650, 800), perimeter=SUPPORTED)
    other.pages[0]["elements"].append(taken)
    other.pages[0]["diagnostics"]["plan_views"] = _levels({"p1": LEVEL, "p2": LEVEL})
    (row,) = _run(drawing, pages, other)
    assert row["reason"] == "edge_mismatch" and not row["accepted"]
    assert row["cut_m2"] == pytest.approx((100 * 550 + 700 * 50) * K**2 / 1e6, abs=0.3)
    assert row["pieces"][0]["failed"] == ["edge_not_proven"]


def test_hole_of_the_neighbour_is_not_its_plate(drawing: pymupdf.Document) -> None:
    """Место над проёмом чужой плиты молча не пропадает: край остаётся человеку."""
    plate = box(100, 800, 650, 1000).difference(box(300, 820, 400, 880))
    (row,) = _run(drawing, _own(), _neighbour(shape=plate))
    assert row["reason"] == "edge_mismatch"
    hole = 100 * 60 * K**2 / 1e6
    assert min(p["area_m2"] for p in row["pieces"]) == pytest.approx(hole, abs=0.1)


def test_neighbour_cut_by_its_sheet_has_no_edge_there(drawing: pymupdf.Document) -> None:
    other = _neighbour()
    strip = _element("c1", "review", box(90, 795, 660, 805), reason="sheet_cut")
    other.pages[0]["elements"].append(strip)
    (row,) = _run(drawing, _own(), other)
    assert row["reason"] == "edge_mismatch" and not row["accepted"]


def test_neighbour_may_split_the_plate(drawing: pymupdf.Document) -> None:
    pages = _own()
    pages[1]["elements"].append(_element("v2", "vertical", box(600, 300, 608, 400)))
    other = _neighbour()
    middle = _element("p2", "slab", box(100, 400, 650, 450))
    other.pages[0]["elements"].append(middle)
    other.pages[0]["diagnostics"]["plan_views"] = _levels({"p1": LEVEL, "p2": LEVEL})
    (row,) = _run(drawing, pages, other)
    assert row["accepted"], [p["failed"] for p in row["pieces"]]
    slabs = {e["id"]: e["area_pt2"] for e in pages[1]["elements"] if e["class"] == "slab"}
    assert sorted(slabs.values()) == pytest.approx([300 * 550, 350 * 550], rel=1e-3)
    assert sorted(slabs) == ["s1", "s2"]


def test_neighbour_plate_may_continue_on_the_next_sheet(drawing: pymupdf.Document) -> None:
    """Соседний лист того же тома: край — у общего контура двух листов, а не у стыка листов."""
    first, second = (
        _neighbour(shape=box(low, 800, high, 1000)).pages[0]
        for low, high in ((100, 380), (370, 650))
    )
    second["page"] = 8
    both = Neighbour("c" * 64, "other", (first, second))
    (row,) = _run(drawing, _own(), both)
    assert row["accepted"], [p["failed"] for p in row["pieces"]]
    assert [s["page"] for s in row["sources"]] == [7, 8]
    assert row["cut_m2"] == pytest.approx(100 * 550 * K**2 / 1e6, abs=0.3)
    # Один лист из двух оставляет часть края открытой.
    (row,) = _run(drawing, _own(), Neighbour("c" * 64, "other", (first,)))
    assert row["reason"] == "edge_mismatch" and not row["accepted"]


def test_second_run_over_its_own_masks_replaces_the_answer(drawing: pymupdf.Document) -> None:
    pages = _own()
    for _ in range(2):
        _run(drawing, pages, _neighbour(), accepted=False)
    assert len(pages[1]["diagnostics"]["neighbour_edges"]) == 1


def test_protected_sheet_is_left_as_it_is(drawing: pymupdf.Document) -> None:
    pages = _own()
    before = deepcopy(pages)
    rows = confirm(drawing, _params(), pages, [_neighbour()], accepted=True, kept={1})
    assert rows == [] and pages == before


@pytest.mark.parametrize(
    ("damage", "reason"),
    [
        ({"scale": 35.0}, "few_marks"),
        ({"diagnostics": None}, "review_error"),
        ({"elements": [{}]}, "review_error"),
    ],
)
def test_damaged_neighbour_does_not_stop_the_volume(
    drawing: pymupdf.Document, damage: dict[str, Any], reason: str
) -> None:
    (good,) = _neighbour().pages
    pages = _own()
    (row,) = _run(drawing, pages, Neighbour("d" * 64, "other", ({**good, **damage},)))
    assert row["reason"] == reason and not row["accepted"]
    assert [e["id"] for e in pages[1]["elements"]] == ["v1", "e0"]


def test_accepted_plate_does_not_overlap_the_neighbour(drawing: pymupdf.Document) -> None:
    pages = _own()
    (row,) = _run(drawing, pages, _neighbour())
    assert row["accepted"]
    (slab,) = [e for e in pages[1]["elements"] if e["class"] == "slab"]
    rings = slab["polygons_pt"][0]
    double = Polygon(rings[0], rings[1:]).intersection(box(800, 150, 1000, 700)).area
    assert double * K**2 / 1e6 < 0.1


def test_two_disputed_edges_do_not_confirm_each_other(drawing: pymupdf.Document) -> None:
    first = _own()
    second = {1: _record([_disputed("p1", box(100, 800, 650, 1000))], {"p1": LEVEL}, TURNED)}
    one = Neighbour("1" * 64, "one", tuple(first.values()))
    two = Neighbour("2" * 64, "two", tuple(second.values()))
    for pages, other in ((first, two), (second, one), (first, two)):
        (row,) = _run(drawing, pages, other)
        assert row["reason"] == "no_accepted_plate" and not row["accepted"]


def test_two_disputed_edges_of_one_plan_are_left_to_a_person(drawing: pymupdf.Document) -> None:
    pages = _own()
    pages[1]["elements"].append(_disputed("e9", box(300, 300, 400, 400)))
    rows = _run(drawing, pages, _neighbour())
    assert not any(r["accepted"] for r in rows)
    assert [e["id"] for e in pages[1]["elements"]] == ["v1", "e0", "e9"]


# Лист с двумя видами: слева плита, справа вертикали того же этажа, сдвиг 500 pt.
VIEW = box(50, 100, 450, 700)
VIEW_REST = box(50, 100, 380, 700)


def _roi_element(name: str, cls: str, roi: int, shape: Polygon, **details: Any) -> dict[str, Any]:
    """Элемент вида, каким его пишет сценарий: без площади и без `view` — его ставит портал."""
    element = _element(name, cls, shape, index=int(name.rpartition("-")[2]), roi=roi, **details)
    del element["area_pt2"]
    return element


def _view_axes(shift: float) -> dict[str, Any]:
    return {
        "x_pt": {"1": 50.0 + shift, "2": 250.0 + shift, "3": 450.0 + shift},
        "y_pt": {"А": 700.0, "Б": 400.0, "В": 100.0},
        "rotation_deg": 0,
    }


def _titled(columns: list[Polygon]) -> tuple[pymupdf.Document, dict[int, dict[str, Any]]]:
    pdf = pymupdf.open()
    page = pdf.new_page(width=1000, height=800)
    for a, b in itertools.pairwise([(450, 100), (50, 100), (50, 700), (450, 700)]):
        page.draw_line(a, b, width=1.4)
    # Проём замкнут той же толстой линией.
    page.draw_rect(pymupdf.Rect(100, 200, 160, 260), width=1.4)
    disputed = _roi_element("1-review-0", "review", 1, VIEW, reason=DISPUTED)
    disputed["polygons_pt"] = _disputed("x", VIEW)["polygons_pt"]
    kept = _roi_element("1-slab_hole-0", "slab_hole", 1, box(200, 600, 220, 620))
    uprights = [
        _roi_element(f"2-column-{i}", "column", 2, shape) for i, shape in enumerate(columns)
    ]
    scale = {"mm_per_pt": K, "status": "confirmed"}
    record = {
        "page": 1,
        "scale": None,
        "axes": None,
        "diagnostics": {
            "view_scales": {"1": scale, "2": scale},
            "view_profiles": {"1": {"view_kind": "foundation"}, "2": {"view_kind": "vertical"}},
            "region_candidates": [
                {"roi": 1, "bounds_norm": [0, 0, 0.5, 1], "axes": _view_axes(0)},
                {"roi": 2, "bounds_norm": [0.5, 0, 1, 1], "axes": _view_axes(500)},
            ],
            "plan_views": _levels({"1-review-0": LEVEL}),
        },
        "elements": [disputed, kept, *uprights],
        "totals": {"review": {"n": 1}, "slab_hole": {"n": 1}, "column": {"n": len(uprights)}},
    }
    return pdf, {1: record}


def _view_neighbour() -> Neighbour:
    plate = _element("p1", "slab", box(380, 100, 600, 700))
    return Neighbour("b" * 64, None, (_record([plate], {"p1": LEVEL}, _view_axes(0)),))


def test_titled_view_is_confirmed_with_uprights_of_its_twin() -> None:
    # Колонна под чужой частью плиты считается в томе соседа.
    pdf, pages = _titled([box(600, 300, 610, 310), box(930, 300, 940, 310)])
    before = deepcopy(pages[1]["elements"])
    (row,) = _run(pdf, pages, _view_neighbour())
    assert row["accepted"], row
    assert row["pieces"][0]["walls_inside"] == 1
    assert row["cut_m2"] == pytest.approx(70 * 600 * K**2 / 1e6, abs=0.3)
    record = pages[1]
    assert record["elements"][:-2] == before[1:]
    slab, hole = record["elements"][-2:]
    assert slab["id"] == "1-foundation-0" and slab["class"] == "foundation"
    assert slab["details"]["perimeter"] == SUPPORTED and slab["details"]["roi"] == 1
    # Номер продолжает прежние: на них ссылаются сведения о толщине и отметке.
    assert hole["id"] == "1-slab_hole-1" and hole["class"] == "slab_hole"
    rings = slab["polygons_pt"][0]
    solid = Polygon(rings[0], rings[1:])
    assert solid.area == pytest.approx(VIEW_REST.area - 60 * 60, rel=5e-3)
    assert union_all([Polygon(hole["polygons_pt"][0][0])]).intersection(solid).area < 1e-3
    assert record["totals"] == {
        "slab_hole": {"n": 2},
        "column": {"n": 2},
        "foundation": {"n": 1},
    }


def test_titled_view_without_uprights_has_no_second_witness() -> None:
    pdf, pages = _titled([])
    (row,) = _run(pdf, pages, _view_neighbour())
    assert row["reason"] == "edge_mismatch" and not row["accepted"]
    assert row["pieces"][0]["failed"] == ["no_second_witness"]


def test_titled_view_whose_uprights_stand_outside() -> None:
    pdf, pages = _titled([box(600, 300, 610, 310), box(520, 300, 530, 310)])
    (row,) = _run(pdf, pages, _view_neighbour())
    assert row["pieces"][0]["failed"] == ["walls_outside"] and not row["accepted"]


def test_reads_neighbour_masks(tmp_path: Path) -> None:
    path = tmp_path / "masks.json"
    path.write_text(json.dumps({"source": {"pdf_sha256": "x"}, "pages": [{"page": 1}]}))
    (found,) = read_neighbours([path])
    assert found.pdf_sha256 == "x" and len(found.sha256) == 64 and found.pages == ({"page": 1},)


def test_without_the_argument_the_output_is_the_same_bytes(
    drawing: pymupdf.Document, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pages = _own()
    masks = {"source": {"pdf_sha256": "own"}, "pages": list(pages.values())}
    pdf = tmp_path / "source.pdf"
    pdf.write_bytes(drawing.tobytes())
    (tmp_path / "masks.json").write_text(json.dumps(masks, ensure_ascii=False), encoding="utf-8")
    params = Path(os.environ.get("CAD_MONOLITH_ROOT") or Path(line_plans.__file__).parents[1])
    argv = [
        "monolith_edge_review.py",
        "--generators",
        str(params.parent),
        "--params",
        str(params / "params/v1.json"),
        "--volume",
        "B",
        str(pdf),
        str(tmp_path / "masks.json"),
        "--accept-supported-edges",
        "--masks-out",
        str(tmp_path / "out"),
        "--out",
        str(tmp_path / "report.json"),
    ]
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.setattr(sys, "argv", argv)
    # Без аргумента модуль соседей не загружается вовсе: импорт здесь был бы ошибкой.
    monkeypatch.setitem(sys.modules, "monolith_edge_neighbours", None)
    expected = deepcopy(masks)
    with pymupdf.open(pdf) as document:
        review.review(
            document,
            _params(),
            {p["page"]: p for p in expected["pages"]},
            accepted=True,
            volume="B",
        )
    review.main()
    written = (tmp_path / "out" / "B.json").read_bytes()
    assert written == json.dumps(expected, ensure_ascii=False, allow_nan=False).encode()
    assert b"neighbour" not in written
