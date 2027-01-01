"""Листы «Трассировка Quantor» и «Сводка и риски Quantor» выгрузки ВОР (ADR-0081, п. 8).

Любая строка пишется текстом: «=», «+», «-» и «@» в начале не делают её формулой. Проверку строк
ведёт `vor_fill_export`, здесь - подписи, запись ячеек и сами листы.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Collection, Iterable, Iterator, Sequence
from itertools import islice
from typing import TYPE_CHECKING, Final

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from app.contracts.cad_pipeline import CadSheetState
from app.contracts.vor_fill import (
    VorCompletenessFlag,
    VorDiscipline,
    VorElementContribution,
    VorFillItemRead,
    VorObjectKind,
    VorObjectRead,
    VorQuantityUnit,
    VorTraceEntryRead,
    VorVerificationStatus,
)

if TYPE_CHECKING:
    from app.services.vor_fill_export import RowCheck

TRACE_SHEET: Final = "Трассировка Quantor"
SUMMARY_SHEET: Final = "Сводка и риски Quantor"
TRACE_ROW_LIMIT: Final = 50_000
UNIT_LABELS: Final[dict[VorQuantityUnit, str]] = {"m3": "м3", "m2": "м2", "m": "м", "pcs": "шт"}
_UNIT_ORDER: Final[tuple[VorQuantityUnit, ...]] = ("m3", "m2", "m", "pcs")
# Бетон в ВОР идёт объёмом: площадь и длина у него - размеры, а не отдельные работы.
_BY_VOLUME: Final = frozenset({"monolith_wall", "monolith_pylon", "monolith_column", "floor_slab"})
_MAX_SHOWN: Final = 5

DISCIPLINE_LABELS: Final[dict[VorDiscipline, str]] = {"KR": "КР", "AR": "АР", "COMMON": "Общее"}
STATUS_LABELS: Final[dict[VorVerificationStatus, str]] = {
    "verified": "Проверено",
    "assumed": "С допущениями",
    "review_pending": "На проверке",
    "incomplete": "Неполно",
    "clash_open": "Открытая коллизия",
    "hold_do_not_guess": "Не доказано (HOLD_DO_NOT_GUESS)",
}
KR_AR_LABELS: Final[dict[str, str]] = {
    "kr_confirmed": "КР подтверждён",
    "ar_only": "только АР",
    "ar_suppressed_by_kr": "АР не суммируется: учтён по КР",
    "conflict_hold": "КР и АР противоречат друг другу",
    "not_applicable": "не применимо",
}
FLAG_LABELS: Final[dict[VorCompletenessFlag, str]] = {
    "missing_height": "нет высоты",
    "missing_thickness": "нет толщины",
    "missing_material": "нет материала",
    "lintel_no_volume": "перемычка без объёма",
    "window_infill_unassigned": "заполнение под окнами без материала",
    "unaccepted_sheet": "лист не принят",
    "unapproved_view": "вид не утверждён",
    "open_remark": "открытое замечание",
    "open_clash_critical": "открытая критическая коллизия",
    "open_clash_major": "открытая значительная коллизия",
    "kr_ar_conflict": "противоречие КР и АР",
    "hold_do_not_guess": "источник не доказан",
    "skill_assumption": "допущение",
    "unknown_floor_assignment": "этаж не определён",
    "overview_overlap_risk": "возможен повтор с общего плана",
    "unverified_slab_hole": "отверстие в плите не проверено",
    "missing_ifc_export": "нет в выгрузке IFC",
    "double_allocation_risk": "риск двойного учёта",
    "unit_mismatch": "единицы не совпадают",
    "split_unavailable": "нет разбивки по приёмке",
    "key_fallback_block_name": "тип определён по имени блока",
}
_STATE_LABELS: Final[dict[CadSheetState, str]] = {
    "done": "Принят",
    "review": "На проверке",
    "running": "В обработке",
    "failed": "Ошибка обработки",
    "idle": "Не обработан",
}
# От худшего к лучшему; «на проверке» раньше «неполно» - как в сравнении позиций.
SEVERITY: Final[tuple[VorVerificationStatus, ...]] = (
    "hold_do_not_guess",
    "clash_open",
    "review_pending",
    "incomplete",
    "assumed",
    "verified",
)
_TRACE_COLUMNS: Final = (
    ("Лист ВОР", 24),
    ("Строка ВОР", 12),
    ("Шифр", 14),
    ("Наименование ВОР", 44),
    ("Ключ Quantor", 32),
    ("Контур (КР/АР)", 14),
    ("Здание / Секция", 20),
    ("Этаж", 12),
    ("Отметка, мм", 13),
    ("ID элемента", 28),
    ("Лист / Стр. PDF / Вид", 40),
    ("Оси", 16),
    ("BBox (pt)", 28),
    ("Ед.", 10),
    ("Вклад", 14),
    ("Статус приёмки", 18),
    ("Статус КР/АР", 30),
    ("Источник (ResolutionSource)", 26),
    ("Допущение", 24),
    ("GlobalId IFC", 26),
    ("Сущность IFC", 18),
    ("IFC Build ID", 26),
    ("Коллизии (fingerprints)", 32),
    ("Замечания (ID)", 32),
    ("Статус проверки", 32),
    ("Флаги неполноты", 44),
)
_SUMMARY_COLUMNS: Final = (("Раздел", 36), ("Показатель", 56), ("Значение", 40), ("Пояснение", 70))
_DISCLAIMER: Final = (
    ("Диаграммы и изображения", "В копии могут не сохраниться: смотрите их в исходной книге."),
    ("Формулы", "Перенесены без пересчёта: значения появятся после пересчёта книги в Excel."),
    ("Исходная книга", "Не изменена: колонки и листы Quantor есть только в этой копии."),
)

_Value = str | int | float | None
_Row = tuple[_Value, ...]


def number(value: float) -> str:
    return f"{value:.4f}".rstrip("0").rstrip(".").replace(".", ",")


def join_limited(labels: Sequence[str]) -> str:
    rest = len(labels) - _MAX_SHOWN
    return "; ".join(labels[:_MAX_SHOWN]) + (f"; ещё {rest}" if rest > 0 else "")


def put(sheet: Worksheet, row: int, column: int, value: _Value, font: Font | None = None) -> None:
    """Пишет ячейку; пустое значение ячейку не создаёт, строка формулой не становится."""
    if value is None:
        return
    cell = sheet.cell(row=row, column=column)
    if isinstance(value, str):
        cell.value = ILLEGAL_CHARACTERS_RE.sub("", value)
        cell.data_type = "s"
    else:
        cell.value = value
    if font is not None:
        cell.font = font


def significant_units(
    group_key: str, kind: VorObjectKind, present: Collection[VorQuantityUnit]
) -> list[VorQuantityUnit]:
    """Единицы, в которых объект бывает отдельной работой, в порядке м3, м2, м, шт."""
    units = [unit for unit in _UNIT_ORDER if unit in present]
    prefix, *rest = group_key.split("|")
    if kind != "construction" or prefix == "infill" or rest[-1:] == ["lintel"]:
        return units
    if prefix in _BY_VOLUME:
        return units[:1]
    return [unit for unit in units if unit != "m"] or units


def is_assumed(part: VorElementContribution) -> bool:
    return (
        part.resolution_source == "skill_assumption"
        or bool(part.assumption_ids)
        or "skill_assumption" in part.completeness_flags
    )


def flags_text(flags: Iterable[VorCompletenessFlag]) -> str | None:
    return "; ".join(FLAG_LABELS[flag] for flag in flags) or None


# --------------------------------------------------------------------------- листы


def _table(
    book: Workbook, name: str, columns: Sequence[tuple[str, int]], rows: Iterable[_Row]
) -> tuple[Worksheet, int]:
    """Лист с шапкой, закреплённой строкой и фильтром; возвращает и последнюю строку."""
    sheet: Worksheet = book.create_sheet(name)
    bold = Font(bold=True)
    for column, (title, width) in enumerate(columns, 1):
        put(sheet, 1, column, title, bold)
        sheet.column_dimensions[get_column_letter(column)].width = width
    last = 1
    for last, row in enumerate(rows, 2):
        for column, value in enumerate(row, 1):
            put(sheet, last, column, value)
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = f"A1:{get_column_letter(len(columns))}{last}"
    return sheet, last


def _side(entry: VorTraceEntryRead) -> str | None:
    """Решение КР/АР этажа точнее общего решения группы: группа бывает на нескольких этажах."""
    authority = entry.contribution.source_authority
    return authority if authority in KR_AR_LABELS else entry.kr_ar_status


def _place(part: VorElementContribution) -> str | None:
    return " / ".join(value for value in (part.building_key, part.section) if value) or None


def _floor(part: VorElementContribution) -> str | None:
    if part.storey_label:
        return part.storey_label
    return None if part.storey_floor is None else str(part.storey_floor)


def _amount(entry: VorTraceEntryRead, unit: VorQuantityUnit | None) -> tuple[_Value, _Value]:
    """Вклад числом в единице строки ВОР; без неё и при нескольких единицах - перечислением."""
    values = {q.unit: q.value for q in entry.contribution.quantities}
    if unit is not None and unit in values:
        return UNIT_LABELS[unit], values[unit]
    units = significant_units(entry.group_key, entry.kind, values)
    known = [(UNIT_LABELS[u], values[u]) for u in units]
    if not known:
        return None, None
    if len(known) == 1:
        return known[0]
    return "; ".join(label for label, _ in known), "; ".join(number(v) for _, v in known)


def _trace_rows(
    entries: Iterable[VorTraceEntryRead], items: Sequence[VorFillItemRead]
) -> Iterator[_Row]:
    by_id = {item.item.id: item for item in items}
    by_key: dict[str, list[VorFillItemRead]] = defaultdict(list)
    for item in items:
        for key in item.group_keys:
            by_key[key].append(item)
    for entry in entries:
        part = entry.contribution
        linked = by_key.get(entry.group_key, [])
        if entry.vor_item_id is not None:
            linked = [by_id[entry.vor_item_id]] if entry.vor_item_id in by_id else []
        row = linked[0] if len(linked) == 1 else None
        many = f"Связано строк ВОР: {len(linked)}" if len(linked) > 1 else None
        page = None if part.page_index is None else f"стр. {part.page_index + 1}"
        view = None if part.view is None else f"вид {part.view}"
        side = _side(entry)
        assumption = "; ".join(part.assumption_ids) or ("да" if is_assumed(part) else None)
        yield (
            None if row is None else row.item.sheet,
            None if row is None else row.item.row_no,
            None if row is None else row.item.code,
            many if row is None else row.item.name,
            entry.group_key,
            DISCIPLINE_LABELS[part.discipline],
            _place(part),
            _floor(part),
            part.elevation_mm,
            part.element_id,
            " / ".join(value for value in (part.sheet_label, page, view) if value) or None,
            part.axes_label,
            None if part.bbox_pt is None else "; ".join(number(value) for value in part.bbox_pt),
            *_amount(entry, None if row is None else row.unit),
            None if part.sheet_state is None else _STATE_LABELS[part.sheet_state],
            None if side is None else KR_AR_LABELS[side],
            part.resolution_source,
            assumption,
            part.global_id,
            part.ifc_entity,
            part.ifc_build_id,
            "; ".join(part.clash_fingerprints) or None,
            "; ".join(part.open_remark_ids) or None,
            None if entry.verification_status is None else STATUS_LABELS[entry.verification_status],
            flags_text(part.completeness_flags),
        )


def _limit_note(total: int) -> str:
    return (
        f"Показаны первые {TRACE_ROW_LIMIT} записей из {total}, не показано: "
        f"{total - TRACE_ROW_LIMIT}. Итоги строк посчитаны по всем записям."
    )


def add_trace_sheet(
    book: Workbook, entries: Sequence[VorTraceEntryRead], items: Sequence[VorFillItemRead]
) -> None:
    """Одна запись - одна строка; сверх предела вместо строк остаётся предупреждение."""
    rows = _trace_rows(islice(entries, TRACE_ROW_LIMIT), items)
    sheet, last = _table(book, TRACE_SHEET, _TRACE_COLUMNS, rows)
    if len(entries) > TRACE_ROW_LIMIT:
        put(sheet, last + 2, 1, _limit_note(len(entries)), Font(bold=True))


def _named(
    items: Sequence[tuple[VorFillItemRead, RowCheck]],
    objects: Sequence[tuple[VorObjectRead, RowCheck]],
) -> Iterator[tuple[str, RowCheck]]:
    for row, check in items:
        yield f"{row.item.sheet}, строка {row.item.row_no}: {row.item.name}", check
    for obj, check in objects:
        yield f"{obj.title} [{obj.group_key}]", check


def _summary_rows(
    items: Sequence[tuple[VorFillItemRead, RowCheck]],
    objects: Sequence[tuple[VorObjectRead, RowCheck]],
    entries: Sequence[VorTraceEntryRead],
    document_sha256: str | None,
    ifc_build_id: str | None,
    skipped: Sequence[str],
) -> Iterator[_Row]:
    yield "Происхождение", "SHA-256 исходной книги", document_sha256 or "не передан", None
    found = (entry.contribution.ifc_build_id for entry in entries)
    builds = list(dict.fromkeys(build for build in (ifc_build_id, *found) if build))
    note = "Элементы взяты из разных выгрузок IFC" if len(builds) > 1 else None
    yield "Происхождение", "IFC Build ID", join_limited(builds) or "нет выгрузки", note
    yield "Состав", "Строк ВОР со связью", len(items), None
    yield "Состав", "Объектов без связи", len(objects), None
    over = _limit_note(len(entries)) if len(entries) > TRACE_ROW_LIMIT else None
    yield "Состав", "Записей трассировки", len(entries), over
    for section, checks in (
        ("Строки ВОР по статусу проверки", [check for _, check in items]),
        ("Объекты без связи по статусу проверки", [check for _, check in objects]),
    ):
        counts = Counter(check.status for check in checks)
        for status in SEVERITY:
            yield section, STATUS_LABELS[status], counts[status], None
        yield section, "Статус не задан", counts[None], None

    named = list(_named(items, objects))
    places: dict[str, list[str]] = {}
    for entry in entries:
        if _side(entry) == "ar_suppressed_by_kr":
            part = entry.contribution
            place = " / ".join(value for value in (_place(part), _floor(part)) if value)
            places.setdefault(f"{entry.title} [{entry.group_key}]", []).append(place)
    for title, check in named:
        if check.suppressed and not check.parts:
            places.setdefault(title, [])
    section = "Монолит АР, учтённый по КР (ar_suppressed_by_kr)"
    yield section, "Всего групп", len(places), "В количества не входит: бетон посчитан по КР"
    for title, own in places.items():
        where = join_limited(list(dict.fromkeys(place for place in own if place)))
        yield section, title, f"Элементов: {len(own)}" if own else None, where or None

    held = [(title, check) for title, check in named if check.on_hold]
    yield "HOLD_DO_NOT_GUESS", "Всего", len(held), "«Разница» закрыта до разбора причины"
    for title, check in held:
        yield "HOLD_DO_NOT_GUESS", title, check.contour_text(), flags_text(check.flags)
    yield "Пропущенные листы", "Всего", len(skipped), None
    for name in skipped:
        yield "Пропущенные листы", name, None, "В количества Quantor не вошёл"
    for title, text in _DISCLAIMER:
        yield "Ограничения копии", title, None, text


def add_summary_sheet(
    book: Workbook,
    items: Sequence[tuple[VorFillItemRead, RowCheck]],
    objects: Sequence[tuple[VorObjectRead, RowCheck]],
    entries: Sequence[VorTraceEntryRead],
    *,
    document_sha256: str | None,
    ifc_build_id: str | None,
    skipped: Sequence[str],
) -> None:
    rows = _summary_rows(items, objects, entries, document_sha256, ifc_build_id, skipped)
    _table(book, SUMMARY_SHEET, _SUMMARY_COLUMNS, rows)
