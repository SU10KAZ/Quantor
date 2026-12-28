"""Объёмы по листам: считается только доказанное, остальное названо с причиной и вне суммы."""

from __future__ import annotations

import math
import uuid
from collections.abc import Collection
from io import BytesIO
from typing import Any

import pytest
from openpyxl import load_workbook
from pydantic import ValidationError

from app.contracts.cad_monolith import MonolithAxesMeta, MonolithPagesFile
from app.contracts.cad_sheet_volumes import CadSheetVolumeGapRead, CadSheetVolumesRead
from app.contracts.cad_slab_preview import CadSlabEstimateRead
from app.services import cad_sheet_volumes, cad_slab_export

SHA = "a" * 64
VERSION = "cad_monolith.test"
# 100 мм в пункте: квадрат 100 × 100 pt — 100 м².
SCALE = {"confirmed": True, "mm_per_pt": 100.0}


def _ring(x: float, y: float, side: float) -> list[list[float]]:
    return [[x, y], [x + side, y], [x + side, y + side], [x, y + side], [x, y]]


def _element(
    key: str, cls: str, side: float, *holes: list[list[float]], **details: object
) -> dict[str, Any]:
    return {
        "id": key,
        "class": cls,
        "polygons_pt": [[_ring(0, 0, side), *holes]],
        "details": details,
    }


def _page(
    number: int,
    elements: list[dict[str, Any]],
    view: dict[str, Any] | None = None,
    **diagnostics: object,
) -> dict[str, Any]:
    plan = {"roi": None, "title": "Схема", "tops_mm": [0], "floors": [1]} | (view or {})
    return {
        "page": number,
        "status": "ok",
        "sheet": {"kind": "combined"},
        "scale": SCALE,
        "elements": elements,
        "diagnostics": {"plan_views": {"views": [plan]}} | diagnostics,
    }


def _repeat(area: float, *, sheet: str = "10", top_mm: int = 0) -> dict[str, object]:
    return {"top_mm": top_mm, "sheet": sheet, "area_m2": area}


def _count(
    *pages: dict[str, Any], masked: set[int] | None = None, planned: Collection[int] = ()
) -> CadSheetVolumesRead:
    data = MonolithPagesFile.model_validate({"generator_version": VERSION, "pages": list(pages)})
    found = {p["page"] for p in pages} if masked is None else masked
    return cad_sheet_volumes.calculate(data, SHA, found, planned)


def _gaps(result: CadSheetVolumesRead, kind: str) -> list[CadSheetVolumeGapRead]:
    return [g for g in result.not_counted if g.kind == kind]


def test_pack_counts_every_storey_and_keeps_the_basis() -> None:
    elements = [
        _element("s1", "slab", 100, _ring(10, 10, 10)),
        _element("z1", "zone", 20, mm=500, plate_mm=200, label_pt=[1, 2, 3, 4]),
        _element("bm1", "beam", 5, volume_below_slab_m3=1.5),
        _element("bm2", "beam", 5, volume_below_slab_m3=None, reason="no_own_label"),
        _element("c1", "capital", 5, evidence={"extra_m3": 0.5}),
        _element("v1", "vertical", 10),
        _element("v2", "column", 10),
    ]
    height = {"height_mm": 6800, "above": "7"}
    view = {
        "tops_mm": [0, 3600],
        "floors": [1, 2],
        "plates": {"s1": {"mm": 200, "source": "label", "label_pt": [5, 6, 7, 8], "zones": [1]}},
        "uprights": {"v1": [height], "v2": [height]},
    }
    result = _count(_page(6, elements, view))
    # Плита 99 м² × 0,2 × 2; участок 4 м² × 0,3 × 2; балка и капитель × 2; высота — уже сумма.
    assert result.volumes_m3 == pytest.approx(
        {"slab": 39.6, "zone": 2.4, "beam": 3.0, "capital": 1.0, "upright": 2 * 1.0 * 6.8}
    )
    assert result.total_m3 == pytest.approx(59.6)
    assert result.accepted is False and result.hold is None
    rows = {r.kind: r for r in result.rows}
    slab, zone, upright = rows["slab"], rows["zone"], rows["upright"]
    assert (slab.size_mm, slab.plates, slab.label_pt) == (200, 2, [5, 6, 7, 8])
    assert (zone.size_mm, zone.base_mm) == (500, 200)
    assert (upright.elements, upright.size_mm, upright.above) == (["v1", "v2"], 6800, "7")
    for row in result.rows:
        assert (row.generator_version, row.masks_sha256, row.accepted) == (VERSION, SHA, False)
    (sheet,) = result.sheets
    assert (sheet.total_m3, sheet.floors) == (pytest.approx(59.6), [1, 2])
    (beam,) = _gaps(result, "beam")
    assert (beam.elements, beam.candidate_m3) == (["bm2"], None)


