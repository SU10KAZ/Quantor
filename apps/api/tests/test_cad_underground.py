"""Подземная гидроизоляция (ADR-0073): площади частей по калибровке, отметкам и размерам."""

from __future__ import annotations

import math
import uuid
from typing import Any

import pytest

from app.contracts.cad_underground_params import SlopeRow
from app.services.cad_underground_geometry import slope_extra_mm2
from app.services.cad_zones import PageScale
from tests.cad_underground_support import (
    SCALE,
    SHEET,
    box,
    codes,
    facade,
    ledger,
    marks,
    only,
    page_scale,
    part,
    settings,
    yard,
)

LINE = [(10.0, 10.0), (30.0, 10.0)]


def test_slab_is_measured_by_the_calibration() -> None:
    slab = only(part({"kind": "slab"}, box(10, 10, 40, 30)))
    assert slab.area_m2 == pytest.approx(600)
    assert slab.reasons == [] and slab.counted
    # Длины и высоты у плиты нет: это не ноль.
    assert slab.length_m is None and slab.height_mean_m is None and slab.cut_m2 is None


@pytest.mark.parametrize(
    ("params", "area", "height"),
    [
        ({"kind": "step", "height_mm": 400}, 8, 0.4),
        ({"kind": "edge", "height_mm": 600}, 12, 0.6),
        ({"kind": "shelf", "width_mm": 1500}, 30, None),
        ({"kind": "deck_step", "height_start_mm": 0, "height_end_mm": 1000}, 10, 0.5),
    ],
)
def test_line_parts(params: dict[str, Any], area: float, height: float | None) -> None:
    found = only(part(params, LINE))
    assert found.length_m == pytest.approx(20)
    assert found.area_m2 == pytest.approx(area)
    assert found.height_mean_m == (None if height is None else pytest.approx(height))


def test_facade_wall_goes_to_the_ground_and_above_it() -> None:
    # Земля -0,5 и -1,5 от нуля, низ -4, заведение 0,3: высота 3,8 -> 2,8 м.
    wall = only(part(facade(((0, 99_500), (20, 98_500))), LINE))
    assert wall.area_m2 == pytest.approx(3.3 * 20)
    assert (wall.height_max_m, wall.height_min_m) == (pytest.approx(3.8), pytest.approx(2.8))
    assert wall.raise_m2 == pytest.approx(6)
    assert wall.ground_gap_m == pytest.approx(10)


def test_marks_outside_the_line_still_make_the_slope() -> None:
    # Отметки углов на 10 м дальше концов участка: на концах - промежуточные значения.
    wall = only(part(facade(((-10, 100_000), (30, 96_000))), LINE))
    assert (wall.height_max_m, wall.height_min_m) == (pytest.approx(3.3), pytest.approx(1.3))
    # За единственной отметкой земля ровная.
    assert only(part(facade(((5, 99_000),)), LINE)).area_m2 == pytest.approx(3.3 * 20)


def test_ground_follows_a_broken_line() -> None:
    # Отметка в середине ломаной: 20 м по одной стороне и 10 м по другой.
    points = [*LINE, (30.0, 20.0)]
    wall = only(part(facade(((0, 99_000), (20, 100_000), (30, 100_000))), points))
    assert wall.length_m == pytest.approx(30)
    assert wall.area_m2 == pytest.approx(20 * (3.3 + 4.3) / 2 + 10 * 4.3)


@pytest.mark.parametrize("location", ["yard", "ramp", "roof_strip"])
def test_wall_below_a_deck_has_no_raise(location: str) -> None:
    params = {"kind": "wall", "location": location, "top": marks((0, -1000), (20, -2000))}
    wall = only(part(params, LINE))
    assert wall.area_m2 == pytest.approx(2.5 * 20)
    assert wall.raise_m2 == 0 and wall.ground_gap_m is None
    # Свой низ сильнее верха плиты объекта.
    assert only(part(params | {"bottom_mm": -3000}, LINE)).area_m2 == pytest.approx(1.5 * 20)


def test_yard_wall_has_no_raise_at_doors() -> None:
    # От плиты -1,5 до земли -0,5 и выше на 0,3: 1,3 м; у дверей заведения нет.
    doors = [{"width_mm": 1000, "count": 2}, {"width_mm": 2000, "count": 1}]
    wall = only(part(yard(doors=doors), LINE))
    assert wall.doors_m2 == pytest.approx(4 * 0.3)
    assert wall.raise_m2 == pytest.approx(16 * 0.3)
    assert wall.area_m2 == pytest.approx(1.3 * 20 - 1.2)


