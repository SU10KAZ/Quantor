"""Отчёт HTML по итогу `verify_worker`: один файл без скриптов и внешних ссылок.

Оформление и экранирование - общие с отчётом инженера `tools.ifc_core.report`.
"""

from math import fsum, isfinite
from typing import Final

from tools.ifc_bridge.contracts import WorkerReport
from tools.ifc_core.moscow_profile import UNCHECKED_SUBMISSION_ITEMS
from tools.ifc_core.report import (
    _CSS,
    _UNCHECKED_ITEMS,
    _badge,
    _code,
    _esc,
    _facts,
    _list,
    _passed,
    _row,
    _section,
    _table,
)

_VOLUME_HEADERS: Final = ("GlobalId", "Объём, м³")
_INVENTORY_HEADERS: Final = ("Класс элементов", "Количество")
_CLASS_NAMES: Final[dict[str, str]] = {
    "IfcBuildingStorey": "Этажи",
    "IfcSlab": "Плиты",
    "IfcWall": "Стены",
    "IfcColumn": "Колонны",
    "IfcBeam": "Балки",
    "IfcOpeningElement": "Проёмы и отверстия",
    "IfcGrid": "Сетки осей",
}
_KIB: Final = 1024


def _is_clean(report: WorkerReport) -> bool:
    return (
        report.moscow_content_verified
        and report.assumption_count == 0
        and report.verification_ok is not False
        and not report.issues
        and not report.moscow_disallowed_entities
        and not report.moscow_schema_issues
    )


def _submission_section() -> str:
    """Собрать предупреждение, которое выводится при любом итоге проверки."""
    pending = [
        f"{_code(item)} — {_esc(_UNCHECKED_ITEMS.get(item, 'без описания'))}"
        for item in UNCHECKED_SUBMISSION_ITEMS
    ]
    return _section(
        "Готовность к сдаче не подтверждена",
        f"<p>{_badge('Не готово к сдаче', 'bad')} "
        f"{_code('submission_ready = False')}</p>",
        "<p>Проверен только файл IFC. До сдачи нужны внешние проверки:</p>",
        _list(pending, "Перечень пуст"),
    )


def _summary_section(report: WorkerReport) -> str:
    if _is_clean(report):
        verdict = _badge("ПРОЙДЕНО", "good")
    else:
        verdict = _badge("ЕСТЬ ЗАМЕЧАНИЯ", "bad")

    # Воркер передаёт только признак ReferenceView, а не строку из заголовка файла.
    if report.moscow_reference_view_ok:
        view = _code("ReferenceView_V1.2")
    else:
        view = _badge("ReferenceView_V1.2 не объявлен", "warn")

    if report.assumption_count:
        geometry = _badge("Черновик исключён из сверки объёмов", "warn")
    elif report.verification_ok is None:
        geometry = _badge("Не сверялась: ожидаемые плиты не переданы", "warn")
    else:
        geometry = _passed(report.verification_ok)

    rows = [
        ("Итог", verdict),
        ("IFC sha256", _code(report.ifc_sha256)),
        ("Профиль вида", view),
        ("Проверено элементов", _esc(report.checked_elements)),
        ("Профиль IFC Москвы", _passed(report.moscow_content_verified)),
        ("Сверка геометрии", geometry),
    ]
    if report.assumption_count > 0:
        rows.append(
            (
                "Допущения скилла (Quantor_Assumption)",
                (
                    f"{_esc(report.assumption_count)} "
                    f"{_badge('Черновик, не готово к сдаче', 'warn')}"
                ),
            )
        )
    return _section("Итог проверки", _facts(rows))


def _view_note_section() -> str:
    return _section(
        "О профиле CoordinationView",
        "<p>Файл не объявляет ReferenceView_V1.2. Прежняя выгрузка портала "
        "записывается в профиле CoordinationView: само по себе это не дефект файла, "
        "но требованиям Москвы к ReferenceView 1.2 такой файл не соответствует.</p>",
    )


def _format_size(size_bytes: int) -> str:
    if size_bytes < _KIB:
        return f"{size_bytes} Б"
    if size_bytes < _KIB**2:
        return f"{size_bytes / _KIB:.1f} КБ"
    return f"{size_bytes / _KIB**2:.1f} МБ"


def _inventory_section(report: WorkerReport) -> str:
    parts = [_facts((("Размер файла", _esc(_format_size(report.size_bytes))),))]
    if report.model_inventory:
        rows = [
            _row(_INVENTORY_HEADERS, (_esc(_CLASS_NAMES.get(name, name)), _esc(count)))
            for name, count in report.model_inventory
        ]
        parts.append(_table(_INVENTORY_HEADERS, rows))
    else:
        parts.append(_list((), "Данных о составе по классам нет"))
    return _section("Состав модели IFC", *parts)


def _volumes_section(report: WorkerReport) -> str:
    title = "Измеренные объёмы"
    if report.assumption_count:
        return _section(title, "<p>Черновик исключён из объёмов</p>")
    volumes = sorted(report.measured_volumes_m3.items())
    for global_id, volume in volumes:
        if not isfinite(volume):
            raise ValueError(f"объём должен быть конечным числом: {global_id}")
    if not volumes:
        return _section(title, _list((), "Объёмы не измерялись"))
    rows = [
        _row(_VOLUME_HEADERS, (_code(global_id), f"{volume:.4f} м³"))
        for global_id, volume in volumes
    ]
    total = fsum(volume for _, volume in volumes)
    rows.append(
        _row(
            _VOLUME_HEADERS,
            ("<strong>Итого</strong>", f"<strong>{total:.4f} м³</strong>"),
        )
    )
    return _section(title, _table(_VOLUME_HEADERS, rows))


def render_verification_report(
    report: WorkerReport,
    *,
    title: str = "Отчёт проверки IFC Quantor",
) -> str:
    """Вернуть самодостаточный документ HTML5 на русском языке.

    Бесконечный или неопределённый объём - ошибка `ValueError`.
    """
    sections = [_summary_section(report), _submission_section()]
    if not report.moscow_reference_view_ok:
        sections.append(_view_note_section())
    sections += [
        _inventory_section(report),
        _section(
            "Недопустимые сущности",
            _list([_code(i) for i in report.moscow_disallowed_entities], "Не найдены"),
        ),
        _section(
            "Замечания схемы",
            _list([_esc(i) for i in report.moscow_schema_issues], "Замечаний нет"),
        ),
        _section(
            "Замечания проверки",
            _list([_esc(i) for i in report.issues], "Замечаний нет"),
        ),
        _volumes_section(report),
    ]
    body = "\n".join(sections)
    return f"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy"
 content="default-src 'none'; style-src 'unsafe-inline'">
<title>{_esc(title)}</title>
<style>{_CSS}</style>
</head>
<body>
<main>
<h1>{_esc(title)}</h1>
{body}
</main>
</body>
</html>
"""
