"""Помещения экспликации, не подписанные на плане: что ждёт и чем закрывается (ADR-0072)."""

from __future__ import annotations

import pytest

from app.contracts.cad_waterproofing import CadWetSheetRead
from tests.cad_waterproofing_support import (
    BATH,
    KITCHEN,
    ZONE,
    block,
    codes,
    decision,
    expl,
    link,
    manual,
    mark,
    room,
    sheet_of,
    skip_expl,
    template,
)

# `manual` рисует санузел «т-0»: 2 x 3 м - 6 м², 1 x 3 м - 3 м².
WC = expl("т-0", "С/У")
BIG = expl("т-0", "С/У", 6.1)
BOX = (20_000.0, -4000.0, 22_000.0, -1000.0)
SMALL_BOX = (24_000.0, -4000.0, 25_000.0, -1000.0)


def state(sheet: CadWetSheetRead) -> list[tuple[bool, str | None, bool]]:
    return [(row.covered, row.decision, row.unresolved) for row in sheet.expl_unplaced]


OPEN = (False, None, True)
CLOSED = (True, None, False)
SKIPPED = (False, "excluded", False)


# --------------------------------------------------------------- чтение и отбор


def test_file_without_the_key_reads_as_empty() -> None:
    sheet = sheet_of(block(), templates=[template()])
    assert sheet.expl_unplaced == [] and not sheet.incomplete
    # Блок не построен: движок пишет счётчики `null` - это не ошибка чтения.
    missing = block(status="missing", expl_unplaced=[], expl_absent_rows=None, faces_unmarked=None)
    assert set(codes(sheet_of(missing))) == {"rooms_not_computed"}


def test_wet_row_makes_the_sheet_incomplete_and_dry_is_hidden() -> None:
    rows = [expl("т-9", "Комната", 18.0), WC, expl("т-8", "Коридор"), expl("т-7", "Хамам")]
    sheet = sheet_of(block(status="partial", expl_unplaced=rows, expl_absent_rows=40))
    assert [(r.id, r.mark, r.name, r.expl_area_m2) for r in sheet.expl_unplaced] == [
        ("expl-002", "т-0", "С/У", 3.25),
        ("expl-004", "т-7", "Хамам", 3.25),
    ]
    first, second = sheet.expl_unplaced
    assert (first.room_class, first.owner, second.room_class) == (
        "bathroom",
        "apartment",
        "unknown",
    )
    assert state(sheet) == [OPEN, OPEN]
    assert codes(sheet) == {"expl_unplaced": []} and sheet.incomplete
    # Площадь экспликации ни в одну сумму не входит.
    for total in (sheet.totals.accepted, sheet.totals.unreviewed, sheet.totals.unknown):
        assert total is not None and (total.rooms, total.floor_m2) == (0, 0.0)
    # Сухих строк мало для неполноты; строк, которых на листе нет вовсе, тоже.
    dry = sheet_of(block(expl_unplaced=[rows[0], rows[2]], expl_absent_rows=40))
    assert dry.expl_unplaced == [] and not dry.incomplete


def test_absent_rows_are_a_note_that_does_not_change_the_sheet() -> None:
    plain = sheet_of(block(), templates=[template()])
    noted = sheet_of(block(expl_absent_rows=12), templates=[template()])
    assert (plain.expl_absent_rows, noted.expl_absent_rows) == (0, 12)
    assert (noted.status, noted.incomplete, noted.warnings) == ("ok", False, [])
    assert noted.model_dump(exclude={"expl_absent_rows"}) == plain.model_dump(
        exclude={"expl_absent_rows"}
    )
    # Блок не построен (`null`) и блока нет в файле - ноль.
    missing = block(status="missing", expl_absent_rows=None)
    assert sheet_of(missing).expl_absent_rows == 0
    assert sheet_of(None).expl_absent_rows == 0


def test_disputed_row_is_listed_but_not_required() -> None:
    sheet = sheet_of(block(expl_unplaced=[expl("т-5", "Горячий цех")]))
    assert state(sheet) == [(False, None, False)] and not sheet.incomplete


# --------------------------------------------------------------- закрыта контуром


