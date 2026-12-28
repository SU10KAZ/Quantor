"""Гидроизоляция мокрых помещений (ADR-0072): величины, суммы и предупреждения ведомости."""

from __future__ import annotations

from typing import Any

import pytest

from app.contracts.cad_waterproofing import (
    WallsRoom,
)
from app.services.cad_finishes import FinishFrame
from app.services.cad_roof_geometry import mm_to_norm
from tests.cad_waterproofing_support import (
    BATH,
    CORRIDOR,
    FRAME,
    KITCHEN,
    LAUNDRY,
    SHOP,
    STRANGE,
    ZONE,
    block,
    codes,
    decision,
    manual,
    rect,
    room,
    sheet_of,
    template,
)


def test_not_computed_is_null_and_not_zero() -> None:
    for rooms in (None, block(status="missing")):
        sheet = sheet_of(rooms)
        assert set(sheet.totals.model_dump().values()) == {None}
        assert sheet.message is not None and "не посчитаны" in sheet.message
        assert set(codes(sheet)) == {"rooms_not_computed"} and sheet.incomplete


def test_failed_block_of_a_floor_plan_shows_the_message_of_the_engine() -> None:
    failed = block(status="missing", message="Помещения не построены: сбой")
    sheet = sheet_of(failed, [decision(BATH)], floor_plan=True)
    assert (sheet.status, sheet.message) == ("missing", "Помещения не построены: сбой")
    assert set(codes(sheet)) == {"rooms_not_computed"} and sheet.incomplete
    assert sheet.rooms == [] and set(sheet.totals.model_dump().values()) == {None}


def test_skipped_steps_make_the_sheet_incomplete() -> None:
    state = template()
    rows = [decision(BATH, template_id=state.id)]
    for skipped in (None, 0):
        sheet = sheet_of(block(BATH, steps_skipped=skipped), rows, [state])
        assert sheet.warnings == [] and not sheet.incomplete
    sheet = sheet_of(block(BATH, steps_skipped=2), rows, [state])
    assert codes(sheet) == {"engine_skipped": []} and sheet.incomplete
    # Найденное и принятое в итоге остаётся.
    assert sheet.rooms[0].counted


def test_new_reasons_of_the_engine_reach_the_sheet() -> None:
    reasons = ["area_unverified", "no_opening"]
    (row,) = sheet_of(block(BATH | {"status": "check", "reasons": reasons})).rooms
    assert (row.status, row.reasons) == ("check", reasons)


def test_not_a_floor_plan_has_no_sums_and_is_not_incomplete() -> None:
    sheet = sheet_of(block(status="not_floor"))
    assert sheet.totals.accepted is None and not sheet.incomplete
    # Прежде принятые помещения не пропадают молча.
    lost = sheet_of(block(status="not_floor"), [decision(BATH)])
    assert lost.lost_decisions == 1 and set(codes(lost)) == {"decision_lost"}


def test_quantity_is_floor_plus_upstand_and_ignores_coats() -> None:
    state = template(coats=5)
    sheet = sheet_of(block(BATH), [decision(BATH, template_id=state.id)], [state])
    (row,) = sheet.rooms
    assert (row.area_m2, row.upstand_length_m) == (6.0, pytest.approx(9.2))
    assert row.upstand_m2 == pytest.approx(0.92) and row.total_m2 == pytest.approx(6.92)
    assert row.counted and row.basis == "requirement"
    total = sheet.totals.accepted
    assert total is not None and (total.rooms, total.total_m2) == (1, pytest.approx(6.92))
    assert sheet.warnings == [] and not sheet.incomplete


def test_zero_upstand_is_a_value() -> None:
    state = template(upstand_mm=0)
    sheet = sheet_of(block(BATH), [decision(BATH, template_id=state.id)], [state])
    assert (sheet.rooms[0].upstand_m2, sheet.rooms[0].total_m2) == (0.0, 6.0)


