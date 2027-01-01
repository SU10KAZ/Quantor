"""Импорт ВОР с глубокой и составной шапкой, разделы, виды работ и слова подсказок (ADR-0081).

Все книги и наименования синтетические; реальных ВОР в репозитории нет.
"""

from __future__ import annotations

import io
import time
from decimal import Decimal

import pytest
from openpyxl import Workbook

from app.services import cad_vor_import as vor
from app.services import vor_suggest_rules as rules
from app.services.cad_vor_import import VorParseError, normalize_text

HEADER: list[object] = ["№ п/п", "Наименование работ", "Ед. изм.", "Кол-во"]
ROW: list[object] = [1, "Кладка стен", "м3", 10]
NOTE: list[object] = ["Примечание"]
BLANK: list[object] = [None]


def book_bytes(rows: list[list[object]], merged: tuple[str, ...] = ()) -> io.BytesIO:
    """Книга с одним листом; `merged` - диапазоны объединённых ячеек."""
    book = Workbook()
    sheet = book.worksheets[0]
    for row in rows:
        sheet.append(row)
    for cells in merged:
        sheet.merge_cells(cells)
    buffer = io.BytesIO()
    book.save(buffer)
    buffer.seek(0)
    return buffer


def parse_one(rows: list[list[object]], merged: tuple[str, ...] = ()) -> vor.ParsedSheet:
    (sheet,) = vor.parse_workbook(book_bytes(rows, merged)).sheets
    return sheet


# ------------------------------------------------------------------ глубина поиска шапки


def test_deep_header_is_found_by_default_and_missed_with_a_small_limit() -> None:
    rows = [*([NOTE] * 44), HEADER, ROW]
    sheet = parse_one(rows)
    assert sheet.header_row == 45
    assert sheet.columns == {"code": 1, "name": 2, "unit": 3, "quantity": 4}
    assert [(item.row_no, item.quantity) for item in sheet.items] == [(46, Decimal(10))]
    with pytest.raises(VorParseError, match="в первых 20 строках"):
        vor.parse_workbook(book_bytes(rows), header_scan_rows=20)


@pytest.mark.parametrize(("limit", "found"), [(44, False), (45, True)])
def test_scan_limit_is_exact(limit: int, found: bool) -> None:
    sheet = vor.parse_sheet("ВОР", [*([NOTE] * 44), HEADER, ROW], header_scan_rows=limit)
    assert (sheet is not None) == found


@pytest.mark.parametrize(("blank", "found"), [(29, True), (30, False)])
def test_sheet_starting_with_a_long_gap_is_not_a_table(blank: int, found: bool) -> None:
    header = vor.find_header([*([BLANK] * blank), HEADER, ROW])
    assert (header is not None) == found


# ------------------------------------------------------------------ составная шапка


def test_quantity_caption_under_a_merged_cell() -> None:
    sheet = parse_one(
        [
            ["Ведомость объёмов работ"],
            ["№ п/п", "Наименование работ", "Ед. изм.", "По проекту", None],
            [None, None, None, "Кол-во", "Примечание"],
            [1, 2, 3, 4, 5],
            ["Раздел 1. Кладка"],
            [1, "Кладка стен", "м3", 10, "по листу 1"],
        ],
        merged=("A2:A3", "B2:B3", "C2:C3", "D2:E2"),
    )
    assert sheet.header_row == 3
    assert sheet.columns == {"code": 1, "name": 2, "unit": 3, "quantity": 4}
    (item,) = sheet.items
    assert (item.row_no, item.quantity, item.section) == (6, Decimal(10), "Раздел 1. Кладка")


def test_total_column_is_taken_under_a_merged_quantity() -> None:
    sheet = parse_one(
        [
            ["№", "Наименование работ", "Ед. изм.", "Объём", None, None, "Примечание"],
            [None, None, None, "Корпус 1", "Корпус 2", "Всего", None],
            [1, "Кладка стен", "м3", 4, 6, 10, None],
        ],
        merged=("D1:F1",),
    )
    assert sheet.header_row == 2 and sheet.columns["quantity"] == 6
    # Подпись «Корпус 1» не стала разделом.
    assert [(item.quantity, item.section) for item in sheet.items] == [(Decimal(10), None)]


