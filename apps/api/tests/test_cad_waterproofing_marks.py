"""Марки без грани, новые замечания движка, другой вид страницы, план без марок (ADR-0072)."""

from __future__ import annotations

from typing import Any

import pytest

from app.contracts.cad_constructions import CadSheetFloorTitle, WallsDocument
from app.services.cad_waterproofing_rooms import is_floor_plan
from tests.cad_waterproofing_support import (
    BATH,
    KITCHEN,
    LAUNDRY,
    SHOP,
    ZONE,
    block,
    codes,
    decision,
    link,
    manual,
    mark,
    room,
    sheet_of,
    skip,
    template,
)

KITCHEN_MARK = mark("т-3", "Кухня-столовая", (11_000, -5000))
WC_MARK = mark("т-0", "С/У")
SAMPLE = mark("т-0", "С/У", (38_000, -2000), reason="outside_view")
CORNER = (7000.0, -3000.0, 9000.0, -1000.0)


# --------------------------------------------------------------- кухня целиком без грани


def test_kitchen_mark_waits_for_its_zone() -> None:
    before = sheet_of(block(marks_unplaced=[KITCHEN_MARK]))
    (item,) = before.unplaced
    assert item.whole_kitchen and item.unresolved and item.covered_by is None
    assert codes(before) == {"kitchen_zone_missing": [item.id]} and before.incomplete

    # Зона в углу кухни точку марки не накрывает: закрывает марку только явная связь.
    loose = manual(CORNER, room_class="kitchen", auto_class="kitchen")
    assert codes(sheet_of(block(marks_unplaced=[KITCHEN_MARK]), [loose]))[
        "kitchen_zone_missing"
    ] == [item.id]
    bound = manual(CORNER, room_class="kitchen", auto_class="kitchen", **link((11_000, -5000)))
    after = sheet_of(block(marks_unplaced=[KITCHEN_MARK]), [bound])
    assert after.unplaced[0].covered_by == f"manual-{bound.id}"
    assert not after.unplaced[0].unresolved and "kitchen_zone_missing" not in codes(after)
    assert after.rooms[0].linked_mark_id == item.id


def test_found_zone_closes_its_kitchen_mark() -> None:
    """Кухня без грани, но её зону движок нашёл: обводить нечего. Ложную зону сняли - снова надо."""
    zone = ZONE | {"mark": KITCHEN_MARK["mark"], "section_title": KITCHEN_MARK["section_title"]}
    found = sheet_of(block(zone, marks_unplaced=[KITCHEN_MARK]))
    assert found.unplaced[0].covered_by == zone["id"] and not found.unplaced[0].unresolved
    assert set(codes(found)) == {"unreviewed"}

    dropped = sheet_of(block(zone, marks_unplaced=[KITCHEN_MARK]), [decision(zone, "excluded")])
    assert dropped.unplaced[0].unresolved and "kitchen_zone_missing" in codes(dropped)

    # Две кухни с одним номером: чья зона - неизвестно. Зона другой квартиры марку не закрывает.
    twin = KITCHEN_MARK | {"mark_mm": [30_000.0, -5000.0]}
    twins = sheet_of(block(zone, marks_unplaced=[KITCHEN_MARK, twin]))
    other = sheet_of(block(zone | {"mark": "т-9"}, marks_unplaced=[KITCHEN_MARK]))
    assert all(item.unresolved for item in [*twins.unplaced, *other.unplaced])


def test_only_a_kitchen_zone_closes_a_kitchen_mark() -> None:
    """Санузел, обведённый поверх марки кухни или привязанный к ней, зоны не заменяет."""
    over = manual((10_000, -6000, 12_000, -4000), **link((11_000, -5000)))
    sheet = sheet_of(block(marks_unplaced=[KITCHEN_MARK]), [over])
    assert sheet.unplaced[0].covered_by is None and "kitchen_zone_missing" in codes(sheet)


