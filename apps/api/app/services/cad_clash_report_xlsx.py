"""Выгрузка сохранённой сверки АР и КР для проверки проектировщиком (ADR-0080)."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from datetime import UTC, datetime
from io import BytesIO
from itertools import chain

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from app.contracts.cad_clashes import (
    ClashHoldEntryRead,
    ClashReportRead,
    ClashSkippedCheckRead,
)

_Row = tuple[str | int | float | datetime | None, ...]
_CLASH_COLUMNS = (
    ("ID", 14),
    ("Код типа", 36),
    ("Серьёзность", 16),
    ("Статус", 16),
    ("Этаж", 20),
    ("Отметка (м)", 16),
    ("Оси", 20),
    ("Лист АР", 42),
    ("Лист КР", 42),
    ("Отклонение", 16),
    ("Допуск", 14),
    ("Площадь (м²)", 16),
    ("GlobalId АР", 28),
    ("GlobalId КР", 28),
    ("Описание", 60),
    ("Рекомендация", 52),
    ("Решение", 16),
    ("Fingerprint", 30),
)
_HOLD_COLUMNS = (
    ("Этаж", 20),
    ("Группа", 24),
    ("Лист АР", 42),
    ("Лист КР", 42),
    ("Статус", 24),
    ("Код типа", 36),
    ("Причина", 36),
    ("Подробности", 60),
)


def _sheet(
    book: Workbook, name: str, columns: tuple[tuple[str, int], ...], rows: Iterable[_Row]
) -> None:
    sheet: Worksheet = book.create_sheet(name)
    headers = tuple(label for label, _ in columns)
    for index, (_, width) in enumerate(columns, 1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    alignment = Alignment(wrap_text=True, vertical="top")
    for number, row in enumerate(chain((headers,), rows), 1):
        for column, value in enumerate(row, 1):
            cell = sheet.cell(number, column)
            if isinstance(value, str):
                cell.value = ILLEGAL_CHARACTERS_RE.sub("", value)
                # Даже подпись листа или текст, начинающийся с «=», остаётся строкой.
                cell.data_type = "s"
            else:
                cell.value = value
                if isinstance(value, datetime):
                    cell.number_format = "dd.mm.yyyy hh:mm"
            cell.alignment = alignment
            if number == 1:
                cell.font = Font(bold=True)
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions


def _clashes(report: ClashReportRead) -> Iterator[_Row]:
    for item in report.clashes:
        yield (
            item.clash_id,
            item.clash_type.value,
            item.severity.value,
            item.status.value,
            item.floor_label,
            item.elevation_mm / 1000 if item.elevation_mm is not None else None,
            item.axes_label,
            item.ar_sheet_ref,
            item.kr_sheet_ref,
            item.measured_value,
            item.tolerance_value,
            item.area_m2,
            item.global_id_ar,
            item.global_id_kr,
            item.description,
            item.recommendation,
            item.decision_state.value,
            item.clash_fingerprint,
        )


def _unverified(entries: Iterable[ClashHoldEntryRead | ClashSkippedCheckRead]) -> Iterator[_Row]:
    for item in entries:
        yield (
            item.floor_label,
            item.group_key,
            item.ar_sheet_ref,
            item.kr_sheet_ref,
            item.status.value,
            item.clash_type.value if isinstance(item, ClashSkippedCheckRead) else None,
            item.reason,
            item.detail,
        )


def _summary(report: ClashReportRead, project_label: str) -> Iterator[_Row]:
    computed = report.computed_at
    if computed is not None and computed.tzinfo is not None:
        computed = computed.astimezone(UTC).replace(tzinfo=None)
    summary = report.summary
    yield "Проект", project_label
    yield "Назначение", "Отчёт для проверки проектировщиком (submission_ready=false)."
    yield "stored_version", report.stored_version
    yield "schema_version", report.schema_version
    yield "computed_at (UTC)", computed
    yield "stale", report.stale
    yield "input_counts", ", ".join(map(str, report.inputs.input_counts))
    yield "Проверено этажей", summary.proven_floors
    yield "Не сверено этажей", summary.held_floors
    yield "Пропущено проверок", len(report.skipped_checks)
    confirmed = summary.confirmed
    yield "Подтверждено коллизий", confirmed if confirmed is not None else "Нет данных"
    for severity, count in summary.by_severity.items():
        yield f"Серьёзность · {severity.value}", count
    for kind, total in summary.by_type.items():
        yield f"Тип · {kind.value}", total if total is not None else "Не сверено"


def build_clash_report_xlsx(report: ClashReportRead, *, project_label: str = "Проект") -> bytes:
    book = Workbook()
    book.remove(book.worksheets[0])
    _sheet(book, "Коллизии АР-КР", _CLASH_COLUMNS, _clashes(report))
    entries: Iterable[ClashHoldEntryRead | ClashSkippedCheckRead] = chain(
        report.holds, report.skipped_checks
    )
    _sheet(book, "Не сверено (HOLD)", _HOLD_COLUMNS, _unverified(entries))
    _sheet(
        book,
        "Сводка и входы",
        (("Показатель", 48), ("Значение", 64)),
        _summary(report, project_label),
    )
    buffer = BytesIO()
    book.save(buffer)
    return buffer.getvalue()