@pytest.mark.parametrize(
    ("rows", "header_row", "columns"),
    [
        (
            [["Работы", None, None, "Объём"], ["№", "Наименование", "Ед. изм.", "Кол-во"]],
            2,
            {"code": 1, "name": 2, "unit": 3, "quantity": 4},
        ),
        (
            [["Наименование работ", "Объём", None], [None, "Ед. изм.", "Кол-во"]],
            2,
            {"name": 1, "unit": 2, "quantity": 3},
        ),
        (
            [
                ["Наименование", "Ед. изм.", "Показатели"],
                [None, None, "По проекту"],
                [None, None, "Объём"],
            ],
            3,
            {"name": 1, "unit": 2, "quantity": 3},
        ),
        (
            [
                ["Наименование", "Ед. изм.", "Показатели", None],
                [None, None, "Объём корпуса 1", "Объём всего"],
            ],
            2,
            {"name": 1, "unit": 2, "quantity": 4},
        ),
    ],
    ids=["group-names-above", "unit-inside-group", "three-rows", "total-of-two"],
)
def test_composite_header_shapes(
    rows: list[list[object]], header_row: int, columns: dict[str, int]
) -> None:
    assert vor.find_header(rows) == (header_row, columns)


def test_rows_below_a_simple_header_are_not_taken_for_captions() -> None:
    section: list[object] = ["Раздел 1"]
    no_quantity: list[object] = [1, "Кладка стен", "м3", None]
    note: list[object] = [None, None, "м3", "по месту"]
    for below in (section, no_quantity, note, ROW, BLANK):
        header = vor.find_header([HEADER, below, ROW])
        assert header == (1, {"code": 1, "name": 2, "unit": 3, "quantity": 4}), below


def test_details_above_the_table_are_not_a_header() -> None:
    rows: list[list[object]] = [["Заказчик", "Работы по договору"], ["Объём", "полный"]]
    assert vor.find_header(rows) is None
    assert vor.find_header([*rows, HEADER, ROW]) == (
        3,
        {"code": 1, "name": 2, "unit": 3, "quantity": 4},
    )


# ------------------------------------------------------------------ разделы


def test_section_path_follows_numbers() -> None:
    sheet = parse_one(
        [
            HEADER,
            ["Раздел 1. Конструкции"],
            ["1.1", "Стены"],
            ["1.1.1", "Кладка стен", "м3", 1],
            ["1.2", "Перекрытия"],
            ["1.2.1", "Плита перекрытия", "м3", 2],
            ["Раздел 2. Отделка"],
            [None, "Полы"],
            ["1", "Стяжка", "м2", 3],
            [None, "Итого по полам"],
            [None, "Потолки"],
            ["2", "Окраска потолков", "м2", 4],
        ]
    )
    assert [item.section_path for item in sheet.items] == [
        ("Раздел 1. Конструкции", "Стены"),
        ("Раздел 1. Конструкции", "Перекрытия"),
        ("Раздел 2. Отделка", "Полы"),
        ("Раздел 2. Отделка", "Потолки"),
    ]
    # Прежнее поле - ближайший раздел.
    assert [item.section for item in sheet.items] == ["Стены", "Перекрытия", "Полы", "Потолки"]


def test_section_path_without_numbers_uses_adjacent_headings() -> None:
    sheet = parse_one(
        [
            HEADER,
            ROW,
            [None, "Конструкции"],
            [None, "2 этаж"],
            ROW,
            [None, "3 этаж"],
            ROW,
            [None, "Отделка"],
            [None, "Полы"],
            ROW,
        ]
    )
    assert [item.section_path for item in sheet.items] == [
        (),
        ("Конструкции", "2 этаж"),
        ("Конструкции", "3 этаж"),
        ("Отделка", "Полы"),
    ]


def test_section_path_depth_is_limited() -> None:
    notes: list[list[object]] = [[None, f"Текст {n}"] for n in range(20)]
    (item,) = parse_one([HEADER, *notes, ROW]).items
    assert len(item.section_path) == vor.MAX_SECTION_DEPTH
    assert item.section_path[-1] == item.section


# ------------------------------------------------------------------ подробный вид работ


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Дверь металлическая с отделкой", "door"),
        ("Блок дверной деревянный", "door"),
        ("Лифт пассажирский", "lift"),
        ("Двери шахты лифта", "lift"),
        ("Подъёмник для МГН", "lift"),
        ("Лестничные марши сборные", "stair"),
        ("Монолитная лестничная площадка", "stair"),
        ("Плита перекрытия", "slab"),
        ("Монолитная плита", "slab"),
        ("Балки монолитные", "beam"),
        ("Штукатурка стен", "finish"),
        ("Окраска дверей", "finish"),
        ("Плитка керамическая", "finish"),
        ("Устройство кровли", "roof"),
        ("Гидроизоляция санузлов", "waterproofing"),
        ("Облицовка фасада", "facade"),
        # Стены шахты - монолит или кладка, а не лифт.
        ("Монолитные стены шахты лифта", "monolith"),
        ("Кладка шахты лифта", "masonry"),
        # Новых слов нет - ответ прежний.
        ("Кладка перегородок", "masonry"),
        ("Устройство монолитных стен", "monolith"),
        ("Кладка перегородок и монолитные пилоны", None),
        # Похожие слова.
        ("Плиты минераловатные", None),
        ("Остекление балконов", None),
        ("Схема маршрутов", None),
    ],
)
def test_extended_kind_hint(text: str, expected: str | None) -> None:
    assert vor.extended_kind_hint(normalize_text(text)) == expected