def _slope(**extra: Any) -> SlopeRow:
    row = {"shape": "rect", "length_mm": 4000, "width_mm": 3000, "depth_mm": 500, "count": 1}
    return SlopeRow.model_validate(row | {"angle_deg": 45} | extra)


def test_slopes_add_only_what_the_plan_does_not_have() -> None:
    share = math.sqrt(2) - 1
    # Скос 45 градусов: заложение равно глубине, кайма по четырём сторонам.
    assert slope_extra_mm2(_slope()) == pytest.approx((4 * 3 - 3 * 2) * share * 1e6)
    narrow = _slope(length_mm=3000, width_mm=2000, size_at="narrow")
    assert slope_extra_mm2(narrow) == pytest.approx(slope_extra_mm2(_slope()))
    # Отвесная грань вся идёт в прибавку: в плане её нет.
    assert slope_extra_mm2(_slope(angle_deg=90)) == pytest.approx(14 * 0.5 * 1e6)
    strip = _slope(shape="strip", width_mm=None, length_mm=10_000, count=3)
    assert slope_extra_mm2(strip) == pytest.approx(3 * 10 * 0.5 * share * 1e6)
    upright = _slope(shape="strip", width_mm=None, length_mm=10_000, angle_deg=90)
    assert slope_extra_mm2(upright) == pytest.approx(10 * 0.5 * 1e6)


def test_slope_part_sums_its_rows_and_needs_no_sheet() -> None:
    rows = [_slope(angle_deg=90).model_dump(), _slope(angle_deg=90, count=2).model_dump()]
    found = only(part({"kind": "slope", "rows": rows}))
    assert found.rows_m2 == [pytest.approx(7), pytest.approx(14)]
    assert found.area_m2 == pytest.approx(21)
    assert found.sheet is None and found.counted


def test_doors_with_places_are_the_same_as_without() -> None:
    placed = [{"width_mm": 1000, "count": 1, "at_mm": at} for at in (0, 5000)]
    wall = only(part(yard(doors=placed), LINE))
    assert wall.doors_m2 == pytest.approx(2 * 0.3)
    # Дверь за концом стены.
    beyond = [{"width_mm": 1000, "count": 1, "at_mm": 21_000}]
    assert only(part(yard(doors=beyond), LINE)).reasons == ["doors_too_wide"]


def test_step_of_the_deck_may_be_longer_than_a_kilometre() -> None:
    # Лист 10 на 10 км: длина участка больше предела, до которого человек вводит отметки.
    scale = page_scale("10000")
    params = {"kind": "deck_step", "height_start_mm": 0, "height_end_mm": 1000}
    found = only(part(params, LINE, scale=scale), scales={SHEET: scale})
    assert found.length_m == pytest.approx(2000)
    assert found.area_m2 == pytest.approx(1000)


@pytest.mark.parametrize(
    ("params", "of", "reason"),
    [
        ({"kind": "step"}, {}, "size_missing"),
        ({"kind": "edge"}, {}, "size_missing"),
        ({"kind": "shelf"}, {}, "size_missing"),
        ({"kind": "deck_step", "height_start_mm": 500}, {}, "size_missing"),
        ({"kind": "slope"}, {}, "rows_missing"),
        (facade(), {"zero_abs_mm": None}, "zero_missing"),
        (facade(), {"raise_mm": None}, "raise_missing"),
        (facade(), {"slab_top_mm": None}, "bottom_missing"),
        (facade(()), {}, "ground_missing"),
        ({"kind": "wall", "location": "yard"}, {}, "top_missing"),
        (yard(deck=[]), {}, "bottom_missing"),
        (yard(ground=[]), {}, "ground_missing"),
        (yard(), {"zero_abs_mm": None}, "zero_missing"),
        # Земля ниже верха плиты хотя бы в одной точке.
        (facade(((0, 99_500), (20, 95_000))), {}, "height_negative"),
        (yard(doors=[{"width_mm": 3000, "count": 7}]), {}, "doors_too_wide"),
        # Земля ниже плиты двора: осталось бы заведение по воздуху, а двери дали бы минус.
        (
            yard(ground=marks((0, 98_250)), doors=[{"width_mm": 9000, "count": 2}]),
            {},
            "ground_below_bottom",
        ),
        (facade(((0, 99_500), (20, 95_800))), {}, "ground_below_bottom"),
        # Верх равен низу по всей длине.
        ({"kind": "wall", "location": "yard", "top": marks((0, -4000))}, {}, "height_negative"),
    ],
)
def test_missing_input_is_named_and_is_not_zero(
    params: dict[str, Any], of: dict[str, Any], reason: str
) -> None:
    drawn = [] if params["kind"] == "slope" else LINE
    sheet = ledger(part(params, drawn), of=settings(**of))
    (found,) = sheet.parts
    assert found.reasons == [reason]
    assert found.area_m2 is None and not found.counted
    assert sheet.totals.accepted is None and sheet.totals.left_out == 1
    assert "part_undefined" in codes(sheet) and sheet.incomplete