@pytest.mark.parametrize(
    ("plate", "candidate"),
    [
        ({"mm": None, "reason": "labels_conflict"}, None),
        ({"mm": None, "reason": "no_label", "candidate_mm": 300}, 30.0),
    ],
)
def test_plate_without_thickness_is_a_gap_and_not_a_zero(
    plate: dict[str, object], candidate: float | None
) -> None:
    upright = {"reason": "above_thickness_unknown", "above": "7", "candidate_mm": 3000}
    view = {"plates": {"s1": plate}, "uprights": {"v1": [upright]}}
    result = _count(_page(6, [_element("s1", "slab", 100), _element("v1", "vertical", 10)], view))
    assert (result.rows, result.total_m3, result.volumes_m3) == ([], None, {})
    assert (result.sheets[0].total_m3, result.sheets[0].gaps) == (None, 2)
    (slab,), (wall,) = _gaps(result, "slab"), _gaps(result, "upright")
    assert (slab.area_m2, slab.candidate_m3) == (100, candidate)
    # Справочный объём виден, но в сумму не входит.
    assert wall.candidate_m3 == pytest.approx(3.0) and "лист 7" in wall.reason


def test_upright_of_a_view_without_a_proved_tilt_names_the_reason() -> None:
    view = {"uprights": {"v1": [{"reason": "tilt_unproved"}]}}
    result = _count(_page(6, [_element("v1", "vertical", 10)], view))
    (wall,) = _gaps(result, "upright")
    assert result.rows == [] and "Угол наклона осей" in wall.reason


@pytest.mark.parametrize("code", ["tilt_unproved", "sheet_unseated", "ambiguous_levels"])
def test_view_without_a_proved_place_or_level_gives_references_only(code: str) -> None:
    elements = [
        _element("s1", "slab", 100),
        _element("z1", "zone", 20, mm=500),
        _element("uz2", "unresolved_zone", 5, reason="no_region"),
        _element("bm1", "beam", 5, volume_below_slab_m3=1.5),
        _element("c1", "capital", 5, evidence={"extra_m3": 0.5}),
    ]
    plate = {"mm": None, "candidate_mm": 200, "reason": code, "zones": [1], "unresolved": [2]}
    view = {"tops_mm": [0, 3600], "floors": [1, 2], "reason": code, "plates": {"s1": plate}}
    result = _count(_page(6, elements, view))
    assert (result.rows, result.total_m3) == ([], None)
    # Причина названа у каждого, и ни один участок не «учтён по толщине своей плиты».
    assert {g.reason for g in result.not_counted} == {cad_sheet_volumes._REASONS[code]}
    known = {g.kind: g.candidate_m3 for g in result.not_counted if g.candidate_m3}
    assert known == pytest.approx({"slab": 40.0, "beam": 3.0, "capital": 1.0})


def test_plate_with_its_own_level_is_counted_beside_a_disputed_one() -> None:
    elements = [_element("s1", "slab", 100), _element("s2", "slab", 10)]
    elements += [_element("z1", "zone", 5, mm=500)]
    held = {"mm": None, "candidate_mm": 200, "reason": "ambiguous_levels"}
    plates = {"s1": held, "s2": {"mm": 300, "top_mm": 400, "zones": [1]}}
    result = _count(_page(6, elements, {"reason": "ambiguous_levels", "plates": plates}))
    assert result.volumes_m3 == pytest.approx({"slab": 0.3, "zone": 0.05})
    assert [g.elements for g in result.not_counted] == [["s1"]]


def test_upright_missing_on_the_passed_plan_is_a_reference_only() -> None:
    row = {"reason": "upright_not_drawn", "above": "7", "candidate_mm": 7000}
    result = _count(_page(6, [_element("v1", "vertical", 10)], {"uprights": {"v1": [row]}}))
    (wall,) = _gaps(result, "upright")
    assert result.rows == [] and "На плане этажа" in wall.reason
    assert wall.candidate_m3 == pytest.approx(7.0)


ZONES_ONLY = "Подписаны только залитые участки: толщина самой плиты не названа"


def _zones_only(*zones: int, **plate: object) -> dict[str, object]:
    return {"mm": None, "candidate_mm": 200, "reason": "zone_labels", "zones": list(zones), **plate}


def test_labelled_zone_of_a_plate_without_thickness_is_counted_by_itself() -> None:
    elements = [
        _element("s1", "slab", 100),
        _element("z1", "zone", 20, mm=500, top_mm=0, label_pt=[1, 2, 3, 4]),
        _element("z2", "zone", 30, mm=200, top_mm=0),
        _element("uz3", "unresolved_zone", 5, reason="open_edge"),
    ]
    view = {"plates": {"s1": _zones_only(1, 2, unresolved=[3])}}
    result = _count(_page(6, elements, view))
    # 4 м² × 0,5 и 9 м² × 0,2 — вся толщина, а не разница с плитой: её толщина не названа.
    assert result.volumes_m3 == pytest.approx({"zone": 2.0 + 1.8})
    row, _ = result.rows
    assert (row.size_mm, row.base_mm, row.label_pt) == (500, None, [1, 2, 3, 4])
    assert row.basis == "подпись участка, толщина самой плиты не названа"
    # Остаток плиты — отказ: посчитанных участков в нём нет ни площадью, ни справкой.
    (slab,), (zone,) = _gaps(result, "slab"), _gaps(result, "zone")
    assert (slab.reason, slab.area_m2) == (ZONES_ONLY, pytest.approx(100 - 13))
    assert slab.candidate_m3 == pytest.approx(87 * 0.2)
    assert zone.elements == ["uz3"] and "не замкнута" in zone.reason


