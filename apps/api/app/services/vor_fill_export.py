"""Выгрузка заполненного ВОР (ADR-0055, п. 7; ADR-0081, п. 5 и 8): копия книги с колонками Quantor.

Оригинал не меняется: книга читается из хранилища, изменения идут в копию. Справа от последней
колонки листа добавляются «Кол-во Quantor», «Разница», «Источник Quantor» и шесть колонок проверки;
в конец листа - блок «Нет в ВОР Заказчика (дополнение Quantor)» с объектами без связи, по строке на
единицу. Исходные ячейки не трогаются. Переданы трассировка или сведения о книге - добавляются листы
из `vor_fill_export_sheets`.

«Кол-во Quantor» - только с принятых листов и без допущений; остаток назван рядом. «Разница»
закрыта, пока количество не доказано: берётся худшее из статуса строки, флагов и вкладов элементов.
Цен нет. Формулы и стили, которые openpyxl не сохраняет (диаграммы, изображения), в копии теряются.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from io import BytesIO
from itertools import chain
from math import fsum
from typing import Final
from uuid import UUID

from openpyxl import load_workbook
from openpyxl.styles import Font
from openpyxl.worksheet.worksheet import Worksheet

from app.contracts.cad_clashes import ClashSeverity
from app.contracts.cad_vor import CadVorSheetColumnsRead
from app.contracts.vor_fill import (
    VorCompletenessFlag,
    VorDiscipline,
    VorElementContribution,
    VorFillItemRead,
    VorKrArStatus,
    VorObjectRead,
    VorQuantityUnit,
    VorTraceEntryRead,
    VorVerificationStatus,
)
from app.services.vor_fill import awaiting
from app.services.vor_fill_export_sheets import (
    DISCIPLINE_LABELS,
    KR_AR_LABELS,
    SEVERITY,
    STATUS_LABELS,
    TRACE_SHEET,
    UNIT_LABELS,
    add_summary_sheet,
    add_trace_sheet,
    flags_text,
    is_assumed,
    join_limited,
    number,
    put,
    significant_units,
)

HEADER_QUANTITY: Final = "Кол-во Quantor"
HEADER_DIFFERENCE: Final = "Разница"
HEADER_SOURCE: Final = "Источник Quantor"
HEADER_PENDING: Final = "На проверке / Допущения"
HEADER_CONTOUR: Final = "Контур (КР/АР)"
HEADER_STATUS: Final = "Статус проверки"
HEADER_CLASHES: Final = "Коллизии / Замечания"
HEADER_GLOBAL_ID: Final = "GlobalId (ссылка / число)"
HEADER_FLAGS: Final = "Флаги неполноты"
EXPORT_HEADERS: Final = (
    HEADER_QUANTITY,
    HEADER_DIFFERENCE,
    HEADER_SOURCE,
    HEADER_PENDING,
    HEADER_CONTOUR,
    HEADER_STATUS,
    HEADER_CLASHES,
    HEADER_GLOBAL_ID,
    HEADER_FLAGS,
)
EXTRA_TITLE: Final = "Нет в ВОР Заказчика (дополнение Quantor)"
_STATUS_NOTES: Final = {
    "no_quantor": "Quantor: количества нет",
    "unit_mismatch": "Единицы не совпадают",
}
_INCOMPLETE_NOTE: Final = "неполно (часть величин не определена)."
_STEP: Final = 1e-4  # количества хранятся до 4 знаков
_FLAG_STATUS: Final[dict[VorCompletenessFlag, VorVerificationStatus]] = {
    "hold_do_not_guess": "hold_do_not_guess",
    "kr_ar_conflict": "hold_do_not_guess",
    "open_clash_critical": "clash_open",
    "open_clash_major": "clash_open",
    "skill_assumption": "assumed",
}
_KR_AR_ORDER: Final[tuple[VorKrArStatus, ...]] = (
    "conflict_hold",
    "kr_confirmed",
    "ar_only",
    "ar_suppressed_by_kr",
    "not_applicable",
)


# --------------------------------------------------------------------------- проверка строки


@dataclass(frozen=True, slots=True)
class RowCheck:
    """Итог проверки строки ВОР или объекта вместе с вкладами элементов."""

    status: VorVerificationStatus | None
    kr_ar: VorKrArStatus | None
    disciplines: tuple[VorDiscipline, ...]
    flags: tuple[VorCompletenessFlag, ...]
    parts: tuple[VorElementContribution, ...]

    @property
    def on_hold(self) -> bool:
        return self.status == "hold_do_not_guess"

    @property
    def suppressed(self) -> bool:
        return self.kr_ar == "ar_suppressed_by_kr"

    @property
    def assumed(self) -> bool:
        return self.status == "assumed" or "skill_assumption" in self.flags

    @property
    def difference_closed(self) -> bool:
        return self.status not in (None, "verified") or self.assumed or self.suppressed

    def without_assumptions(
        self, unit: VorQuantityUnit, total: float
    ) -> tuple[float, float, float] | None:
        """Принято, на проверке и допущения; вклады не дают итог строки - `None`."""
        accepted: list[float] = []
        review: list[float] = []
        assumed: list[float] = []
        for part in self.parts:
            if is_assumed(part):
                target = assumed
            elif part.sheet_state == "done" and part.view_approved is not False:
                target = accepted
            else:
                target = review
            target.extend(q.value for q in part.quantities if q.unit == unit)
        count = len(accepted) + len(review) + len(assumed)
        gap = abs(fsum(chain(accepted, review, assumed)) - total)
        if not assumed or gap > _STEP * (count + 1):
            return None
        return round(fsum(accepted), 4), round(fsum(review), 4), round(fsum(assumed), 4)

    def clash_text(self) -> str | None:
        clashes = list(dict.fromkeys(c for part in self.parts for c in part.clash_fingerprints))
        remarks = list(dict.fromkeys(r for part in self.parts for r in part.open_remark_ids))
        texts: list[str] = []
        if clashes:
            texts.append(f"Коллизии ({len(clashes)}): {join_limited(clashes)}")
        elif self.status == "clash_open" or any(
            _FLAG_STATUS.get(flag) == "clash_open" for flag in self.flags
        ):
            texts.append("Есть открытая коллизия")
        if remarks:
            texts.append(f"Замечания ({len(remarks)}): {join_limited(remarks)}")
        elif "open_remark" in self.flags:
            texts.append("Есть открытое замечание")
        return ". ".join(texts) or None

    def global_id_text(self, *, traced: bool) -> str | None:
        ids = list(dict.fromkeys(part.global_id for part in self.parts if part.global_id))
        if len(ids) < 2:
            return ids[0] if ids else None
        return f"{len(ids)} элементов" + (f" — см. лист «{TRACE_SHEET}»" if traced else "")

    def contour_text(self) -> str | None:
        head = " + ".join(DISCIPLINE_LABELS[discipline] for discipline in self.disciplines)
        if self.kr_ar is None or self.kr_ar == "not_applicable":
            return head or None
        return f"{head}: {KR_AR_LABELS[self.kr_ar]}" if head else KR_AR_LABELS[self.kr_ar]


def _check(
    source: VorFillItemRead | VorObjectRead,
    own: Iterable[VorDiscipline],
    waits: bool,
    parts: Sequence[VorElementContribution],
    entries: Sequence[VorTraceEntryRead],
) -> RowCheck:
    flags: set[VorCompletenessFlag] = set(source.completeness_flags)
    flags.update(flag for part in parts for flag in part.completeness_flags)
    if any(is_assumed(part) for part in parts):
        flags.add("skill_assumption")
    sides: set[VorKrArStatus | None] = {entry.kr_ar_status for entry in entries}
    kr_ar = source.kr_ar_status
    if kr_ar is None or "conflict_hold" in sides:
        kr_ar = next((side for side in _KR_AR_ORDER if side in sides), None)
    found: set[VorVerificationStatus | None] = {entry.verification_status for entry in entries}
    found.add(source.verification_status)
    found.update(_FLAG_STATUS[flag] for flag in flags if flag in _FLAG_STATUS)
    if kr_ar == "conflict_hold":
        found.add("hold_do_not_guess")
    if any(p.max_clash_severity in (ClashSeverity.BLOCKER, ClashSeverity.MAJOR) for p in parts):
        found.add("clash_open")
    if waits:
        found.add("review_pending")
    if source.incomplete:
        found.add("incomplete")
    disciplines: set[VorDiscipline] = set(own)
    disciplines.update(part.discipline for part in parts)
    return RowCheck(
        status=next((status for status in SEVERITY if status in found), None),
        kr_ar=kr_ar,
        disciplines=tuple(sorted(disciplines)),
        flags=tuple(sorted(flags)),
        parts=tuple(parts),
    )


class _Trace:
    """Записи трассировки по строке ВОР и по ключу объекта."""

    def __init__(self, entries: Sequence[VorTraceEntryRead]) -> None:
        self._by_item: dict[UUID, list[VorTraceEntryRead]] = defaultdict(list)
        self._by_key: dict[str, list[VorTraceEntryRead]] = defaultdict(list)
        for entry in entries:
            self._by_key[entry.group_key].append(entry)
            if entry.vor_item_id is not None:
                self._by_item[entry.vor_item_id].append(entry)

    def check_item(self, row: VorFillItemRead) -> RowCheck:
        entries = self._by_item.get(row.item.id) or [
            entry for key in row.group_keys for entry in self._by_key.get(key, ())
        ]
        parts = [entry.contribution for entry in entries]
        return _check(row, row.disciplines, row.awaiting, parts, entries)

    def check_object(self, obj: VorObjectRead) -> RowCheck:
        entries = self._by_key.get(obj.group_key, [])
        parts = [entry.contribution for entry in entries] or list(obj.contributions)
        own = [obj.discipline] if obj.discipline is not None else []
        return _check(obj, own, awaiting(obj), parts, entries)


# --------------------------------------------------------------------------- количества


def _amount(value: float, unit: VorQuantityUnit) -> str:
    return f"{number(value)} {UNIT_LABELS[unit].replace('2', '²').replace('3', '³')}"


def _review_note(review: float | None, unit: VorQuantityUnit | None) -> str:
    if not review or unit is None:
        return "часть листов на проверке, количество на них не определено."
    return f"ещё {_amount(review, unit)} на проверке."


def _confirmed(
    unit: VorQuantityUnit | None,
    total: float | None,
    accepted: float | None,
    review: float | None,
    waits: bool,
    check: RowCheck,
) -> tuple[float | None, str | None]:
    """Подтверждённое количество и что осталось за ним.

    Подтверждённого нет - пусто: 0 в форме читался бы как «работы нет».
    """
    if unit is None or total is None or check.suppressed:
        return None, None
    if check.on_hold:
        return None, f"не доказано: {_amount(total, unit)}" if total else "количество не доказано"
    if check.assumed:
        split = check.without_assumptions(unit, total)
        # Допущение не должно попасть в принятое, даже если разбивка строки его там учла.
        known = split is not None and (
            not waits if accepted is None else split[0] <= accepted + _STEP
        )
        if split is None or not known:
            text = f"в составе допущения: {_amount(total, unit)}, подтверждённая часть не выделена"
            return None, text
        own, rest, assumed = split
        texts = [f"на проверке: {_amount(rest, unit)}"] if rest else []
        return own or None, "; ".join([*texts, f"допущения: {_amount(assumed, unit)}"])
    if not waits:
        return total, None
    if review:
        return accepted or None, f"на проверке: {_amount(review, unit)}"
    if accepted is None and review is None:
        return None, f"приёмка не подтверждена: {_amount(total, unit)}"
    return accepted or None, "на проверке: количество не определено"


# --------------------------------------------------------------------------- книга


def _last_column(sheet: Worksheet, header_row: int) -> int:
    """Последняя занятая колонка шапки (не меньше последней колонки листа с данными)."""
    last = 0
    for cell in sheet[header_row]:
        if cell.value is not None:
            last = max(last, cell.column)
    return max(last, sheet.max_column)


def _write_headers(sheet: Worksheet, header_row: int) -> int:
    """Подписывает колонки Quantor и возвращает номер первой из них."""
    first = _last_column(sheet, header_row) + 1
    for column, title in enumerate(EXPORT_HEADERS, first):
        put(sheet, header_row, column, title, Font(bold=True))
    return first


def _write_check(
    sheet: Worksheet, row: int, column: int, pending: str | None, check: RowCheck, traced: bool
) -> None:
    values = (
        pending,
        check.contour_text(),
        None if check.status is None else STATUS_LABELS[check.status],
        check.clash_text(),
        check.global_id_text(traced=traced),
        flags_text(check.flags),
    )
    for offset, value in enumerate(values):
        put(sheet, row, column + offset, value)


def fill_workbook(
    source: bytes,
    sheets: Sequence[CadVorSheetColumnsRead],
    rows: Sequence[VorFillItemRead],
    unlinked: Sequence[VorObjectRead],
    trace_entries: Sequence[VorTraceEntryRead] = (),
    *,
    document_sha256: str | None = None,
    ifc_build_id: str | None = None,
    skipped_sheets: Sequence[str] = (),
) -> bytes:
    """Копия книги с колонками Quantor и блоком «Нет в ВОР»; `source` не изменяется.

    Листы трассировки и сводки добавляются, если передан хотя бы один из необязательных параметров.
    """
    book = load_workbook(BytesIO(source))
    traced = bool(trace_entries or document_sha256 or ifc_build_id or skipped_sheets)
    trace = _Trace(trace_entries)
    items = [(row, trace.check_item(row)) for row in rows]
    objects = [(obj, trace.check_object(obj)) for obj in unlinked]
    layout = {entry.sheet: entry for entry in sheets}
    by_sheet: dict[str, list[tuple[VorFillItemRead, RowCheck]]] = {}
    for row, check in items:
        by_sheet.setdefault(row.item.sheet, []).append((row, check))
    columns_of: dict[str, int] = {}
    not_filled: list[str] = []
    for name, own in by_sheet.items():
        entry = layout.get(name)
        if name not in book.sheetnames or entry is None:
            not_filled.append(f"Лист ВОР «{name}»")
            continue
        sheet = book[name]
        columns_of[name] = _write_headers(sheet, entry.header_row)
        for row, check in own:
            _write_item(sheet, columns_of[name], row, check, traced)
    if objects:
        target = next(iter(columns_of), sheets[0].sheet if sheets else None)
        if target is not None and target in book.sheetnames and target in layout:
            _write_unlinked(book[target], layout[target], columns_of.get(target), objects, traced)
    if traced:
        add_trace_sheet(book, trace_entries, rows)
        add_summary_sheet(
            book,
            items,
            objects,
            trace_entries,
            document_sha256=document_sha256,
            ifc_build_id=ifc_build_id,
            skipped=[*skipped_sheets, *not_filled],
        )
    out = BytesIO()
    book.save(out)
    return out.getvalue()


def _write_item(
    sheet: Worksheet, first: int, row: VorFillItemRead, check: RowCheck, traced: bool
) -> None:
    row_no, waits = row.item.row_no, row.awaiting
    quantity, pending = _confirmed(
        row.unit, row.quantor_quantity, row.accepted_quantity, row.review_quantity, waits, check
    )
    put(sheet, row_no, first, quantity)
    if not check.difference_closed:
        put(sheet, row_no, first + 1, row.difference)
    note = _STATUS_NOTES.get(row.status)
    labels = list(dict.fromkeys(source.label for source in row.sources))
    text = join_limited(labels) if labels else (note or "")
    if row.sources and note is not None:
        text = f"{note}. {text}"
    if row.note is not None:
        text = f"{text}. {row.note}" if text else row.note
    if waits and row.quantor_quantity is not None:
        text = f"{_review_note(row.review_quantity, row.unit)} {text}".rstrip()
    if row.incomplete:
        text = f"{_INCOMPLETE_NOTE} {text}".rstrip()
    put(sheet, row_no, first + 2, text or None)
    _write_check(sheet, row_no, first + 3, pending, check, traced)


def _write_unlinked(
    sheet: Worksheet,
    entry: CadVorSheetColumnsRead,
    first: int | None,
    objects: Sequence[tuple[VorObjectRead, RowCheck]],
    traced: bool,
) -> None:
    """Строка на каждую значимую единицу объекта; недоказанный объект виден и без количества."""
    name_col = entry.columns.get("name", 2)
    unit_col = entry.columns.get("unit", name_col + 1)
    if first is None:
        first = _write_headers(sheet, entry.header_row)
    row = sheet.max_row + 2
    put(sheet, row, name_col, EXTRA_TITLE, Font(bold=True))
    for obj, check in objects:
        waits = awaiting(obj)
        values = {q.unit: q.value for q in obj.quantities}
        accepted = {q.unit: q.value for q in obj.split.accepted} if obj.split else {}
        review = {q.unit: q.value for q in obj.split.review} if obj.split else {}
        units: list[VorQuantityUnit | None] = []
        units.extend(significant_units(obj.group_key, obj.kind, values))
        if not units and check.on_hold:
            units.append(None)
        for unit in units:
            row += 1
            total = None if unit is None else values[unit]
            own = None if unit is None else accepted.get(unit)
            rest = None if unit is None else review.get(unit)
            quantity, pending = _confirmed(unit, total, own, rest, waits, check)
            put(sheet, row, name_col, obj.title)
            put(sheet, row, unit_col, None if unit is None else UNIT_LABELS[unit])
            put(sheet, row, first, quantity)
            text = join_limited([source.label for source in obj.sources])
            if obj.note is not None:
                text = f"{text}. {obj.note}" if text else obj.note
            if waits:
                text = f"{_review_note(rest, unit)} {text}".rstrip()
            if obj.incomplete:
                text = f"{_INCOMPLETE_NOTE} {text}".rstrip()
            put(sheet, row, first + 2, text or None)
            _write_check(sheet, row, first + 3, pending, check, traced)
