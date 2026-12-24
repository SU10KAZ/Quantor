"""Excel со списком замечаний CAD проекта (ADR-0066). Цен и величин здесь нет."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from io import BytesIO
from typing import Final

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter

from app.contracts.cad_remark_threads import CadRemarkListItem

# Те же названия, что `REMARK_TYPE_LABELS` в apps/web/src/lib/cad/remarks.ts.
TYPE_LABELS: Final[dict[str, str]] = {
    "missing_wall": "Пропущена стена",
    "false_wall": "Лишняя стена",
    "missing_door": "Пропущена дверь",
    "door_geometry": "Неверная геометрия двери",
    "missing_gate": "Пропущены ворота",
    "missing_glazing": "Пропущено остекление",
    "monolith": "Монолит",
    "room_boundary": "Граница помещения",
    "wrong_class": "Неверный класс",
    "route": "Трасса",
    "other": "Другое",
}

# Заголовок и ширина колонки.
_COLUMNS: Final[tuple[tuple[str, int], ...]] = (
    ("№", 6),
    ("Документ", 34),
    ("Лист", 34),
    ("Вид", 6),
    ("Тип", 24),
    ("Замечание", 60),
    ("Статус", 20),
    ("Исполнитель", 22),
    ("Автор", 22),
    ("Создано (UTC)", 18),
    ("Обновлено (UTC)", 18),
    ("Последний ответ", 50),
)
_DATE_FORMAT: Final = "dd.mm.yyyy hh:mm"


def _status(item: CadRemarkListItem) -> str:
    if item.status == "resolved":
        return "Закрыто"
    return "Исправлено, сверьте" if item.fixed_at is not None else "Открыто"


def _naive_utc(value: datetime) -> datetime:
    """Excel не знает часовых поясов: время пишется в UTC."""
    return value.astimezone(UTC).replace(tzinfo=None)


def workbook(items: list[CadRemarkListItem], replies: dict[tuple[uuid.UUID, str], str]) -> bytes:
    """`replies` - последний ответ по ключу (revision_id, remark_key)."""
    book = Workbook()
    sheet = book.worksheets[0]
    sheet.title = "Замечания"
    sheet.append([title for title, _ in _COLUMNS])
    for index, (_, width) in enumerate(_COLUMNS, 1):
        sheet.column_dimensions[get_column_letter(index)].width = width
        sheet.cell(1, index).font = Font(bold=True)

    for number, item in enumerate(items, 1):
        values: list[str | int | datetime] = [
            number,
            item.document,
            item.sheet_label,
            item.view,
            TYPE_LABELS.get(item.type, item.type),
            item.comment,
            _status(item),
            item.assignee.name if item.assignee else "",
            item.reviewer,
            _naive_utc(item.created_at),
            _naive_utc(item.updated_at),
            replies.get((item.revision_id, item.remark_key), ""),
        ]
        for column, value in enumerate(values, 1):
            cell = sheet.cell(number + 1, column)
            if isinstance(value, str):
                cell.value = ILLEGAL_CHARACTERS_RE.sub("", value)
                # Текст человека, начинающийся с «=», остаётся строкой, а не формулой.
                cell.data_type = "s"
            else:
                cell.value = value
                if isinstance(value, datetime):
                    cell.number_format = _DATE_FORMAT
            cell.alignment = Alignment(wrap_text=True, vertical="top")

    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = f"A1:{get_column_letter(len(_COLUMNS))}{len(items) + 1}"
    buffer = BytesIO()
    book.save(buffer)
    return buffer.getvalue()