def test_plate_wholly_covered_by_its_labelled_zones_leaves_no_gap() -> None:
    elements = [_element("s1", "slab", 100), _element("z1", "zone", 100, mm=300, top_mm=0)]
    result = _count(_page(6, elements, {"plates": {"s1": _zones_only(1)}}))
    assert result.volumes_m3 == pytest.approx({"zone": 30.0}) and result.not_counted == []


@pytest.mark.parametrize("code", ["labels_conflict", "open_edge", "no_label"])
def test_zone_of_a_plate_refused_for_another_reason_stays_a_gap(code: str) -> None:
    elements = [_element("s1", "slab", 100), _element("z1", "zone", 20, mm=500)]
    result = _count(_page(6, elements, {"plates": {"s1": _zones_only(1, reason=code)}}))
    assert (result.rows, result.total_m3) == ([], None)
    (slab,), (zone,) = _gaps(result, "slab"), _gaps(result, "zone")
    assert (slab.area_m2, zone.area_m2) == (100, 4)
    assert slab.reason == zone.reason == cad_sheet_volumes._REASONS[code]


@pytest.mark.parametrize("code", ["tilt_unproved", "sheet_unseated", "ambiguous_levels"])
def test_labelled_zone_of_an_unproved_view_is_a_reference_only(code: str) -> None:
    elements = [_element("s1", "slab", 100), _element("z1", "zone", 20, mm=500, top_mm=0)]
    view = {"reason": code, "plates": {"s1": _zones_only(1)}}
    result = _count(_page(6, elements, view))
    assert (result.rows, result.total_m3) == ([], None)
    (slab,), (zone,) = _gaps(result, "slab"), _gaps(result, "zone")
    assert (slab.area_m2, slab.candidate_m3) == (100, 20.0)
    assert zone.reason == cad_sheet_volumes._REASONS[code]


def test_labelled_zone_without_a_number_or_a_level_of_the_view_is_not_counted() -> None:
    elements = [_element("s1", "slab", 100), _element("z1", "zone", 20, top_mm=0)]
    view = {"plates": {"s1": _zones_only(1)}}
    result = _count(_page(6, elements, view))
    assert result.rows == [] and [g.area_m2 for g in _gaps(result, "slab")] == [100]
    elements[1] = _element("z1", "zone", 20, mm=500, top_mm=0)
    result = _count(_page(6, elements, view | {"tops_mm": [], "reason": "no_level"}))
    assert result.rows == [] and [g.area_m2 for g in _gaps(result, "slab")] == [100]


@pytest.mark.parametrize(
    ("tops", "top", "counted"),
    [
        ([0, 3600, 7200], 3600, True),
        # У пачки уступ не отличить от чужого этажа.
        ([0, 3600, 7200], 3000, False),
        ([0, 3600, 7200], None, False),
        ([0], 0, True),
        ([0], -300, True),
        # Дальше полуметра — уже другое перекрытие.
        ([0], 500, False),
        ([0], 33000, False),
        ([0], None, False),
    ],
)
def test_labelled_zone_is_counted_only_at_a_level_of_its_view(
    tops: list[int], top: int | None, counted: bool
) -> None:
    elements = [_element("s1", "slab", 100), _element("z1", "zone", 20, mm=500, top_mm=top)]
    view = {"tops_mm": tops, "floors": [], "plates": {"s1": _zones_only(1)}}
    result = _count(_page(6, elements, view))
    volume = 4 * 0.5 * len(tops)
    assert result.volumes_m3 == (pytest.approx({"zone": volume}) if counted else {})
    # У отказа своя строка со справкой; в остатке плиты участка нет ни так, ни так.
    (slab,), zones = _gaps(result, "slab"), _gaps(result, "zone")
    assert slab.area_m2 == pytest.approx(96)
    assert slab.candidate_m3 == pytest.approx(96 * 0.2 * len(tops))
    if counted:
        assert zones == []
    else:
        (zone,) = zones
        assert (zone.area_m2, zone.candidate_m3) == (pytest.approx(4), pytest.approx(volume))
        assert ("не названа" if top is None else "не совпала") in zone.reason


