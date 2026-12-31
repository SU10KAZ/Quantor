"""Границы расхождений и причины отказа сверки АР с КР на синтетических планах."""

from __future__ import annotations

from dataclasses import replace

import pytest

from app.services import plan_raster
from app.services.axes_proof import Line
from app.services.cad_sheet_axes import AmbiguousError, SkipError, Tear
from app.services.monolith_compare import ArSheet, Comparison, Excess, Fit, Seated, Spot, compare
from app.services.monolith_doubts import hold_reason_for_doubt
from app.services.monolith_pairs import (
    HoldReason,
    Pairs,
    hold_reason_for_fit_error,
    hold_reasons_for_pair,
)
from tests.monolith_source_fixtures import ar_floor, ar_sheet, kr_page, kr_views, ring


def test_previous_positional_constructors() -> None:
    sheet = ArSheet("a", (), (), None, None, (), False)
    spot = Spot(0.01, None)
    side = Excess(0.01, 1, 0.01, (spot,), 0.0)
    old = Comparison(1, 1, side, side, None, None, 0, 0, 0, (), 0, 0, None, False, None, 0)

    assert sheet.to_sheet_pt is None and sheet.page_size_pt is None
    assert spot.bbox_mm is None
    assert old.strays == ()


def test_spot_boxes_use_component_edges_in_building_mm() -> None:
    # Два прямоугольника касаются углом, третий стоит отдельно.
    sheet = ar_sheet(((-600, -240, -400, -40), (-400, -40, -300, 60), (200, 200, 300, 400)))
    joined, separate = compare(sheet, ()).ar_only.largest

    assert joined.bbox_mm == (-600, -240, -300, 60)
    assert separate.bbox_mm == (200, 200, 300, 400)


def test_box_is_clipped_by_the_other_sheet_and_tolerance() -> None:
    sheet = ar_sheet(((0, 0, 150, 800),))
    upright = plan_raster.fill([[ring((0, 0, 300, 800))]])
    view = Seated((), False, {}, upright, plan_raster.Mask(0), 0, None)
    (spot,) = compare(sheet, (view,)).kr_only.largest

    assert spot.bbox_mm == pytest.approx((200, 0, 300, 800), abs=plan_raster.STEP_MM)


def _axis(label: str, x: float, confirmed: bool = True) -> Line:
    return Line(label, (x, 0), (x, 1), confirmed)


def _view(*lines: Line) -> Seated:
    return Seated(lines, True, {}, plan_raster.Mask(0), plan_raster.Mask(0), 0, None)


def test_all_confirmed_strays_and_previous_maximum_on_tie() -> None:
    sheet = replace(ar_sheet(), lines=tuple(_axis(k, 0, k != "7") for k in "1234567"))
    first = _view(_axis("1", 40), _axis("2", 25), _axis("4", -70))
    second = _view(_axis("3", 70), _axis("5", 100, False), _axis("6", 150), _axis("7", 200))

    for views in ((first, second), (second, first)):
        result = compare(sheet, views, lambda label: label != "6")
        assert result.strays == (("3", 70), ("4", 70), ("1", 40))
        assert result.stray == ("4", 70)


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (AmbiguousError("Два места"), HoldReason.AXES_AMBIGUOUS_SEAT),
        (SkipError("Общих марок осей 2, нужно не меньше 3"), HoldReason.AXES_TOO_FEW),
        (
            SkipError("Общие марки осей только по одной стороне сетки"),
            HoldReason.AXES_ONE_DIRECTION,
        ),
        (
            SkipError("Общие марки осей не сходятся в допуске 25 мм"),
            HoldReason.AXES_RESIDUAL_EXCEEDED,
        ),
        (SkipError("Сошлось марок осей 5 из 11 общих"), HoldReason.AXES_RESIDUAL_EXCEEDED),
        (SkipError("Масштаб вида не подтверждён"), HoldReason.SCALE_UNCONFIRMED),
        (SkipError("На виде сетки нескольких корпусов: 2"), HoldReason.MULTIPLE_CORPS_ON_VIEW),
        (SkipError("Неподдерживаемый поворот"), HoldReason.UNSUPPORTED_ROTATION),
        (plan_raster.PlanSizeError("Габарит"), HoldReason.INVALID_PLAN_EXTENT),
    ],
)
def test_fit_error_codes(error: SkipError | plan_raster.PlanSizeError, reason: HoldReason) -> None:
    assert hold_reason_for_fit_error(error) is reason


