"""Пропуски вертикали: разница высот и каждая причина неизвестной части названы."""

from __future__ import annotations

from itertools import permutations

import pytest

from app.contracts.cad_monolith import MonolithPageFile
from app.contracts.cad_slab_preview import CadSheetFloorRead, CadSheetVerticalRead
from app.services import cad_sheet_axes, cad_sheet_bodies
from tests.test_cad_sheet_building import _axes, _element, _page, _plan

Part = dict[str, object]

LOWEST = "Части разной высоты: стена или колонна поставлена по меньшей"
BARE = "У части стены или колонны высота не подтверждена. "
NO_THICKNESS = BARE + "Не определена толщина плиты над стеной или колонной"
NO_PLATE = BARE + "Плита следующего уровня не построена"

HALVES: list[Part] = [{"share": 0.5, "height_mm": 2600}, {"share": 0.5, "height_mm": 2800}]
TWO_REASONS: list[Part] = [
    {"share": 0.2, "height_mm": 2800},
    {"share": 0.2, "height_mm": 2600},
    {"share": 0.2, "reason": "above_thickness_unknown"},
    {"share": 0.4, "reason": "above_plate_missing"},
]


def _build(
    *uprights: list[Part],
) -> tuple[cad_sheet_bodies.Built, CadSheetFloorRead, list[CadSheetVerticalRead]]:
    """Один этаж без плит: каждая вертикаль — колонна 1 м² со своими частями."""
    parts = {f"v{number}": item for number, item in enumerate(uprights, 1)}
    page = MonolithPageFile.model_validate(
        _page(
            1,
            axes=_axes(),
            elements=[_element(key, "column") for key in parts],
            plan=_plan(plates={}, uprights=parts),
        )
    )
    plans = page.diagnostics.plan_views
    assert plans is not None
    (plan,) = plans.views
    view = cad_sheet_axes.sheet_view(page, plan, "1")
    built = cad_sheet_bodies.build(view, cad_sheet_axes.anchor_seat(view), "volume")
    assert not built.skipped
    (floor,) = built.floors
    return built, floor, built.verticals[floor.verticals or ""]


def test_equal_heights_leave_no_gap() -> None:
    parts: list[Part] = [{"share": 0.5, "height_mm": 2800}, {"share": 0.5, "height_mm": 2800}]
    built, floor, (vertical,) = _build(parts)
    assert built.verticals_m3 == pytest.approx(2.8)
    assert floor.vertical_gaps == []
    assert (vertical.height_mm, vertical.height_note) == (2800, None)


def test_different_heights_name_the_missing_volume() -> None:
    built, floor, (vertical,) = _build(HALVES)
    assert built.verticals_m3 == pytest.approx(2.6)
    (gap,) = floor.vertical_gaps
    assert (gap.reason, gap.count) == (LOWEST, 1)
    assert gap.volume_gap_m3 == pytest.approx(0.1)
    assert (vertical.height_mm, vertical.height_note) == (2600, LOWEST)


def test_gaps_of_one_floor_are_summed_by_reason() -> None:
    built, floor, verticals = _build(HALVES, HALVES)
    assert len(verticals) == 2
    assert built.verticals_m3 == pytest.approx(5.2)
    (gap,) = floor.vertical_gaps
    assert (gap.reason, gap.count) == (LOWEST, 2)
    assert gap.volume_gap_m3 == pytest.approx(0.2)


def test_tiny_unknown_part_keeps_its_reason() -> None:
    parts: list[Part] = [
        {"share": 0.9999, "height_mm": 2800},
        {"share": 0.0001, "reason": "above_plate_missing"},
    ]
    built, floor, (vertical,) = _build(parts)
    assert built.verticals_m3 == pytest.approx(0.9999 * 2.8)
    (gap,) = floor.vertical_gaps
    assert (gap.reason, gap.count, gap.volume_gap_m3) == (NO_PLATE, 1, None)
    # Доля в пределах округления движка: сечение считается целым, но причина названа.
    assert (vertical.counted_share, vertical.height_note) == (None, NO_PLATE)


def test_same_reason_of_several_parts_is_named_once() -> None:
    parts: list[Part] = [
        {"share": 0.5, "height_mm": 2800},
        {"share": 0.25, "reason": "above_plate_missing"},
        {"share": 0.25, "reason": "above_plate_missing"},
    ]
    _, floor, (vertical,) = _build(parts)
    (gap,) = floor.vertical_gaps
    assert (gap.reason, gap.count, gap.volume_gap_m3) == (NO_PLATE, 1, None)
    assert vertical.height_note == NO_PLATE


@pytest.mark.parametrize("order", list(permutations(range(len(TWO_REASONS)))))
def test_every_unknown_reason_survives_any_order_of_parts(order: tuple[int, ...]) -> None:
    built, floor, (vertical,) = _build([TWO_REASONS[i] for i in order])
    assert built.verticals_m3 == pytest.approx(1.04)
    assert vertical.height_mm == 2600
    assert vertical.counted_share == pytest.approx(0.4)

    lowest, *unknown = floor.vertical_gaps
    assert (lowest.reason, lowest.count) == (LOWEST, 1)
    assert lowest.volume_gap_m3 == pytest.approx(0.04)
    assert [(gap.reason, gap.count, gap.volume_gap_m3) for gap in unknown] == [
        (NO_THICKNESS, 1, None),
        (NO_PLATE, 1, None),
    ]
    assert vertical.height_note == ". ".join([LOWEST, NO_THICKNESS, NO_PLATE])