def test_repeated_storey_is_taken_from_the_zone_and_from_the_rest_of_its_plate() -> None:
    # Три этажа; на первом лист 10 показал всю плиту, на втором — 40 м², из них 1 м² участка.
    view = {
        "tops_mm": [0, 3600, 7200],
        "floors": [1, 2, 3],
        "plates": {"s1": _zones_only(1)},
        "repeats": {
            "s1": [_repeat(100.0), _repeat(40.0, top_mm=3600)],
            "z1": [_repeat(4.0), _repeat(1.0, top_mm=3600)],
        },
    }
    elements = [_element("s1", "slab", 100), _element("z1", "zone", 20, mm=500, top_mm=3600)]
    result = _count(_page(11, elements, view))
    assert result.volumes_m3 == pytest.approx({"zone": (4 + 3) * 0.5})
    *_, slab = _gaps(result, "slab")
    assert slab.reason == ZONES_ONLY and slab.area_m2 == pytest.approx(96)
    assert slab.candidate_m3 == pytest.approx(((100 - 4) + (60 - 3)) * 0.2)


def test_wall_under_two_levels_is_counted_by_its_parts() -> None:
    parts = [
        {"share": 0.25, "height_mm": 2800, "above": "7"},
        {"share": 0.75, "reason": "missing_floor", "above": "9"},
    ]
    view = {"uprights": {"v1": parts}, "title": "Схема вертикальных конструкций"}
    page = _page(6, [_element("v1", "wall", 10)], view) | {"sheet": {"kind": "vertical"}}
    result = _count(page)
    assert result.total_m3 == pytest.approx(0.25 * 2.8)
    (gap,) = result.not_counted
    assert (gap.elements, gap.area_m2) == (["v1"], pytest.approx(0.75))


def test_unread_pack_is_not_counted_as_one_storey() -> None:
    view = {"tops_mm": [], "reason": "pack_levels_unread", "plates": {"s1": {"mm": 200}}}
    elements = [_element("s1", "slab", 100), _element("bm1", "beam", 5, volume_below_slab_m3=1.0)]
    result = _count(_page(6, elements, view))
    assert result.rows == []
    assert {g.reason for g in result.not_counted} == {"Не прочитаны отметки всех плит пачки этажей"}
    assert [g.candidate_m3 for g in _gaps(result, "slab")] == [None]

    # У вида одного этажа неясна только отметка: справочный объём — одной плиты.
    one = _count(_page(6, elements, view | {"reason": "ambiguous_levels"}))
    assert one.total_m3 is None
    assert [g.candidate_m3 for g in _gaps(one, "slab")] == [pytest.approx(20.0)]


def test_disputed_edge_stairs_and_other_reviews_are_named() -> None:
    elements = [
        _element("e0", "review", 100, reason="slab_unconfirmed"),
        _element("u1", "review", 5, reason="opening_unconfirmed"),
        _element("t1", "stairs", 5),
    ]
    result = _count(_page(6, elements, {"plates": {"e0": {"mm": 200, "confirmed": False}}}))
    assert result.total_m3 is None
    assert {g.kind: g.elements for g in result.not_counted} == {
        "slab": ["e0"],
        "review": ["u1"],
        "stairs": ["t1"],
    }
    # План с вертикалями, но без плиты: пропуск плиты назван, хотя контура нет совсем.
    (gap,) = _gaps(_count(_page(7, [_element("v1", "wall", 10)])), "slab")
    assert (gap.elements, gap.reason) == ([], "Плита на листе не построена")
    # Схема вертикалей плиты и не обещает; заголовок с плитой и совмещённый лист — обещают.
    scheme, plan = "Схема вертикальных элементов", "План платы и схема вертикальных элементов"
    cases = [("vertical", scheme, 0), (None, scheme, 0), ("combined", scheme, 1), (None, plan, 1)]
    for kind, title, count in [*cases, ("vertical", plan, 1)]:
        page = _page(7, [_element("v1", "wall", 10)], {"title": title}) | {"sheet": {"kind": kind}}
        assert len(_gaps(_count(page), "slab")) == count


def test_height_to_the_neighbouring_fill_is_a_separate_row_with_its_basis() -> None:
    elements = [_element("s1", "slab", 100), _element("v1", "vertical", 10)]
    elements.append(_element("v2", "vertical", 10))
    height = {"height_mm": 3000, "above": "7"}
    uprights = {"v1": [height], "v2": [height | {"above_same_fill": True}]}
    view = {"plates": {"s1": {"mm": 200}}, "uprights": uprights}
    result = _count(_page(6, elements, view))
    assert {row.elements[0]: (row.basis, row.volume_m3) for row in result.rows[1:]} == {
        "v1": ("до низа плиты", pytest.approx(3.0)),
        "v2": (
            "до низа плиты, толщина плиты принята по соседней заливке того же пути",
            pytest.approx(3.0),
        ),
    }


def test_thickness_of_the_neighbouring_fill_is_named_in_the_basis() -> None:
    elements = [_element("s1", "slab", 100), _element("s2", "slab", 10)]
    plates = {"s1": {"mm": 200, "source": "label"}, "s2": {"mm": 200, "source": "same_fill"}}
    result = _count(_page(6, elements, {"plates": plates}))
    assert {row.elements[0]: row.basis for row in result.rows} == {
        "s1": "подпись внутри плиты",
        "s2": "толщина принята по соседней заливке того же пути",
    }