def test_link_outlives_a_new_run_that_renumbers_marks() -> None:
    bound = manual(CORNER, room_class="kitchen", auto_class="kitchen", **link((11_000, -5000)))
    moved = KITCHEN_MARK | {"mark_mm": [11_000.4, -5000.3]}
    sheet = sheet_of(block(marks_unplaced=[WC_MARK, moved]), [bound])
    assert [(m.covered_by is not None, m.unresolved) for m in sheet.unplaced] == [
        (False, True),
        (True, False),
    ]
    # Кухня получила грань: связь больше не нужна, зона ищется внутри грани.
    faced = sheet_of(block(KITCHEN), [bound])
    assert "kitchen_zone_missing" not in codes(faced) and faced.lost_decisions == 0
    assert faced.rooms[0].linked_mark_id is None


# --------------------------------------------------------------- «не считать» марку


@pytest.mark.parametrize("item", [WC_MARK, KITCHEN_MARK, mark("т-9", "Хамам")])
def test_skipped_mark_no_longer_makes_the_sheet_incomplete(item: dict[str, Any]) -> None:
    rooms = block(status="partial", marks_unplaced=[item])
    assert sheet_of(rooms).incomplete
    sheet = sheet_of(rooms, [skip(item)])
    (shown,) = sheet.unplaced
    assert (shown.decision, shown.unresolved) == ("excluded", False)
    assert sheet.warnings == [] and not sheet.incomplete and sheet.lost_decisions == 0
    # Величины у марки нет: в «исключено» она не входит.
    assert sheet.totals.excluded and sheet.totals.excluded.rooms == 0


def test_sample_in_the_legend_is_skipped_by_place_and_not_by_number() -> None:
    """Образец носит номер настоящего помещения: снимается он, а не помещение."""
    rooms = block(marks_unplaced=[WC_MARK, SAMPLE])
    sheet = sheet_of(rooms, [skip(SAMPLE)])
    assert [(m.reason, m.decision) for m in sheet.unplaced] == [
        ("not_closed", None),
        ("outside_view", "excluded"),
    ]
    assert set(codes(sheet)) == {"marks_unplaced"}
    # Перенумерация марок новым прогоном решения не сдвигает.
    turned = sheet_of(block(marks_unplaced=[SAMPLE, WC_MARK]), [skip(SAMPLE)])
    assert [m.decision for m in turned.unplaced] == ["excluded", None]


def test_skip_of_a_changed_or_placed_mark_is_lost() -> None:
    """Марка стала помещением или сменила вид: снимали не это, решает человек заново."""
    placed = sheet_of(block(BATH), [skip(WC_MARK)])
    assert placed.rooms[0].decision is None and placed.lost_decisions == 1
    renamed = WC_MARK | {"name": "Постирочная"}
    sheet = sheet_of(block(marks_unplaced=[renamed]), [skip(WC_MARK)])
    assert sheet.unplaced[0].unresolved and sheet.lost_decisions == 1
    # Нет кадра - «потеряно» не объявляется.
    unknown = sheet_of(block(marks_unplaced=[WC_MARK]), [skip(WC_MARK)], frame=None)
    assert unknown.lost_decisions == 0 and "frame_missing" in codes(unknown)


def test_skipped_dry_mark_stays_visible_to_be_returned() -> None:
    dry = mark("т-1", "Комната")
    assert sheet_of(block(marks_unplaced=[dry])).unplaced == []
    assert len(sheet_of(block(marks_unplaced=[dry]), [skip(dry)]).unplaced) == 1


# --------------------------------------------------------------- замечания движка


@pytest.mark.parametrize("kind", ["accepted", "excluded"])
def test_new_doubt_of_the_engine_outdates_the_decision(kind: str) -> None:
    state = template()
    template_id = state.id if kind == "accepted" else None
    row = decision(BATH, kind, template_id=template_id)
    now = BATH | {"status": "check", "reasons": ["gap_unknown"]}
    sheet = sheet_of(block(now), [row], [state])
    assert sheet.rooms[0].decision is None and not sheet.rooms[0].counted
    assert sheet.rooms[0].previous and sheet.rooms[0].previous.reasons == []
    assert "decision_outdated" in codes(sheet)
    # Сомнение без причины - тоже новое.
    bare = sheet_of(block(BATH | {"status": "check"}), [row], [state])
    assert bare.rooms[0].previous is not None