def test_only_accepted_rooms_are_counted_and_the_rest_is_apart() -> None:
    """Принято по основаниям; спорное, неизвестное, без состава и не проверенное - отдельно."""
    need = template()
    guess = template(name="Состав 2", basis="assumption", room_classes=["laundry", "disputed"])
    guess = guess.model_copy(update={"owners": ["apartment", "tenant"]})
    items = block(BATH, LAUNDRY, KITCHEN, ZONE, SHOP, STRANGE, CORRIDOR)
    rows = [
        decision(BATH, template_id=need.id),
        decision(LAUNDRY, template_id=guess.id),
        decision(SHOP, template_id=guess.id),
        decision(ZONE),
    ]
    sheet = sheet_of(items, rows, [need, guess])
    totals = sheet.totals
    assert totals.accepted and totals.requirement and totals.assumption and totals.owner
    assert (totals.requirement.floor_m2, totals.assumption.floor_m2) == (6.0, 4.0)
    assert totals.accepted.floor_m2 == 10.0 and totals.owner.rooms == 0
    assert totals.no_template and totals.no_template.floor_m2 == 4.0
    assert totals.no_template.total_m2 is None
    # Спорное не входит в итог, даже когда принято с составом.
    assert totals.disputed and totals.disputed.total_m2 == pytest.approx(6.92)
    assert totals.unknown and totals.unknown.floor_m2 == 6.0
    # Коридор и кухня с найденной зоной не показываются, остаётся счётчик.
    assert [row.id for row in sheet.rooms] == ["r001", "r002", "r004", "r005", "r006"]
    assert sheet.other_rooms == 2
    assert codes(sheet) == {"no_template": ["r004"], "class_unknown": ["r006"]}


def test_unreviewed_room_is_not_counted_and_offers_the_only_fitting_template() -> None:
    state = template()
    sheet = sheet_of(block(BATH), [], [state, template(name="МОП", owners=["mop"])])
    (row,) = sheet.rooms
    assert row.decision is None and not row.counted and row.total_m2 is None
    assert row.suggested_template_id == state.id
    assert sheet.totals.accepted and sheet.totals.accepted.floor_m2 == 0.0
    assert sheet.totals.unreviewed and sheet.totals.unreviewed.floor_m2 == 6.0
    assert codes(sheet) == {"unreviewed": ["r001"]}


def test_excluded_room_is_apart_and_complete() -> None:
    sheet = sheet_of(block(BATH), [decision(BATH, "excluded")])
    assert sheet.totals.excluded and sheet.totals.excluded.floor_m2 == 6.0
    assert not sheet.incomplete


def test_human_class_wins_and_does_not_outdate_itself() -> None:
    state = template()
    row = decision(STRANGE, room_class="bathroom", template_id=state.id)
    sheet = sheet_of(block(STRANGE), [row], [state])
    (found,) = sheet.rooms
    assert (found.auto_class, found.room_class, found.counted) == ("unknown", "bathroom", True)
    assert found.previous is None


def _grown(share: float) -> dict[str, Any]:
    return BATH | {"area_mm2": BATH["area_mm2"] * (1 + share)}


@pytest.mark.parametrize(
    ("now", "outdated"),
    [
        (BATH, False),
        (_grown(0.019), False),
        (_grown(0.021), True),
        (_grown(-0.021), True),
        (BATH | {"perimeter_mm": 10_180.0}, False),
        # Пропала дверь: площадь та же, завод длиннее.
        (BATH | {"openings": []}, True),
        (BATH | {"name": "Постирочная"}, True),
        (BATH | {"name": "Санузел"}, False),
        (BATH | {"section_title": "МОП"}, True),
        (BATH | {"mark": "другая"}, False),
    ],
)
@pytest.mark.parametrize("kind", ["accepted", "excluded"])
def test_decision_does_not_survive_a_changed_room(
    now: dict[str, Any], outdated: bool, kind: str
) -> None:
    state = template()
    template_id = state.id if kind == "accepted" else None
    sheet = sheet_of(block(now), [decision(BATH, kind, template_id=template_id)], [state])
    (row,) = sheet.rooms
    if not outdated:
        assert (row.decision, row.previous) == (kind, None)
        return
    assert row.decision is None and not row.counted
    assert row.previous is not None
    assert (row.previous.decision, row.previous.area_m2) == (kind, 6.0)
    assert row.previous.template_id == template_id
    assert codes(sheet)["decision_outdated"] == ["r001"]
    assert sheet.totals.unreviewed and sheet.totals.unreviewed.rooms == 1