@pytest.mark.parametrize(
    ("plate", "volume", "text"),
    [
        ({"mm": 200}, 20.0, "лишняя площадь вошла в объём плиты"),
        ({"mm": None, "reason": "covered_opening"}, None, "плита в объём не вошла"),
    ],
)
def test_uncut_opening_is_named_with_what_happened_to_its_area(
    plate: dict[str, object], volume: float | None, text: str
) -> None:
    elements = [
        _element("s1", "slab", 100),
        _element("u1", "review", 10, reason="covered_opening"),
        _element("u2", "review", 5, reason="opening_unconfirmed"),
    ]
    result = _count(_page(6, elements, {"plates": {"s1": plate}}))
    assert result.total_m3 == (volume and pytest.approx(volume))
    covered, other = _gaps(result, "review")
    assert covered.elements == ["u1"] and text in covered.reason
    assert other.elements == ["u2"] and "в объём не вошли" in other.reason
    assert [g.elements for g in _gaps(result, "slab")] == ([] if volume else [["s1"]])
    assert all(g.reason != cad_sheet_volumes._UNKNOWN for g in result.not_counted)


def test_repeated_place_is_counted_on_the_first_sheet_only() -> None:
    plate = {"plates": {"s1": {"mm": 1000}}, "uprights": {"v1": [{"height_mm": 3000}]}}
    repeats = {"s1": [_repeat(40.0)], "v1": [_repeat(1.0)]}
    elements = [_element("s1", "slab", 100), _element("v1", "vertical", 10)]
    late = plate | {"repeats": repeats, "uprights": {"v1": []}}
    result = _count(_page(10, elements, plate), _page(11, elements, late))
    by_page = [s.volumes_m3 for s in result.sheets]
    assert by_page[0] == pytest.approx({"slab": 100.0, "upright": 3.0})
    assert by_page[1] == pytest.approx({"slab": 60.0})
    slabs = [r for r in result.rows if r.kind == "slab"]
    assert [(r.repeated_m2, r.repeated_sheet) for r in slabs] == [(None, None), (40.0, "10")]
    assert all("листе 10" in g.reason for g in result.not_counted)


def test_repeated_part_of_a_zone_gives_no_correction() -> None:
    # Из плиты вычтено 40 м² повтора, 12 из них — под участком 16 м²: поправка остаётся на 4 м².
    view = {
        "plates": {"s1": {"mm": 200, "zones": [1, 2]}},
        "repeats": {"s1": [_repeat(40.0)], "z1": [_repeat(12.0)], "z2": [_repeat(4.0)]},
    }
    elements = [
        _element("s1", "slab", 100),
        _element("z1", "zone", 40, mm=700),
        _element("z2", "zone", 20, mm=300),
    ]
    result = _count(_page(11, elements, view))
    assert result.volumes_m3 == pytest.approx({"slab": 12.0, "zone": 2.0})
    (gap,) = _gaps(result, "zone")
    assert gap.elements == ["z1", "z2"] and gap.area_m2 == pytest.approx(16.0)
    (zone,) = [r for r in result.rows if r.kind == "zone"]
    assert (zone.repeated_m2, zone.repeated_sheet) == (12.0, "10")


def test_one_storey_of_a_pack_is_taken_away_and_not_the_whole_pack() -> None:
    # Отметка 0 целиком показана листом 10, отметка 7200 — на 25 м² листом 12.
    marks = [_repeat(100.0), _repeat(25.0, sheet="12", top_mm=7200)]
    view = {
        "tops_mm": [0, 3600, 7200],
        "floors": [1, 2, 3],
        "plates": {"s1": {"mm": 200, "zones": [1]}},
        "repeats": {
            "s1": marks,
            "z1": [_repeat(4.0)],
            "bm1": [_repeat(0.25)],
            "bm2": [_repeat(0.1)],
            "v1": [_repeat(1.0)],
        },
        "uprights": {"v1": [{"height_mm": 6800, "above": "13"}]},
    }
    elements = [
        _element("s1", "slab", 100),
        _element("z1", "zone", 20, mm=500),
        _element("bm1", "beam", 5, volume_below_slab_m3=1.0),
        _element("bm2", "beam", 5, volume_below_slab_m3=1.0),
        _element("v1", "vertical", 10),
    ]
    result = _count(_page(11, elements, view))
    # Плита 100 + 75 м²; участок и первая балка — на двух этажах, вторая — ещё на 0,6 своей длины.
    assert result.volumes_m3 == pytest.approx(
        {"slab": 0.2 * 175, "zone": 4 * 0.3 * 2, "beam": 2 + 2.6, "upright": 6.8}
    )
    slabs = [(r.plates, r.area_m2, r.repeated_m2, r.repeated_sheet) for r in result.rows[:2]]
    assert slabs == [(1, 100.0, None, None), (1, 75.0, 25.0, "12")]
    for row in result.rows[:3]:
        thick = ((row.size_mm or 0) - (row.base_mm or 0)) / 1000
        assert row.volume_m3 == pytest.approx((row.area_m2 or 0) * thick * row.plates)
    rest = {r.kind: (r.repeated_m2, r.repeated_sheet) for r in result.rows[3:]}
    assert rest == {"beam": (pytest.approx(0.35), "10"), "upright": (1.0, "10")}
    first, second = _gaps(result, "slab")
    assert (first.area_m2, second.area_m2) == (100, 25)
    assert "листе 10" in first.reason and "листе 12" in second.reason