def test_kind_hint_keeps_two_values_for_the_database() -> None:
    door, slab = parse_one(
        [HEADER, [1, "Двери внутренние", "шт", 2], [2, "Монолитная плита", "м3", 5]]
    ).items
    assert (door.kind_hint, door.extended_kind_hint) == (None, "door")
    assert (slab.kind_hint, slab.extended_kind_hint) == ("monolith", "slab")


@pytest.mark.parametrize(
    "text",
    ["двер " * 8_000, "двер" * 8_000, "плит а " * 5_000, "лестничн" + " " * 32_000],
    ids=["words", "one-word", "slabs", "spaces"],
)
def test_extended_patterns_are_not_redos_prone(text: str) -> None:
    started = time.perf_counter()
    vor.extended_kind_hint(text)
    for rule in rules.RULES.values():
        rule.adjustment(text)
    assert time.perf_counter() - started < 1.0


# ------------------------------------------------------------------ слова подсказок


def rule(key: str) -> rules.SuggestRule:
    found = rules.rule_for(key)
    assert found is not None
    return found


@pytest.mark.parametrize(
    ("key", "name", "expected"),
    [
        ("kr|wall|200", "Бетонирование стен", 2),
        ("kr|slab|200", "Ж/б плита перекрытия", 2),
        ("kr|wall|200", "Арматура монолитных стен", -2),
        ("kr|slab|200", "Опалубка перекрытий", -2),
        ("kr|slab|200", "Плитка керамическая", 0),
        ("kr|beam|400", "Остекление балконов", 0),
        ("door|0123abcd|900x2100", "Дверь внутренняя", 2),
        ("door|0123abcd|900x2100", "Двери шахты лифта", -2),
        ("lift_door|a", "Двери шахты пассажирского лифта", 2),
        ("lift_door|a", "Обрамление проёма лифта", 2),
        ("lift_door|a", "Дверь внутренняя", 0),
        ("lift_shaft|a", "Шахта лифта", 2),
        ("lift_shaft|a", "Подъёмник для МГН", 2),
        ("lift_shaft|a", "Кладка шахты лифта", -2),
        ("lift_shaft|a", "Бетон стен шахты лифта", -2),
        ("stair_flight|a", "Лестничные марши и площадки", 2),
        ("stair_flight|a", "Плита перекрытия", -4),
        ("stair_flight|a", "Лестничная площадка", -2),
        ("stair_landing|a", "Лестничная площадка", 2),
        ("stair_landing|a", "Межэтажные площадки", 2),
        ("stair_landing|a", "Лестничный марш", -4),
        ("stair_landing|a", "Площадка на кровле", -4),
        ("infill|window|n|n", "Заполнение подоконной части", 2),
        ("infill|window|n|n", "Заполнение дверных проёмов", -2),
    ],
)
def test_own_and_foreign_words(key: str, name: str, expected: int) -> None:
    assert rule(key).adjustment(normalize_text(name)) == expected


@pytest.mark.parametrize(
    ("key", "own", "foreign"),
    [
        ("kr|wall|200", "Бетон монолитных стен", "Арматура монолитных стен"),
        ("kr|wall|200", "Бетон монолитных стен", "Опалубка монолитных стен"),
        ("kr|wall|200", "Бетон монолитных стен", "Монолитные стены с армированием"),
        ("lift_door|a", "Двери лифта", "Двери внутренние"),
        ("door|0123abcd|900x2100", "Двери внутренние", "Двери лифта"),
        ("stair_flight|a", "Лестничный марш", "Плита перекрытия лестничной клетки"),
        ("stair_landing|a", "Лестничная площадка", "Площадки и марши"),
    ],
)
def test_own_row_is_above_the_foreign_one_and_both_stay(key: str, own: str, foreign: str) -> None:
    found = rule(key)
    names = [normalize_text(own), normalize_text(foreign)]
    # Обе строки попадают в выборку: чужая ниже, но не пропала.
    assert all(any(word in name for word in found.any) for name in names)
    assert found.adjustment(names[0]) > found.adjustment(names[1])


def test_rule_keys() -> None:
    assert rules.rule_for("kr|wall|200") is rules.rule_for("kr_monolith|wall|200")
    # Дверь без типа по-прежнему подсказывает `vor_fill`.
    assert rules.rule_for("door||900x2100") is None
    assert rules.rule_for("infill") is None and rules.rule_for("facade|a") is None
