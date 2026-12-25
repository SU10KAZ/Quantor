"""«Ведомость отметок» как источник высот этажей (monolith_level_table)."""

from __future__ import annotations

import pytest
from cad_monolith.plan_evidence import Line
from monolith_level_table import plain_title, stamped_title, table_rows, tag_name, title_floors

TITLE = "Схема расположения несущих конструкций 2-5 этажа"


def _text(text: str, x: float, y: float, w: float = 24, h: float = 12) -> Line:
    return Line(text, (x, y, x + w, y + h))


def _table(rows: list[tuple[int, str, str]]) -> list[Line]:
    lines = [
        _text("Ведомость отметок 2-5 этажей", 1000, 100, 150, 14),
        _text("Этаж", 1000, 160),
        _text("Отм.1", 1058, 175),
        _text("Отм.2", 1129, 175),
    ]
    for i, (floor, top, low) in enumerate(rows):
        y = 203 + 15 * i
        lines += [_text(str(floor), 1010, y, 6), _text(top, 1056, y, 28), _text(low, 1127, y, 28)]
    # Отметки разреза ниже таблицы к ней не относятся.
    return [*lines, _text("+5,150", 1056, 480, 28), _text("+4,950", 1127, 480, 28)]


GOOD = [
    (2, "+5,150", "+4,950"),
    (3, "+8,300", "+8,100"),
    (4, "+11,450", "+11,250"),
    (5, "+14,600", "+14,400"),
]


def test_every_floor_of_the_title_has_its_row() -> None:
    rows = table_rows(_table(GOOD), [2, 3, 4, 5], "1", 200)
    assert [(r["floor"], r["top_mm"], r["bottom_mm"]) for r in rows] == [
        (2, 5150, 4950),
        (3, 8300, 8100),
        (4, 11450, 11250),
        (5, 14600, 14400),
    ]


def test_table_may_list_more_floors_than_the_plan() -> None:
    assert [r["floor"] for r in table_rows(_table(GOOD), [2, 3, 4], "1", 200)] == [2, 3, 4]


@pytest.mark.parametrize(
    "rows",
    [
        # Описки настоящих листов: переставленные отметки и повтор номера этажа.
        [GOOD[0], (3, "+11,450", "+11,250"), (4, "+8,300", "+8,100"), GOOD[3]],
        [GOOD[0], GOOD[1], (3, "+11,450", "+11,250"), GOOD[3]],
        [GOOD[0], GOOD[1], GOOD[3]],
        [GOOD[0], GOOD[1], (4, "+11,450", "+11,200"), GOOD[3]],
    ],
)
def test_misprint_is_refused_not_corrected(rows: list[tuple[int, str, str]]) -> None:
    assert table_rows(_table(rows), [2, 3, 4, 5], "1", 200) == []


def test_thickness_of_the_plan_must_match_the_table() -> None:
    assert table_rows(_table(GOOD), [2, 3, 4, 5], "1", 250) == []


def test_title_without_levels_and_name_of_the_level() -> None:
    lines = [_text(TITLE, 400, 48, 300, 14), _text("Отм.1", 670, 921, 20, 9)]
    tag = _text("t=200", 671, 935, 19, 9)
    assert plain_title(lines, TITLE) == TITLE
    assert title_floors(TITLE) == [2, 3, 4, 5]
    assert title_floors("Схема расположения несущих конструкций покрытия") == []
    assert tag_name([*lines, tag], tag) == "1"
    assert plain_title([*lines, _text(f"{TITLE} на отм. +5,150", 0, 0, 300, 14)], TITLE) is None


def _stamp(floors: str) -> list[Line]:
    return [
        _text("Корпус 1 - Схема расположения несущих", 700, 700, 160, 12),
        _text(f"конструкций {floors}", 730, 712, 100, 12),
    ]


@pytest.mark.parametrize(
    ("title", "stamp", "floors"),
    [
        ("Схема несущих конструкций 4-9 этажа", "4-9 этажей", list(range(4, 10))),
        ("Схема расположения несущих конструкци 17-20 этажа", "17-20 этажа", [17, 18, 19, 20]),
        ("Схема несущих конструкций 10 этажа", "10 этажа", [10]),
    ],
)
def test_slip_in_title_is_read_when_the_stamp_repeats_the_floors(
    title: str, stamp: str, floors: list[int]
) -> None:
    found = stamped_title([_text(title, 100, 100, 200), *_stamp(stamp)])
    assert found is not None and title_floors(found) == floors


@pytest.mark.parametrize(
    "lines",
    [
        [_text("Схема несущих конструкций 4-9 этажа", 100, 100, 200)],
        [_text("Схема несущих конструкций 4-9 этажа", 100, 100, 200), *_stamp("10 этажа")],
        [
            _text("Схема несущих конструкций 4-9 этажа", 100, 100, 200),
            _text("Схема несущих конструкций 10 этажа", 100, 400, 200),
            *_stamp("4-9 этажей"),
        ],
        [_text("Схема несущих конструкций -1 этажа", 100, 100, 200), *_stamp("-1 этажа")],
    ],
)
def test_slip_in_title_without_a_matching_stamp_is_refused(lines: list[Line]) -> None:
    assert stamped_title(lines) is None