def test_frame_of_a_capital_without_proof_is_named() -> None:
    elements = [
        _element("s1", "slab", 100),
        _element("1-capital-0", "frame", 5, reason="capital_no_dimension", mm=450),
        _element("1-capital-1", "frame", 5, reason="capital_new_code"),
    ]
    result = _count(_page(6, elements, {"plates": {"s1": {"mm": 200}}}))
    assert result.volumes_m3 == pytest.approx({"slab": 20.0})
    gaps = {g.reason: (g.elements, g.area_m2) for g in _gaps(result, "capital")}
    assert gaps == {
        "Капитель не подтверждена: нет размера": (["1-capital-0"], pytest.approx(0.25)),
        "Капитель не подтверждена": (["1-capital-1"], pytest.approx(0.25)),
    }


def test_notes_of_the_view_do_not_replace_each_other() -> None:
    view = {"plates": {"s1": {"mm": 200}}, "note": "title_differs", "part_note": "part_unknown"}
    (sheet,) = _count(_page(6, [_element("s1", "slab", 100)], view)).sheets
    assert sheet.note is not None
    assert "расходится с заголовком" in sheet.note and "Корпус листа не назван" in sheet.note


def test_title_from_the_stamp_is_named_in_the_note() -> None:
    view = {"plates": {"s1": {"mm": 200}}, "title_source": "stamp", "note": "title_differs"}
    (sheet,) = _count(_page(6, [_element("s1", "slab", 100)], view)).sheets
    assert sheet.note is not None
    assert "из штампа" in sheet.note and "расходится с заголовком" in sheet.note
    disputed = {"plates": {"s1": {"mm": 200}}, "tops_mm": [], "reason": "stamp_disputed"}
    result = _count(_page(6, [_element("s1", "slab", 100)], disputed))
    assert not result.rows and "штамп листа спорит" in result.not_counted[0].reason


@pytest.mark.parametrize(
    ("kind", "code"),
    [
        ("beam", "slab_top_unknown"),
        ("beam", "not_below_slab"),
        ("beam", "no_height"),
        ("unresolved_zone", "no_region"),
    ],
)
def test_every_reason_of_the_engine_has_a_text(kind: str, code: str) -> None:
    result = _count(_page(6, [_element("x1", kind, 5, reason=code)]))
    assert all(g.reason != cad_sheet_volumes._UNKNOWN for g in result.not_counted)
    assert not any(code in g.reason for g in result.not_counted)


@pytest.mark.parametrize("bad", [{"mm": "200"}, {"mm": -200}, {"mm": 200, "top_mm": 1.5}])
def test_bad_field_of_one_view_does_not_drop_the_volume(bad: dict[str, object]) -> None:
    elements = [_element("s1", "slab", 100)]
    pages = [
        _page(6, elements, {"plates": {"s1": bad}}),
        _page(7, elements, {"plates": {"s1": {"mm": 200}}}),
    ]
    result = _count(*pages)
    assert result.total_m3 == pytest.approx(20.0)
    # Маски листа остались, а его счёт отменён с причиной, которая не зовёт повторить разбор.
    (gap,) = result.not_counted
    assert gap.page == 6 and gap.reason == cad_sheet_volumes._FAILED
    assert _count(pages[0]).hold == cad_sheet_volumes._FAILED


def test_grid_at_half_right_angle_is_inside_the_contract() -> None:
    # Движок до v0.24 записывал 45° как −45°.
    axes = {"x_pt": {"1": 1.0}, "y_pt": {"А": 1.0}}
    for tilt in (-45.0, 45.0):
        assert MonolithAxesMeta.model_validate(axes | {"tilt_deg": tilt}).tilt_deg == tilt
    for tilt in (-45.1, 45.1):
        with pytest.raises(ValidationError):
            MonolithAxesMeta.model_validate(axes | {"tilt_deg": tilt})


def test_zone_without_masks_or_a_host_is_not_silently_ignored() -> None:
    elements = [
        _element("1-s1", "slab", 100, view="9.1"),
        _element("1-z2", "zone", 10, mm=300, view="9.1"),
    ]
    view = {"roi": 1, "plates": {"1-s1": {"mm": 200, "zones": [1], "unresolved": [1]}}}
    page = _page(9, elements, view, view_scales={"1.7": SCALE}) | {"scale": None}
    result = _count(page)
    assert result.volumes_m3 == pytest.approx({"slab": 20.0})
    lost, foreign = _gaps(result, "zone")
    assert "2 шт." in lost.reason and lost.elements == ["1-s1"]
    assert foreign.elements == ["1-z2"] and foreign.area_m2 == pytest.approx(1.0)


