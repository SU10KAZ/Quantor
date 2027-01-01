"""Выгрузка ВОР v2 (ADR-0081, п. 8): колонки проверки, трассировка, сводка. Книги синтетические."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence
from io import BytesIO
from typing import Any

import pytest
from openpyxl import Workbook, load_workbook
from openpyxl.worksheet.worksheet import Worksheet

from app.contracts.cad_vor import CadVorSheetColumnsRead
from app.contracts.vor_fill import (
    ProjectVolumeSplitRead,
    VorElementContribution,
    VorFillItemRead,
    VorObjectRead,
    VorQuantityRead,
    VorQuantityUnit,
    VorTraceEntryRead,
)
from app.services import vor_fill_export, vor_fill_export_sheets
from tests.test_vor_fill import item

FORM = "Форма"
KEY = "masonry|200|"
SHA = "a" * 64
FIRST = 5  # первая колонка Quantor: в форме четыре колонки
MONEY = re.compile(
    r"\bцен[аыеу]?\b|стоимост|расцен|\bставк|валют|\bруб\b|₽|тенге|[$€]|price|currency", re.I
)
INJECTIONS = ("=CMD", "=SUM(A1:A2)", "+1", "-1", "@SUM")


def form() -> bytes:
    book = Workbook()
    sheet = book.worksheets[0]
    sheet.title = FORM
    sheet.append(["№ п/п", "Наименование работ", "Ед. изм.", "Кол-во"])
    sheet.append([1, "Кладка стен", "м3", 8.0])
    sheet.append([2, "Итого", "м3", "=SUM(D2:D2)"])
    out = BytesIO()
    book.save(out)
    return out.getvalue()


LAYOUT = [
    CadVorSheetColumnsRead(
        sheet=FORM, header_row=1, rows_count=1, columns={"code": 1, "name": 2, "unit": 3}
    )
]


def amounts(**values: float) -> list[VorQuantityRead]:
    return [VorQuantityRead.model_validate({"unit": u, "value": v}) for u, v in values.items()]


def position(**extra: Any) -> VorFillItemRead:
    """Полностью принятая позиция: 10 м3 против 8 м3 Заказчика."""
    row = VorFillItemRead(
        item=item("Кладка стен", "м3", 8.0, 2, FORM),
        status="differs",
        customer_quantity=8.0,
        unit="m3",
        quantor_quantity=10.0,
        accepted_quantity=10.0,
        review_quantity=0.0,
        incomplete=False,
        difference=2.0,
        difference_percent=25.0,
        group_keys=[KEY],
        missing_group_keys=[],
        sources=[],
        verification_status="verified",
    )
    return row.model_copy(update=extra)


def part(element_id: str = "w1", **extra: Any) -> VorElementContribution:
    return VorElementContribution.model_validate(
        {
            "element_id": element_id,
            "discipline": "AR",
            "sheet_state": "done",
            "quantities": amounts(m3=10.0),
            **extra,
        }
    )


def traced(own: VorElementContribution, **extra: Any) -> VorTraceEntryRead:
    return VorTraceEntryRead.model_validate(
        {
            "group_key": KEY,
            "kind": "construction",
            "title": "Кладка, 200 мм",
            "contribution": own,
            **extra,
        }
    )


def volume(key: str = KEY, **extra: Any) -> VorObjectRead:
    """Принятый объект без связи в трёх единицах."""
    values = amounts(m=25.0, m2=50.0, m3=10.0)
    split = ProjectVolumeSplitRead(
        accepted=values, accepted_incomplete=False, review=[], review_incomplete=False
    )
    obj = VorObjectRead(
        group_key=key,
        kind="construction",
        title="Стена",
        quantities=values,
        incomplete=False,
        sources=[],
        split=split,
    )
    return obj.model_copy(update=extra)


def export(
    rows: Sequence[VorFillItemRead] = (),
    unlinked: Sequence[VorObjectRead] = (),
    entries: Sequence[VorTraceEntryRead] = (),
    **extra: Any,
) -> Workbook:
    data = vor_fill_export.fill_workbook(form(), LAYOUT, rows, unlinked, entries, **extra)
    return load_workbook(BytesIO(data))


def cells(sheet: Worksheet, row: int = 2) -> dict[str, Any]:
    """Значения колонок Quantor строки формы."""
    return {
        title: sheet.cell(row=row, column=column).value
        for column, title in enumerate(vor_fill_export.EXPORT_HEADERS, FIRST)
    }


def trace_row(sheet: Worksheet, row: int = 2) -> dict[str, Any]:
    return {str(cell.value): sheet.cell(row=row, column=cell.column).value for cell in sheet[1]}


def supplement(sheet: Worksheet) -> list[tuple[Any, ...]]:
    """Строки блока «Нет в ВОР»: имя, единица и подтверждённое количество."""
    rows = [tuple(row[column] for column in (1, 2, 4)) for row in sheet.values]
    names = [row[0] for row in rows]
    return rows[names.index(vor_fill_export.EXTRA_TITLE) + 1 :]


def test_source_bytes_and_customer_cells_are_not_changed() -> None:
    source = form()
    digest = hashlib.sha256(source).hexdigest()
    data = vor_fill_export.fill_workbook(
        source, LAYOUT, [position()], [volume()], [traced(part())], document_sha256=digest
    )
    assert hashlib.sha256(source).hexdigest() == digest and data != source
    before, after = load_workbook(BytesIO(source))[FORM], load_workbook(BytesIO(data))[FORM]
    for row in before.iter_rows():
        for cell in row:
            same = after[cell.coordinate]
            assert (same.value, same.data_type) == (cell.value, cell.data_type)
    # Формула Заказчика остаётся формулой.
    assert after["D3"].data_type == "f"


def test_nine_columns_and_new_sheets_only_for_v2_call() -> None:
    plain = export([position()])
    assert plain.sheetnames == [FORM]
    titles = [plain[FORM].cell(row=1, column=FIRST + i).value for i in range(10)]
    assert titles == [*vor_fill_export.EXPORT_HEADERS, None]
    row = cells(plain[FORM])
    assert (row["Кол-во Quantor"], row["Разница"], row["Статус проверки"]) == (10, 2, "Проверено")

    book = export([position()], document_sha256=SHA)
    assert book.sheetnames == [
        FORM,
        vor_fill_export_sheets.TRACE_SHEET,
        vor_fill_export_sheets.SUMMARY_SHEET,
    ]
    for name in book.sheetnames[1:]:
        assert book[name].freeze_panes == "A2" and book[name].auto_filter.ref
    # Записей нет - на листе только шапка.
    assert book[vor_fill_export_sheets.TRACE_SHEET].max_row == 1


@pytest.mark.parametrize(
    "extra",
    [
        {"verification_status": "hold_do_not_guess"},
        {"verification_status": "clash_open"},
        {"verification_status": "incomplete"},
        {"verification_status": "review_pending"},
        {"verification_status": "assumed"},
        {"awaiting": True},
        {"incomplete": True},
        {"kr_ar_status": "conflict_hold"},
        {"kr_ar_status": "ar_suppressed_by_kr"},
        {"completeness_flags": ("hold_do_not_guess",)},
        {"completeness_flags": ("open_clash_major",)},
        {"completeness_flags": ("skill_assumption",)},
    ],
)
def test_difference_is_blank_until_quantity_is_proven(extra: dict[str, Any]) -> None:
    # Сервис мог оставить число: выгрузка закрывает его сама.
    row = cells(export([position(**extra)])[FORM])
    assert row["Разница"] is None


@pytest.mark.parametrize(
    ("own", "extra"),
    [
        ({"max_clash_severity": "blocker"}, {}),
        ({"completeness_flags": ["open_clash_critical"]}, {}),
        ({}, {"kr_ar_status": "conflict_hold"}),
        ({}, {"verification_status": "review_pending"}),
    ],
)
def test_trace_closes_the_difference(own: dict[str, Any], extra: dict[str, Any]) -> None:
    row = cells(export([position()], entries=[traced(part(**own), **extra)])[FORM])
    assert row["Разница"] is None


def test_hold_is_not_a_confirmed_quantity() -> None:
    row = cells(export([position(kr_ar_status="conflict_hold", disciplines=("AR", "KR"))])[FORM])
    assert row["Кол-во Quantor"] is None
    assert row["На проверке / Допущения"] == "не доказано: 10 м³"
    assert str(row["Контур (КР/АР)"]).startswith("АР + КР")


def test_assumptions_stay_out_of_confirmed_quantity() -> None:
    entries = [
        traced(part("w1", quantities=amounts(m3=6.0))),
        traced(part("w2", quantities=amounts(m3=1.0), sheet_state="review")),
        traced(part("w3", quantities=amounts(m3=3.0), resolution_source="skill_assumption")),
    ]
    row = cells(export([position()], entries=entries)[FORM])
    assert row["Кол-во Quantor"] == 6 and row["Разница"] is None
    assert row["На проверке / Допущения"] == "на проверке: 1 м³; допущения: 3 м³"
    # Вклады не дают итог строки или их нет - выделить принятое нечем.
    flagged = position(completeness_flags=("skill_assumption",))
    for own in (entries[1:], entries[:0]):
        row = cells(export([flagged], entries=own)[FORM])
        assert row["Кол-во Quantor"] is None
        assert "10 м³" in str(row["На проверке / Допущения"])


def test_global_ids_and_clashes_are_named_in_the_row() -> None:
    first = part("w1", global_id="GID-1", quantities=amounts(m3=5.0))
    second = part(
        "w2",
        global_id="GID-2",
        quantities=amounts(m3=5.0),
        clash_fingerprints=["fp-1"],
        open_remark_ids=["r-1"],
    )
    row = cells(export([position()], entries=[traced(first), traced(second)])[FORM])
    assert row["GlobalId (ссылка / число)"] == "2 элементов — см. лист «Трассировка Quantor»"
    assert row["Коллизии / Замечания"] == "Коллизии (1): fp-1. Замечания (1): r-1"
    row = cells(export([position()], entries=[traced(first)])[FORM])
    assert row["GlobalId (ссылка / число)"] == "GID-1"


@pytest.mark.parametrize(
    ("key", "expected"),
    [
        (KEY, [("м3", 10), ("м2", 50)]),
        ("masonry|200||lintel", [("м3", 10), ("м2", 50), ("м", 25)]),
        # Бетон считается объёмом: площадь и длина - его размеры.
        ("monolith_wall|200|", [("м3", 10)]),
    ],
)
def test_supplement_lists_significant_units(key: str, expected: list[tuple[str, float]]) -> None:
    rows = supplement(export([position()], [volume(key)])[FORM])
    assert rows == [("Стена", unit, value) for unit, value in expected]


def test_supplement_without_split_or_quantity_is_not_confirmed() -> None:
    no_split = volume(split=None)
    held = volume("kr|wall|200", quantities=[], verification_status="hold_do_not_guess")
    rows = supplement(export([position()], [no_split, held])[FORM])
    assert rows == [("Стена", "м3", None), ("Стена", "м2", None), ("Стена", None, None)]


def test_trace_has_a_row_per_entry() -> None:
    row = position()
    own = part(
        building_key="B1",
        section="S2",
        storey_floor=3,
        elevation_mm=6000,
        page_index=4,
        view=2,
        sheet_label="Лист 5",
        bbox_pt=(1, 2.5, 3, 4),
    )
    entries = [
        traced(own, vor_item_id=row.item.id, kr_ar_status="ar_only"),
        traced(part("w2", quantities=amounts(m3=1.5, m2=7.0)), group_key="masonry|100|"),
        traced(part("w3", quantities=[])),
    ]
    sheet = export([row], entries=entries)[vor_fill_export_sheets.TRACE_SHEET]
    assert sheet.max_row - 1 == len(entries) and sheet.max_column == 26
    first = trace_row(sheet)
    assert (first["Лист ВОР"], first["Строка ВОР"]) == (FORM, 2)
    assert (first["Здание / Секция"], first["Этаж"]) == ("B1 / S2", "3")
    assert first["Отметка, мм"] == 6000
    assert first["Лист / Стр. PDF / Вид"] == "Лист 5 / стр. 5 / вид 2"
    assert first["BBox (pt)"] == "1; 2,5; 3; 4"
    assert (first["Ед."], first["Вклад"], first["Статус КР/АР"]) == ("м3", 10, "только АР")
    second = trace_row(sheet, 3)
    assert (second["Лист ВОР"], second["Ед."], second["Вклад"]) == (None, "м3; м2", "1,5; 7")
    assert trace_row(sheet, 4)["Вклад"] is None


def test_trace_over_the_limit_warns(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(vor_fill_export_sheets, "TRACE_ROW_LIMIT", 2)
    entries = [traced(part(f"w{index}")) for index in range(5)]
    sheet = export(entries=entries)[vor_fill_export_sheets.TRACE_SHEET]
    assert trace_row(sheet, 3)["ID элемента"] == "w1"
    assert "первые 2 записей из 5" in str(sheet.cell(row=5, column=1).value)
    assert sheet.auto_filter.ref == "A1:Z3"


@pytest.mark.parametrize("text", INJECTIONS)
def test_text_never_becomes_a_formula(text: str) -> None:
    own = part(text + "\x07", sheet_label=text, global_id=text, assumption_ids=[text])
    book = export(
        [position(note=text)],
        [volume(title=text, note=text)],
        [traced(own, title=text)],
        ifc_build_id=text,
        skipped_sheets=[text],
    )
    found = 0
    for sheet in book.worksheets:
        for row in sheet.iter_rows():
            for cell in row:
                if sheet.title == FORM and cell.coordinate == "D3":
                    continue  # формула самой формы
                if isinstance(cell.value, str):
                    assert cell.data_type == "s", cell.coordinate
                    found += cell.value == text
    assert found >= 6
    assert trace_row(book[vor_fill_export_sheets.TRACE_SHEET])["ID элемента"] == text


def test_summary_names_risks_and_has_no_money() -> None:
    hold = position(kr_ar_status="conflict_hold", completeness_flags=("kr_ar_conflict",))
    concrete = traced(
        part("m1", source_authority="ar_suppressed_by_kr", quantities=amounts(m3=0.0)),
        group_key="monolith_wall|200|",
        title="Монолитная стена",
    )
    lost = position(item=item("Другой лист", "м3", 1.0, 2, "Нет такого"), group_keys=["door||1x1"])
    book = export(
        [hold, lost],
        [volume()],
        [concrete],
        document_sha256=SHA,
        ifc_build_id="build-1",
        skipped_sheets=["План 7"],
    )
    rows = [row[:4] for row in book[vor_fill_export_sheets.SUMMARY_SHEET].values]
    values = {(row[0], row[1]): row[2] for row in rows}
    assert values["Происхождение", "SHA-256 исходной книги"] == SHA
    assert values["Происхождение", "IFC Build ID"] == "build-1"
    status = "Строки ВОР по статусу проверки"
    assert values[status, "Не доказано (HOLD_DO_NOT_GUESS)"] == 1
    assert values[status, "Проверено"] == 1
    assert values["HOLD_DO_NOT_GUESS", "Всего"] == 1
    assert ("HOLD_DO_NOT_GUESS", "Форма, строка 2: Кладка стен") in values
    suppressed = "Монолит АР, учтённый по КР (ar_suppressed_by_kr)"
    assert values[suppressed, "Монолитная стена [monolith_wall|200|]"] == "Элементов: 1"
    skipped = [row[1] for row in rows if row[0] == "Пропущенные листы"]
    assert skipped == ["Всего", "План 7", "Лист ВОР «Нет такого»"]
    assert ("Ограничения копии", "Диаграммы и изображения") in values
    texts = [str(cell) for sheet in book.worksheets for row in sheet.values for cell in row]
    assert not [text for text in texts if MONEY.search(text)]


def test_unit_order_is_stable() -> None:
    present: list[VorQuantityUnit] = ["pcs", "m", "m2", "m3"]
    units = vor_fill_export_sheets.significant_units("stair_flight|AR|1200|9|n", "stair", present)
    assert units == ["m3", "m2", "m", "pcs"]