def test_part_without_a_source_shows_no_area() -> None:
    for item in (
        part({"kind": "slab"}, box(10, 10, 40, 30), source_note=""),
        part({"kind": "slope", "rows": [_slope().model_dump()]}, source_note=""),
    ):
        found = only(item)
        assert found.reasons == ["source_missing"]
        assert found.area_m2 is None and found.rows_m2 == [] and not found.counted


def test_sheet_without_scale_or_geometry_measures_nothing() -> None:
    slab = part({"kind": "slab"}, box(10, 10, 40, 30))
    unscaled = only(slab, scales={SHEET: PageScale(SCALE.geometry, None)})
    assert unscaled.reasons == ["calibration_missing"] and unscaled.area_m2 is None
    unread = only(slab, scales={SHEET: PageScale(None, None)})
    assert unread.reasons == ["geometry_missing"] and unread.area_m2 is None


def test_new_calibration_is_shown_but_waits_for_a_person() -> None:
    slab = part({"kind": "slab"}, box(10, 10, 40, 30))
    sheet = ledger(slab, scales={SHEET: page_scale("200")})
    (found,) = sheet.parts
    assert found.reasons == ["calibration_changed"] and not found.counted
    assert found.area_m2 == pytest.approx(2400)
    assert sheet.totals.accepted is None
    # Часть сохранили до калибровки: она тоже ждёт подтверждения.
    early = part({"kind": "slab"}, box(10, 10, 40, 30), calibration_id=None)
    assert only(early).reasons == ["calibration_changed"]


def test_spoiled_contour_is_not_measured() -> None:
    found = only(part({"kind": "slab"}, [(10, 10), (40, 30), (40, 10), (10, 30)]))
    assert found.reasons == ["geometry_invalid"] and found.area_m2 is None


# --------------------------------------------------------------------------- итоги


def test_totals_split_accepted_assumed_and_the_rest() -> None:
    edge = {"kind": "edge", "height_mm": 1000}
    sheet = ledger(
        part({"kind": "slab"}, box(10, 10, 40, 30)),
        part(edge, LINE),
        part(edge, [(10, 30), (40, 30)], assumption=True),
        part(edge, [(10, 50), (20, 50)], decision=None),
        part(edge, [(10, 60), (15, 60)], decision="excluded"),
        part(edge, [(10, 70), (15, 70)], template_id=None),
        part({"kind": "edge"}, [(10, 80), (15, 80)]),
    )
    totals = sheet.totals
    assert totals.accepted is not None and totals.assumption is not None
    assert (totals.accepted.parts, totals.accepted.area_m2) == (4, pytest.approx(655))
    # Допущение - часть принятого, а не сверх него.
    assert (totals.assumption.parts, totals.assumption.area_m2) == (1, pytest.approx(30))
    assert totals.no_template is not None and totals.no_template.area_m2 == pytest.approx(5)
    assert totals.unreviewed is not None and totals.unreviewed.area_m2 == pytest.approx(10)
    assert totals.excluded is not None and totals.excluded.area_m2 == pytest.approx(5)
    assert totals.left_out == 1
    kinds = {row.kind: row for row in totals.by_kind}
    assert list(kinds) == ["slab", "edge"]
    accepted = kinds["edge"].accepted
    assert accepted is not None and accepted.area_m2 == pytest.approx(55)
    assert kinds["slab"].assumption is None and kinds["edge"].left_out == 1
    assert {"unreviewed", "no_template", "part_undefined"} <= codes(sheet)
    assert sheet.incomplete


def test_unknown_area_makes_the_sum_unknown() -> None:
    sheet = ledger(
        part({"kind": "edge"}, LINE, decision=None),
        part({"kind": "edge", "height_mm": 500}, [(10, 50), (20, 50)], decision=None),
    )
    assert sheet.totals.unreviewed is not None
    assert (sheet.totals.unreviewed.parts, sheet.totals.unreviewed.area_m2) == (2, None)


def test_empty_object_is_not_zero_and_not_a_problem() -> None:
    sheet = ledger()
    assert sheet.totals.accepted is None and sheet.totals.by_kind == []
    assert sheet.warnings == [] and not sheet.incomplete


def test_deleted_template_leaves_the_part_without_a_name() -> None:
    found = only(part({"kind": "slab"}, box(10, 10, 40, 30), template_id=uuid.uuid4()))
    assert found.template_name is None and found.counted