def test_missing_door_of_a_large_room_is_noticed() -> None:
    """У большого помещения дверь короче 2 % длины завода."""
    large = room("r1", (0, -15_000, 15_000, 0), "Душевая")
    now = large | {"openings": []}
    seen = WallsRoom.model_validate(large)
    assert 0.02 * (seen.perimeter_mm - 800) > 800
    assert sheet_of(block(now), [decision(large)]).rooms[0].previous is not None


def test_two_decisions_on_one_room_are_a_conflict() -> None:
    state = template()
    pair = [decision(BATH, template_id=state.id) for _ in range(2)]
    sheet = sheet_of(block(BATH), pair, [state])
    (row,) = sheet.rooms
    assert row.conflict and row.decision is None and not row.counted
    assert codes(sheet) == {"decision_conflict": ["r001"]}
    assert sheet.totals.accepted and sheet.totals.accepted.rooms == 0


def test_kitchen_and_its_zone_accepted_together_are_not_summed() -> None:
    state = template(room_classes=["kitchen"], basis="owner")
    whole = decision(KITCHEN, room_class="kitchen", template_id=state.id)
    zone = decision(ZONE, template_id=state.id)
    # Точка решения кухни стоит внутри её зоны: решение всё равно остаётся на кухне.
    inside = mm_to_norm((8000, -2000), FRAME)
    whole.x_norm, whole.y_norm = inside.x, inside.y

    alone = sheet_of(block(KITCHEN, ZONE), [zone], [state])
    assert alone.totals.owner and alone.totals.owner.floor_m2 == 4.0
    assert alone.warnings == [] and [row.id for row in alone.rooms] == ["r004"]

    both = sheet_of(block(KITCHEN, ZONE), [whole, zone], [state])
    assert {row.id: row.overlaps_with for row in both.rooms} == {
        "r003": ["r004"],
        "r004": ["r003"],
    }
    assert all(row.conflict and not row.counted for row in both.rooms)
    assert all(row.decision == "accepted" for row in both.rooms)
    assert both.totals.accepted and both.totals.accepted.floor_m2 == 0.0
    assert codes(both) == {"rooms_overlap": ["r003", "r004"]}

    # Зона исключена - кухня считается целиком.
    only = sheet_of(block(KITCHEN, ZONE), [whole, decision(ZONE, "excluded")], [state])
    assert only.totals.owner and only.totals.owner.floor_m2 == 25.0 and not only.incomplete


def test_kitchen_without_a_zone_is_shown_and_makes_the_sheet_incomplete() -> None:
    sheet = sheet_of(block(KITCHEN))
    assert [row.id for row in sheet.rooms] == ["r003"]
    assert codes(sheet) == {"kitchen_zone_missing": ["r003"]} and sheet.incomplete
    assert sheet.totals.unreviewed and sheet.totals.unreviewed.floor_m2 == 0.0
    # Зону обвели вручную - кухня снова среди прочих.
    drawn = manual((7000, -3000, 9000, -1000), room_class="kitchen")
    fixed = sheet_of(block(KITCHEN), [drawn])
    assert "kitchen_zone_missing" not in codes(fixed) and fixed.other_rooms == 1
    # Человек исключил кухню: зоны в ней нет.
    assert not sheet_of(block(KITCHEN), [decision(KITCHEN, "excluded")]).incomplete


def test_manual_room_closes_its_mark() -> None:
    mark = {
        "mark": "т-0",
        "name": "С/У",
        "section_title": "Квартира 1",
        "expl_area_m2": 6.0,
        "mark_mm": [2000, -2000],
        "reason": "not_closed",
    }
    dry = mark | {"name": "Комната", "mark": "т-1"}
    rooms = block(status="partial", marks_unplaced=[mark, dry])
    before = sheet_of(rooms)
    assert [(item.mark, item.covered_by) for item in before.unplaced] == [("т-0", None)]
    assert before.other_unplaced == 1 and set(codes(before)) == {"marks_unplaced"}

    state = template()
    drawn = manual((1000, -4000, 3000, -1000), [{"index": 0, "kind": "door"}])
    drawn.template_id = state.id
    after = sheet_of(rooms, [drawn], [state])
    assert after.unplaced[0].covered_by == f"manual-{drawn.id}"
    assert after.warnings == []
    assert after.totals.accepted and after.totals.accepted.total_m2 == pytest.approx(6.8)