def test_views_without_scale_or_masks_are_named() -> None:
    plate = {"plates": {"s1": {"mm": 200}}}
    loose = _page(5, [_element("s1", "slab", 100)], plate) | {
        "scale": {"confirmed": False, "mm_per_pt": 100.0}
    }
    skipped = _page(6, [_element("s1", "slab", 100)], plate, view_skipped={"2": "missing_slab"})
    skipped["diagnostics"]["plan_views"]["without_masks"] = ["Схема плиты покрытия"]
    section = {"page": 7, "status": "sheet_kind_unknown", "sheet": {}}
    failed = {"page": 8, "status": "scale_unconfirmed", "sheet": {}}
    hidden = _page(9, [_element("s1", "slab", 100)], plate)
    twice = _page(4, [_element("1-s1", "slab", 100, view="4.1")]) | {"scale": None}
    twice["diagnostics"]["plan_views"] = {"views": [], "unscaled": {"1": "План плиты"}}
    result = _count(twice, loose, skipped, section, failed, hidden, masked={4, 5, 6})
    assert {(g.page, g.reason) for g in result.not_counted} == {
        (4, "Масштаб вида неоднозначен: План плиты"),
        (5, "Масштаб вида не подтверждён"),
        (6, "Схема без контуров: Схема плиты покрытия"),
        (6, "Вид не построен: край плиты не замкнут"),
        (8, "Масштаб листа не подтверждён"),
        (9, "Контуры листа не сохранены: постройте контуры тома заново"),
    }
    assert [s.page for s in result.sheets] == [6]
    assert (result.other_pages, result.unmasked_pages) == ([7], [8, 9])


def test_selected_plan_without_masks_is_a_gap_and_not_another_sheet() -> None:
    """Разрез в счёт не входит, а план без единой маски — пропуск с причиной."""
    unknown = {"status": "sheet_kind_unknown", "sheet": {}}
    region = {"roi": 1, "bounds_norm": [0, 0, 1, 1], "axes": None, "building_axes": {}}
    filtered = _page(4, [])
    failed = _page(5, [], view_fallback="missing_slab:1")
    recognized = _page(6, [], view_fallback="no_view_masks") | unknown
    framed = {"page": 7, **unknown, "diagnostics": {"region_candidates": [region]}}
    skipped = _page(8, [], view_skipped={"1": "missing_slab"}) | unknown
    # Отказ по видам движок пишет и на листах без плана: признаком плана он не служит.
    section = _page(9, [], view_fallback="no_view_masks") | unknown
    pages = (filtered, failed, recognized, framed, skipped, section)
    result = _count(*pages, masked=set(), planned={6})
    empty = "На плане не построено ни одного контура"
    assert [(g.page, g.reason) for g in result.not_counted] == [
        (4, empty),
        (5, f"{empty}: край плиты не замкнут"),
        (6, f"{empty}: тип плана не определён"),
        (7, f"{empty}: тип плана не определён"),
        (8, "Вид не построен: край плиты не замкнут"),
    ]
    assert (result.unmasked_pages, result.other_pages) == ([4, 5, 6, 7, 8], [9])
    assert result.total_m3 is None


def test_masks_of_an_older_engine_are_held_and_not_zeroed() -> None:
    page = _page(6, [_element("s1", "slab", 100)])
    page["diagnostics"] = {}
    result = _count(page)
    assert result.hold is not None and result.total_m3 is None
    assert [g.page for g in result.not_counted] == [6]

    # Отказ сведений на томе и лист прежней публикации рядом с новым — тоже не ноль.
    fresh = _page(7, [_element("s1", "slab", 100)], {"plates": {"s1": {"mm": 200}}})
    mixed = _count(page, fresh)
    assert mixed.hold is None and mixed.total_m3 == pytest.approx(20.0)
    assert [g.page for g in mixed.not_counted] == [6]


def test_broken_ring_drops_the_whole_view() -> None:
    broken = _element("v1", "vertical", 10)
    broken["polygons_pt"][0][0].pop()
    view = {"plates": {"s1": {"mm": 200}}, "uprights": {"v1": [{"height_mm": 3000}]}}
    result = _count(_page(6, [_element("s1", "slab", 100), broken], view))
    assert (result.rows, result.sheets) == ([], [])
    assert [g.reason for g in result.not_counted] == ["Проверьте границы контуров вида"]


def test_plan_views_do_not_change_the_page_dump() -> None:
    page = _page(6, [_element("s1", "slab", 100)])
    old = {**page, "diagnostics": {}}
    data = [
        MonolithPagesFile.model_validate({"generator_version": VERSION, "pages": [p]})
        for p in (page, old)
    ]
    assert data[0].pages[0].diagnostics.plan_views is not None
    assert data[0].model_dump_json() == data[1].model_dump_json()