def test_seen_doubt_does_not_outdate_the_decision() -> None:
    state = template()
    seen = BATH | {"status": "check", "reasons": ["area_mismatch", "gap_unknown"]}
    row = decision(seen, template_id=state.id)
    for reasons in (["gap_unknown", "area_mismatch"], ["gap_unknown"]):
        sheet = sheet_of(block(seen | {"reasons": reasons}), [row], [state])
        assert sheet.rooms[0].counted, reasons
    clean = sheet_of(block(BATH), [row], [state])
    assert clean.rooms[0].counted
    more = sheet_of(block(seen | {"reasons": ["gap_unknown", "two_marks"]}), [row], [state])
    assert not more.rooms[0].counted


# --------------------------------------------------------------- другой вид страницы


def test_place_accepted_on_another_view_is_not_summed() -> None:
    state = template()
    own = decision(BATH, template_id=state.id)
    away = decision(LAUNDRY, view=2)
    for other in (decision(BATH, view=2), manual((1000, -4000, 3000, -1000), view=2)):
        sheet = sheet_of(block(BATH), [own], [state], other_views=[away, other])
        (row,) = sheet.rooms
        assert row.conflict and row.overlaps_views == [2] and not row.counted
        assert codes(sheet) == {"rooms_overlap": ["r001"]}
        assert sheet.totals.accepted and sheet.totals.accepted.rooms == 0
    apart = sheet_of(block(BATH), [own], [state], other_views=[away])
    assert apart.rooms[0].counted and apart.rooms[0].overlaps_views == []


def test_manual_room_is_compared_with_another_view_too() -> None:
    state = template()
    drawn = manual((1000, -4000, 3000, -1000), template_id=state.id)
    sheet = sheet_of(block(), [drawn], [state], other_views=[decision(BATH, view=3)])
    assert sheet.rooms[0].overlaps_views == [3] and not sheet.rooms[0].counted


# --------------------------------------------------------------- не посчитано


def test_floor_plan_without_marks_is_not_computed() -> None:
    sheet = sheet_of(block(status="not_floor"), [decision(BATH)], floor_plan=True)
    assert sheet.incomplete and set(codes(sheet)) == {"rooms_not_computed"}
    assert sheet.totals.accepted is None
    assert sheet.message is not None and "не посчитаны" in sheet.message
    # Помещения не посчитаны: прежние решения не «потеряны», удалять их нельзя.
    assert sheet.lost_decisions == 0


@pytest.mark.parametrize(
    ("kind", "expected"),
    [("floor", True), ("roof", False), ("roof_exit", False), ("technical", False), (None, False)],
)
def test_only_a_floor_title_makes_a_floor_plan(kind: str | None, expected: bool) -> None:
    title = CadSheetFloorTitle(kind=kind)
    heights = WallsDocument.model_fields["heights"].annotation
    assert heights is not None
    document = WallsDocument.model_construct(heights=heights.model_construct(title=title))
    assert is_floor_plan(document) is expected
    untitled = WallsDocument.model_construct(heights=heights.model_construct(title=None))
    assert not is_floor_plan(untitled)


def test_disputed_is_unknown_without_the_block_unless_drawn() -> None:
    drawn = manual((1000, -4000, 3000, -1000))
    sheet = sheet_of(None, [drawn])
    assert sheet.totals.disputed is None and sheet.totals.accepted is not None
    shop = manual((5000, -4000, 7000, -1000), room_class="disputed", auto_class="disputed")
    with_shop = sheet_of(None, [drawn, shop]).totals.disputed
    assert with_shop is not None and with_shop.floor_m2 == pytest.approx(6.0)
    # Блок посчитан: спорных нет - это ноль.
    computed = sheet_of(block(BATH), [drawn]).totals.disputed
    assert computed is not None and computed.rooms == 0
    assert sheet_of(block(SHOP, ZONE)).totals.disputed is not None


def test_marks_of_a_blocked_sheet_are_unknown() -> None:
    sheet = sheet_of(block(status="missing", marks_unplaced=[WC_MARK]))
    assert sheet.unplaced == [] and set(codes(sheet)) == {"rooms_not_computed"}
    hall = room("r1", (0, -3000, 3000, 0), "Кухня")
    assert set(codes(sheet_of(block(hall)))) == {"kitchen_zone_missing"}