def test_drawn_room_with_the_same_number_and_kind_closes_the_row() -> None:
    rooms = block(expl_unplaced=[WC])
    drawn = sheet_of(rooms, [manual(BOX)])
    assert state(drawn) == [CLOSED] and "expl_unplaced" not in codes(drawn)
    # Площадь - по контуру, а не из экспликации.
    assert drawn.rooms[0].area_m2 == pytest.approx(6.0)
    for other in (
        manual(BOX, mark="т-1"),
        manual(BOX, mark=""),
        manual(BOX, room_class="laundry", auto_class="laundry"),
    ):
        assert state(sheet_of(rooms, [other])) == [OPEN]
    # Вид строки не распознан: его назвал человек, довольно номера.
    strange = block(expl_unplaced=[expl("т-0", "Хамам")])
    assert state(sheet_of(strange, [manual(BOX)])) == [CLOSED]
    # Строки без номера одним контуром без номера не закрыть.
    nameless = block(expl_unplaced=[expl("", "С/У")])
    assert state(sheet_of(nameless, [manual(BOX, mark="")])) == [OPEN]


def test_one_contour_closes_one_of_the_same_rows() -> None:
    twins = block(expl_unplaced=[WC, WC])
    one = sheet_of(twins, [manual(BOX)])
    assert state(one) == [CLOSED, OPEN] and one.incomplete
    assert state(sheet_of(twins, [manual(BOX), manual(SMALL_BOX)])) == [CLOSED, CLOSED]
    # Площади разные: закрыта та, на которую похож контур.
    sized = block(expl_unplaced=[WC, BIG])
    assert state(sheet_of(sized, [manual(BOX)])) == [OPEN, CLOSED]
    assert state(sheet_of(sized, [manual(SMALL_BOX)])) == [CLOSED, OPEN]
    # «Не считать» и контур не ложатся на одну строку.
    assert state(sheet_of(twins, [manual(BOX), skip_expl(WC)])) == [SKIPPED, CLOSED]


def test_signed_room_with_the_same_number_does_not_close_the_row() -> None:
    """У подписанного санузла своя строка: второй с тем же номером молча не пропадает."""
    second = expl(BATH["mark"], "С/У")
    accepted = decision(BATH, template_id=None)
    assert state(sheet_of(block(BATH, expl_unplaced=[second]), [accepted])) == [OPEN]
    # Контур вместо неверной грани - тоже про первую строку, контур в другом месте - про вторую.
    off = decision(BATH, "excluded")
    instead = manual((1000, -4000, 3000, -1000), mark=BATH["mark"])
    aside = manual(BOX, mark=BATH["mark"])
    rooms = block(BATH, expl_unplaced=[second])
    assert state(sheet_of(rooms, [off, instead])) == [OPEN]
    assert state(sheet_of(rooms, [off, instead, aside])) == [CLOSED]
    # Подписи строки не досталось - помещение закрывает потерянную, но только решённое.
    bare = BATH | {"expl_area_m2": None}
    rooms = block(bare, expl_unplaced=[second])
    assert state(sheet_of(rooms)) == [OPEN]
    assert state(sheet_of(rooms, [decision(bare)])) == [CLOSED]
    assert state(sheet_of(rooms, [decision(bare, "excluded")])) == [CLOSED]


def test_contour_of_a_mark_closes_the_mark_and_not_the_row() -> None:
    signed = mark("т-0", "С/У", (21_000, -2000))
    rooms = block(marks_unplaced=[signed], expl_unplaced=[WC])
    for drawn in (manual(BOX), manual(SMALL_BOX, **link((21_000, -2000)))):
        sheet = sheet_of(rooms, [drawn])
        assert sheet.unplaced[0].covered_by == f"manual-{drawn.id}"
        assert state(sheet) == [OPEN]