def test_excel_repeats_the_rows_gaps_and_total_of_the_sheets() -> None:
    elements = [
        _element("s1", "slab", 100, _ring(10, 10, 10)),
        _element("z1", "zone", 20, mm=500, plate_mm=200, label_pt=[1, 2, 3, 4]),
        _element("v1", "vertical", 10),
    ]
    view = {
        "note": "title_levels_left",
        "plates": {"s1": {"mm": 200, "source": "label", "zones": [1]}},
        "uprights": {"v1": [{"height_mm": 3400, "above": "7"}]},
    }
    gap = {"plates": {"s1": {"mm": None, "reason": "no_label", "candidate_mm": 300}}}
    section = {"page": 9, "status": "sheet_kind_unknown", "sheet": {}}
    counted = _count(
        _page(6, elements, view),
        _page(7, [_element("s1", "slab", 100)], gap),
        _page(8, []),
        section,
    )
    old = _page(6, [_element("s1", "slab", 100)])
    old["diagnostics"] = {}
    held = _count(old)

    def estimate(sheets: CadSheetVolumesRead | None) -> CadSlabEstimateRead:
        return CadSlabEstimateRead(
            revision_id=uuid.uuid4(),
            job_id=uuid.uuid4(),
            source_sha256="b" * 64,
            inputs_sha256=SHA,
            mode="single_plan",
            accepted=False,
            rows=[],
            excluded={},
            subtotal_m3=None,
            sheet_volumes=sheets,
        )

    parts = [("Том 1.pdf", estimate(counted)), ("Том 2.pdf", estimate(held))]
    book = load_workbook(BytesIO(cad_slab_export.workbook(parts)))
    lines = list(book["Черновик по контурам КР"].iter_rows(min_row=2, values_only=True))
    cells = [line for line in lines if line[0] is not None]
    done = [c for c in cells if c[2] == "Посчитано"]
    assert [(c[1], c[5], c[6], c[7], c[8], c[9], c[10]) for c in done] == [
        (r.view, ", ".join(r.elements), r.area_m2, r.size_mm, r.base_mm, r.plates, r.volume_m3)
        for r in counted.rows
    ]
    assert {c[3] for c in done} == {"Плита", "Участок", "Стены и колонны"}
    lost = [c for c in cells if c[0] == 1 and c[2] == "Не посчитано"]
    assert [(c[1], c[4], c[13], c[14]) for c in lost] == [
        (g.view, g.reason, g.candidate_mm, g.candidate_m3) for g in counted.not_counted
    ]
    # Справочное не попадает ни в толщину, ни в объём, ни в итог.
    assert lost and all(c[7] is None and c[10] is None and c[15] is None for c in lost)
    totals = {c[3]: c[15] for c in cells if c[0] == 1 and c[2] == "Итог"}
    assert totals["Том"] == pytest.approx(counted.total_m3)
    assert math.fsum(c[10] for c in done) == pytest.approx(counted.total_m3)
    assert [c[4] for c in cells if c[2] == "Замечание"] == [counted.sheets[0].note]
    # Прежний движок: причина вместо строк и нуля.
    assert [c[2:5] for c in cells if c[0] == 2] == [("Не посчитано", "Том", held.hold)]
    assert any("Черновик по контурам КР" in str(line[1]) for line in lines if line[0] is None)
    summary = list(book["Предварительно"].iter_rows(min_row=2, max_row=3, values_only=True))
    assert [row[17] for row in summary] == [pytest.approx(counted.total_m3), None]
    # Листы без масок и без плана названы, непосчитанное видно в сводке: сумма — не весь том.
    assert [(c[2], c[3], c[4]) for c in cells if c[2] in ("Без контуров", "Без плана")] == [
        ("Без контуров", "Листы", "Планы без единого контура: 8"),
        ("Без плана", "Листы", "Разрезы, узлы, общие данные: 9"),
    ]
    header = next(book["Предварительно"].iter_rows(max_row=1, values_only=True))
    assert header[18] == "Не посчитано по листам КР, мест"
    assert [row[18] for row in summary] == [len(counted.not_counted), None]

    # Расчёта по листам нет — нет и листа книги.
    bare = load_workbook(BytesIO(cad_slab_export.workbook([("Том.pdf", estimate(None))])))
    assert "Черновик по контурам КР" not in bare.sheetnames
    assert bare["Предварительно"]["S2"].value is None


def test_walls_at_openings_are_counted_as_uprights() -> None:
    wall, edge = _element("c1", "core_candidate", 10), _element("p1", "perimeter_review", 5)
    view = {"uprights": {"c1": [{"height_mm": 3000, "above": "6"}]}, "source": "table"}
    result = _count(_page(5, [wall, edge], view))
    assert [(r.kind, r.elements, r.volume_m3) for r in result.rows] == [("upright", ["c1"], 3.0)]
    assert [g.elements for g in _gaps(result, "review")] == [["p1"]]
