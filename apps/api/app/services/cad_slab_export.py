"""Контрольный Excel по базовым плитам. Тома не складываются без проверки стыков."""

from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from app.contracts.cad_sheet_volumes import CadSheetVolumesRead
from app.contracts.cad_slab_preview import CadSlabEstimateRead

_KINDS = {
    "slab": "Плита",
    "zone": "Участок",
    "beam": "Балки",
    "capital": "Капители",
    "upright": "Стены и колонны",
    "sheet": "Лист",
    "stairs": "Лестницы",
    "review": "Спорные контуры",
}
_DRAFT = "черновик по контурам КР"


def _sheet(book: Workbook, name: str, headers: list[str], widths: list[int]) -> Worksheet:
    sheet: Worksheet = book.create_sheet(name)
    sheet.append(headers)
    for i, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(i)].width = width
        sheet.cell(1, i).font = Font(bold=True)
    sheet.freeze_panes = "B2"
    return sheet


def _add(sheet: Worksheet, values: list[object]) -> None:
    """Подписи чертежа — только текст: строка с «=» не должна стать формулой."""
    sheet.append(values)
    for cell, value in zip(sheet[sheet.max_row], values, strict=True):
        if isinstance(value, str):
            cell.data_type = "s"


def _by_sheets(sheet: Worksheet, volume: int, data: CadSheetVolumesRead) -> None:
    """Объём по листам, как его отдал расчёт. Нет числа — пустая ячейка, а не ноль."""
    empty: list[object] = [None] * 10
    if data.hold:
        _add(sheet, [volume, None, "Не посчитано", "Том", data.hold, None, *empty])
        return
    for r in data.rows:
        basis = f"{r.basis} · лист {r.above}" if r.above else r.basis
        head = [volume, r.view, "Посчитано", _KINDS[r.kind], basis, ", ".join(r.elements)]
        size = [r.area_m2, r.size_mm, r.base_mm, r.plates, r.volume_m3]
        _add(sheet, [*head, *size, r.repeated_m2, r.repeated_sheet, None, None, None])
    for g in data.not_counted:
        head = [volume, g.view, "Не посчитано", _KINDS[g.kind], g.reason, ", ".join(g.elements)]
        _add(sheet, [*head, g.area_m2, *empty[:6], g.candidate_mm, g.candidate_m3, None])
    for state, title, pages in (
        ("Без контуров", "Планы без единого контура", data.unmasked_pages),
        ("Без плана", "Разрезы, узлы, общие данные", data.other_pages),
    ):
        if pages:
            numbers = ", ".join(map(str, pages))
            _add(sheet, [volume, None, state, "Листы", f"{title}: {numbers}", None, *empty])
    for s in data.sheets:
        if s.note:
            _add(sheet, [volume, s.view, "Замечание", "Лист", s.note, None, *empty])
    for kind, total in data.volumes_m3.items():
        _add(sheet, [volume, None, "Итог", _KINDS[kind], _DRAFT, None, *empty[:9], total])
    _add(sheet, [volume, None, "Итог", "Том", _DRAFT, None, *empty[:9], data.total_m3])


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
            "Версия файла",
            "Задание",
            "SHA-256 PDF",
            "SHA-256 контуров",
            "Капители сверх плит, м³",
            "Вычтено из стен и колонн, м³",
            "Стены и колонны по низу, м³",
            "Альтернатива по верху, м³",
            "Интервалов по низу",
            "Стены и колонны до вычета, м³",
            "Интервалов до вычета",
            "По листам КР, черновик, м³",
            "Не посчитано по листам КР, мест",
        ],
        [9, 54, 28, 24, 11, 15, 40, 40, 70, 70, 28, 29, 26, 30, 23, 30, 25, 28, 32],
    )
    by_sheets = _sheet(
        book,
        "Черновик по контурам КР",
        [
            "Том",
            "Вид",
            "Состояние",
            "Элемент",
            "Основание или причина",
            "Контуры",
            "Площадь, м²",
            "Толщина или высота, мм",
            "Из неё плита, мм",
            "Плит",
            "Объём, м³",
            "Вычтен повтор, м²",
            "Повтор на листе",
            "Справочная толщина, мм",
            "Справочно, не в сумме, м³",
            "Итог, м³",
        ],
        [9, 12, 16, 18, 80, 40, 15, 25, 19, 9, 15, 20, 18, 25, 28, 15],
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
            "Источник отметки",
            "Разрез, стр. PDF",
        ],
        [9, 12, 12, 16, 10, 15, 17, 22, 18, 18, 24, 20],
    )
    exclusions = _sheet(book, "Исключения", ["Том", "Лист или вид", "Причина"], [9, 18, 92])
    joints = _sheet(
        book,
        "Примыкания",
        [
            "Том",
            "Корпус",
            "Этаж",
            "Вид",
            "Капители",
            "Из них восстановлено",
            "Добавка вниз, м³",
            "Следующий вид",
            "Просвет, мм",
            "Контуры стен и колонн",
            "До вычета, м³",
            "Вычет, м³",
            "По низу, м³",
            "Альтернатива по верху, м³",
        ],
        [9, 12, 10, 12, 14, 24, 21, 18, 16, 23, 17, 15, 17, 30],
    )
    checks = _sheet(
        book,
        "Контуры вне суммы",
        [
            "Том",
            "Вид",
            "Верх, мм",
            "Толщина, мм",
            "Кольца",
            "Контур, м²",
            "Условно, м³",
            "Проверка",
            "Контур",
            "Корпус",
            "Этаж",
        ],
        [9, 12, 16, 16, 12, 18, 18, 92, 26, 12, 10],
    )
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
                result.joints.capital_extra_m3 if result.joints else None,
                result.joints.overlap_m3 if result.joints else None,
                result.joints.vertical_net_m3 if result.joints else None,
                result.joints.upper_net_m3 if result.joints else None,
                sum(r.vertical_net_m3 is not None for r in result.joints.floors)
                if result.joints and not result.joints.gross_only
                else None,
                result.joints.gross_m3 if result.joints else None,
                sum(r.gross_m3 is not None for r in result.joints.floors)
                if result.joints
                else None,
                result.sheet_volumes.total_m3 if result.sheet_volumes else None,
                len(result.sheet_volumes.not_counted)
                if result.sheet_volumes and not result.sheet_volumes.hold
                else None,
            ]
        )
        if result.sheet_volumes:
            _by_sheets(by_sheets, i, result.sheet_volumes)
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
                    {
                        "plan": "Марка плана",
                        "table": "Таблица этажей",
                        "section": "Сечения и разрез",
                    }.get(r.level_source or ""),
                    r.section_page,
                ]
            )
        for view, reason in result.excluded.items():
            exclusions.append([i, view, reason])
        if result.joints:
            for floor in result.joints.floors:
                joints.append(
                    [
                        i,
                        floor.grid,
                        floor.floor,
                        floor.view,
                        None if result.joints.gross_only else floor.capital_count,
                        None if result.joints.gross_only else floor.recovered_count,
                        floor.capital_extra_m3,
                        floor.upper_view,
                        floor.gap_mm,
                        floor.vertical_count,
                        floor.gross_m3,
                        floor.overlap_m3,
                        floor.vertical_net_m3,
                        floor.upper_net_m3,
                    ]
                )
        for r in result.review_plans:
            checks.append(
                [
                    i,
                    r.view,
                    r.top_mm,
                    r.thickness_mm,
                    r.holes,
                    r.area_m2,
                    r.volume_m3,
                    result.excluded[r.view if r.view in result.excluded else str(r.page)],
                    r.mask_id,
                    r.grid,
                    r.floor,
                ]
            )
            if r.mask_id is not None:
                checks.cell(checks.max_row, 9).data_type = "s"
    for sheet in (summary, by_sheets, slabs, exclusions, joints, checks):
        if sheet in (by_sheets, joints, checks) and sheet.max_row == 1:
            book.remove(sheet)
            continue
        sheet.auto_filter.ref = sheet.dimensions
    if by_sheets.max_row > 1:
        by_sheets.append([])
        for text in (
            "Черновик по контурам КР, человеком не проверено. Не ВОР.",
            "Посчитано не всё: строки «Не посчитано» в сумму не входят, справочный объём — тоже.",
            "С монолитом по АР и с базовыми плитами не складывать: это те же конструкции. "
            "Тома не складывать до проверки повторов.",
        ):
            by_sheets.append([None, text])
    summary.append([])
    for text in (
        "Сценарий проверки, без инженерной приёмки. Не ВОР.",
        "Базовые плиты, капители, стены и колонны показаны отдельно. "
        "Без фундаментов, балок, лестниц и парапетов.",
        "По листам КР — отдельный черновик по контурам, с базовыми плитами не складывать.",
        "Для отдельных планов толщина по локальной марке условно распространена на весь контур.",
        "Примыкания: в объёме после вычета учтена добавка капителей следующей плиты.",
        "До вычета — объединение стен и колонн по нижнему сечению. "
        "Не складывать с объёмами после вычета или с капителями.",
        "По низу и по верху — альтернативы, не складывать. Сверьте сечения и высоты по разрезам.",
        "Не суммируйте тома до проверки стыков и повторов. Пустая ячейка — нет расчёта.",
    ):
        summary.append([None, text])
    data = BytesIO()
    book.save(data)
    return data.getvalue()