def test_pair_levels_and_axes_are_checked_on_each_side() -> None:
    floor = ar_floor()
    (view,) = kr_views(kr_page())
    pairs = Pairs([floor])
    assert hold_reasons_for_pair(floor, view, pairs) == ()
    assert hold_reasons_for_pair(replace(floor, level_mm=None), view, pairs) == (
        HoldReason.LEVEL_MISSING_AR,
    )
    assert hold_reasons_for_pair(floor, replace(view, levels_mm=()), pairs) == (
        HoldReason.LEVEL_MISSING_KR,
    )
    ar = replace(floor, axes_confirmed=False)
    kr = replace(view, flagged=None)
    assert hold_reasons_for_pair(ar, kr, pairs) == (
        HoldReason.AXES_UNCONFIRMED_AR,
        HoldReason.AXES_UNCONFIRMED_KR,
    )


def test_tear_is_held_before_comparison() -> None:
    floor = ar_floor()
    (view,) = kr_views(kr_page())
    pairs = Pairs([floor])
    fit = pairs.fit(floor.sheet, view)
    assert isinstance(fit, Fit)
    tear = Tear((1, 0), 100, 200, (500, 0), ("1",))
    pairs.fits[floor.sheet.key, view.key] = replace(fit, seat=replace(fit.seat, tear=tear))

    assert hold_reasons_for_pair(floor, view, pairs) == (HoldReason.SHEET_TEAR_AMBIGUOUS,)


def test_coverage_and_shared_axes_use_the_comparison() -> None:
    floor = ar_floor()
    (view,) = kr_views(kr_page())
    pairs = Pairs([floor])
    result = pairs.compare(floor, (view,))
    assert isinstance(result, Comparison)
    assert result.stray is None and result.strays == ()
    limit = replace(result, ar_monolith_m2=10, uncovered_m2=1)
    assert hold_reasons_for_pair(floor, view, pairs, limit) == ()
    partial = replace(limit, uncovered_m2=1.01, axes_shared=True, axes_confirmed=False, lost=1)
    assert hold_reasons_for_pair(floor, view, pairs, partial) == (
        HoldReason.AXES_SHARED_WITH_OTHER_BUILDING,
        HoldReason.SHEET_TEAR_AMBIGUOUS,
        HoldReason.PARTIAL_SHEET_COVERAGE,
    )


def test_unread_sheet_and_volume_can_hide_the_correct_floor() -> None:
    floor = ar_floor()
    (view,) = kr_views(kr_page())
    unread = replace(view, key="u", view=None, levels_mm=(), problem="Масштаб вида не подтверждён")
    pairs = Pairs([floor])
    assert hold_reasons_for_pair(floor, unread, pairs) == (
        HoldReason.SCALE_UNCONFIRMED,
        HoldReason.UNREAD_KR_SHEET_OR_VOLUME,
    )
    reason = HoldReason.UNREAD_KR_SHEET_OR_VOLUME
    assert hold_reason_for_doubt(floor, (), (unread,), pairs) is reason
    by_level = (replace(view, floors=(), hints=()),)
    incomplete = Pairs([floor], unread_volumes=("v",))
    assert hold_reason_for_doubt(floor, by_level, by_level, incomplete) is reason
    assert hold_reason_for_doubt(floor, (view,), (view, unread), incomplete) is None


def test_wrong_floor_and_twin_section_are_distinct_doubts() -> None:
    floor = ar_floor()
    twin = ar_floor(ar_sheet(key="b"), key="b", group_key="b", group_label="Б")
    views = kr_views(kr_page())
    pairs = Pairs([floor, twin])
    assert hold_reason_for_doubt(floor, views, views, pairs) is HoldReason.TWIN_SECTION_AMBIGUOUS
    other = replace(floor, number=4)
    assert hold_reason_for_doubt(other, views, views, pairs) is HoldReason.FLOOR_IDENTITY_CONFLICT