def test_manual_room_over_an_accepted_face_is_a_conflict() -> None:
    state = template()
    drawn = manual((1050, -3950, 3050, -950))
    drawn.template_id = state.id
    sheet = sheet_of(block(BATH), [decision(BATH, template_id=state.id), drawn], [state])
    assert set(codes(sheet)) == {"rooms_overlap"}
    assert sheet.totals.accepted and sheet.totals.accepted.rooms == 0
    # Соседнее помещение за стеной - не то же место.
    drawn = manual((3100, -4000, 3900, -1000))
    drawn.template_id = state.id
    sheet = sheet_of(block(BATH), [decision(BATH, template_id=state.id), drawn], [state])
    assert sheet.totals.accepted and sheet.totals.accepted.rooms == 2


def test_manual_rooms_are_counted_when_the_block_is_missing_but_the_sheet_is_incomplete() -> None:
    state = template()
    drawn = manual((1000, -4000, 3000, -1000))
    drawn.template_id = state.id
    sheet = sheet_of(None, [drawn], [state])
    assert sheet.totals.accepted and sheet.totals.accepted.floor_m2 == pytest.approx(6.0)
    assert sheet.totals.unreviewed is None and set(codes(sheet)) == {"rooms_not_computed"}


def test_without_a_frame_nothing_is_defined() -> None:
    drawn = manual((1000, -4000, 3000, -1000))
    sheet = sheet_of(block(BATH), [decision(BATH), drawn], frame=None)
    assert set(sheet.totals.model_dump().values()) == {None} and sheet.lost_decisions == 0
    by_id = {row.id: row for row in sheet.rooms}
    assert by_id[f"manual-{drawn.id}"].area_m2 is None
    assert by_id[f"manual-{drawn.id}"].shell == []
    assert "frame_missing" in codes(sheet) and "decision_lost" not in codes(sheet)


def test_manual_room_is_outdated_when_the_scale_of_the_frame_changes() -> None:
    drawn = manual((1000, -4000, 3000, -1000))
    other = FinishFrame(1191.0, 842.0, (10.0, 20.0), 35.2778 * 1.02)
    sheet = sheet_of(block(), [drawn], frame=other)
    assert sheet.rooms[0].previous is not None and set(codes(sheet)) == {
        "decision_outdated",
        "unreviewed",
    }


def test_template_that_no_longer_fits_gives_no_quantity() -> None:
    """Из состава убрали владельца: основание помещения неизвестно, оно «без состава»."""
    state = template(owners=["tenant"])
    sheet = sheet_of(block(BATH), [decision(BATH, template_id=state.id)], [state])
    assert sheet.rooms[0].total_m2 is None and sheet.rooms[0].basis is None
    assert codes(sheet) == {"template_mismatch": ["r001"]}
    assert sheet.totals.no_template and sheet.totals.no_template.floor_m2 == 6.0


def test_lost_decision_is_reported() -> None:
    sheet = sheet_of(block(LAUNDRY), [decision(BATH), decision(LAUNDRY, "excluded")])
    assert sheet.lost_decisions == 1 and set(codes(sheet)) == {"decision_lost"}


def test_point_in_a_hole_belongs_to_the_inner_room() -> None:
    ring = room("r1", (0, -9000, 9000, 0), "Душевая", holes=[rect(3000, -6000, 6000, -3000)])
    inner = room("r2", (3000, -6000, 6000, -3000), "С/У")
    sheet = sheet_of(block(ring, inner), [decision(inner, "excluded")])
    assert {row.id: row.decision for row in sheet.rooms} == {"r1": None, "r2": "excluded"}
