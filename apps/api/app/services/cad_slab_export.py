"""Контрольный Excel по базовым плитам. Тома не складываются без проверки стыков."""

from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from app.contracts.cad_slab_preview import CadSlabEstimateRead


def _sheet(book: Workbook, name: str, headers: list[str], widths: list[int]) -> Worksheet:
    sheet: Worksheet = book.create_sheet(name)
    sheet.append(headers)
    for i, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(i)].width = width
        sheet.cell(1, i).font = Font(bold=True)
    sheet.freeze_panes = "B2"
    return sheet


def workbook(results: list[tuple[str, CadSlabEstimateRead]]) -> bytes:
    book = Workbook()
    book.remove(book.worksheets[0])
    summary = _sheet(
        book,
        "Предварительно",
        [
            "Том",
            "Исходный PDF",
            "Основание",
            "Базовые плиты, м³",
            "Строк",
            "Исключено",
            "Ревизия",
            "Задание",
            "SHA-256 PDF",
            "SHA-256 масок",
        ],
        [9, 54, 28, 24, 11, 15, 40, 40, 70, 70],
    )
    slabs = _sheet(
        book,
        "Плиты",
        [
            "Том",
            "Лист PDF",
            "Вид",
            "Корпус",
            "Этаж",
            "Верх, мм",
            "Толщина, мм",
            "Внутренние кольца",
            "Нетто, м²",
            "Плита, м³",
        ],
        [9, 12, 12, 16, 10, 15, 17, 22, 18, 18],
    )
    exclusions = _sheet(book, "Исключения", ["Том", "Лист или вид", "Причина"], [9, 18, 92])
    for i, (filename, result) in enumerate(results, 1):
        summary.append(
            [
                i,
                filename,
                "По этажам" if result.mode == "floor_assembly" else "По одному плану",
                result.subtotal_m3,
                len(result.rows),
                len(result.excluded),
                str(result.revision_id),
                str(result.job_id),
                result.source_sha256,
                result.inputs_sha256,
            ]
        )
        summary.cell(i + 1, 2).data_type = "s"
        summary.cell(i + 1, 4).number_format = "0.000000"
        for r in result.rows:
            slabs.append(
                [
                    i,
                    r.page,
                    r.view,
                    r.grid,
                    r.floor,
                    r.top_mm,
                    r.thickness_mm,
                    r.holes,
                    r.area_m2,
                    r.volume_m3,
                ]
            )
        for view, reason in result.excluded.items():
            exclusions.append([i, view, reason])
    for sheet in (summary, slabs, exclusions):
        sheet.auto_filter.ref = sheet.dimensions
    summary.append([])
    for text in (
        "Сценарий проверки, без инженерной приёмки. Не ВОР.",
        "Только базовые плиты. Без вертикалей, фундаментов, балок, капителей, лестниц и парапетов.",
        "Для отдельных планов толщина по локальной марке условно распространена на весь контур.",
        "Не суммируйте тома до проверки стыков и повторов. Пустая ячейка — нет расчёта.",
    ):
        summary.append([None, text])
    data = BytesIO()
    book.save(data)
    return data.getvalue()