def test_whole_kitchen_waits_for_its_zone() -> None:
    kitchen = expl("т-3", "Кухня-столовая", 14.0)
    rooms = block(expl_unplaced=[kitchen])
    sheet = sheet_of(rooms)
    assert sheet.expl_unplaced[0].whole_kitchen and state(sheet) == [OPEN]
    assert codes(sheet) == {"kitchen_zone_missing": ["expl-001"]}
    assert state(sheet_of(rooms, [manual(BOX, mark="т-3")])) == [OPEN]
    drawn = manual(BOX, mark="т-3", room_class="kitchen", auto_class="kitchen")
    assert state(sheet_of(rooms, [drawn])) == [CLOSED]

    # Зона движка: принятая закрывает, ложная - нет; зона подписанной кухни - не этой.
    zone = ZONE | {"mark": "т-3", "expl_area_m2": None}
    rooms = block(zone, expl_unplaced=[kitchen])
    assert state(sheet_of(rooms, [decision(zone)])) == [CLOSED]
    assert state(sheet_of(rooms, [decision(zone, "excluded")])) == [OPEN]
    rooms = block(KITCHEN | {"mark": "т-3"}, zone, expl_unplaced=[kitchen])
    assert state(sheet_of(rooms, [decision(zone)])) == [OPEN]


# --------------------------------------------------------------- другой вид страницы


def test_room_decided_on_another_view_closes_the_row() -> None:
    there = room("r1", BOX, "С/У", mark="т-0")
    rooms = block(expl_unplaced=[WC])
    for kind in ("accepted", "excluded"):
        sheet = sheet_of(rooms, other_views=[decision(there, kind, view=2)])
        assert state(sheet) == [CLOSED] and not sheet.incomplete
    assert state(sheet_of(rooms, other_views=[manual(BOX, view=2)])) == [CLOSED]
    # Там же может быть то, что подписано здесь: чья строка закрыта, решает площадь, иначе - никто.
    signed = room("r1", (0, -3000, 1000, 0), "С/У", mark="т-0", expl_area_m2=3.25)
    rooms = block(signed, expl_unplaced=[WC])
    assert state(sheet_of(rooms, other_views=[manual(BOX, view=2)])) == [OPEN]
    rooms = block(signed, expl_unplaced=[BIG])
    assert state(sheet_of(rooms, other_views=[manual(BOX, view=2)])) == [CLOSED]


def test_excluded_on_another_view_is_not_a_double_count() -> None:
    away = decision(BATH, "excluded", view=2)
    sheet = sheet_of(block(BATH), [decision(BATH)], other_views=[away])
    assert sheet.rooms[0].overlaps_views == []


# --------------------------------------------------------------- «не считать»


def test_skipped_row_no_longer_makes_the_sheet_incomplete() -> None:
    sheet = sheet_of(block(expl_unplaced=[WC]), [skip_expl(WC)])
    assert state(sheet) == [SKIPPED] and sheet.warnings == [] and sheet.lost_decisions == 0
    assert sheet.totals.excluded and sheet.totals.excluded.rooms == 0
    # Площади разные: снята та строка, которую сняли, даже если экспликацию поправили.
    sized = block(expl_unplaced=[WC, BIG])
    assert state(sheet_of(sized, [skip_expl(BIG)])) == [OPEN, SKIPPED]
    assert state(sheet_of(sized, [skip_expl(expl("т-0", "С/У", 6.0))])) == [OPEN, SKIPPED]


def test_skip_outlives_a_new_run_while_the_row_is_there() -> None:
    row = skip_expl(WC)
    moved = block(expl_unplaced=[expl("т-9", "Комната"), WC | {"expl_area_m2": 3.3}])
    kept = sheet_of(moved, [row])
    assert [r.id for r in kept.expl_unplaced] == ["expl-002"]
    assert state(kept) == [SKIPPED] and kept.lost_decisions == 0
    # Строка исчезла, сменила номер, вид или название - решение осталось без помещения.
    for rows in ([], [WC | {"mark": "т-1"}], [WC | {"name": "Ванная"}], [WC | {"name": "ПУИ"}]):
        lost = sheet_of(block(expl_unplaced=rows), [row])
        assert lost.lost_decisions == 1 and "decision_lost" in codes(lost)
        assert state(lost) == [OPEN] * len(rows)
    # Помещения не посчитаны - решение не «потеряно».
    unknown = sheet_of(block(status="missing"), [row])
    assert unknown.lost_decisions == 0 and unknown.expl_unplaced == []
