"""Отчёт о коллизиях АР и КР одним файлом HTML (ADR-0080).

Файл уходит за пределы портала: скриптов, внешних адресов и картинок в нём нет. Любая строка
отчёта считается недоверенной и попадает в разметку только через `esc`.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from html import escape
from typing import Final

from app.contracts.cad_clashes import (
    Box,
    ClashDecisionState,
    ClashItemRead,
    ClashReportRead,
    ClashSeverity,
    ClashType,
)

UNKNOWN: Final = "не определено"

TYPE_LABELS: Final[dict[ClashType, str]] = {
    ClashType.MONOLITH_CONCRETE_OFFSET: "Монолит АР и КР не совпадает",
    ClashType.MASONRY_IN_KR_CONCRETE: "Кладка в бетоне КР",
    ClashType.MASONRY_UNSUPPORTED: "Кладка без опоры в КР",
    ClashType.AXIS_OFFSET: "Смещение оси",
    ClashType.LEVEL_OR_SLAB_THICKNESS_MISMATCH: "Отметка или толщина плиты не совпадает",
    ClashType.KR_OLDER_THAN_AR: "Лист КР старше листа АР",
    ClashType.DOOR_IN_KR_CONCRETE: "Дверь в бетоне КР",
    ClashType.DOOR_OPENING_MISMATCH: "Размеры дверного проёма не совпадают",
    ClashType.SHAFT_BLOCKED_BY_SLAB: "Шахта перекрыта плитой",
    ClashType.SHAFT_VERTICAL_DISCONTINUITY: "Шахта прерывается по высоте",
    ClashType.STAIR_OPENING_MISMATCH: "Лестница не вписана в вырез плиты",
    ClashType.OPENING_LEVEL_MISMATCH: "Отметки проёма не совпадают",
}
SEVERITY_LABELS: Final[dict[ClashSeverity, str]] = {
    ClashSeverity.BLOCKER: "Критическая",
    ClashSeverity.MAJOR: "Существенная",
    ClashSeverity.MINOR: "Незначительная",
    ClashSeverity.INFO: "Для сведения",
}
_DECISIONS: Final[dict[ClashDecisionState, str]] = {
    ClashDecisionState.DRAFT: "Черновик, человеком не проверено",
    ClashDecisionState.PROMOTED: "Передано в замечания",
    ClashDecisionState.DISMISSED: "Отклонено как ложное срабатывание",
}

# Схема: зона коллизии вписана в поле слева, условные обозначения — справа.
_CENTER: Final = (140.0, 112.0)
_FIELD: Final = (190.0, 110.0)
_MIN_SIDE_MM: Final = 100.0
_BAR_PX: Final = 90.0
_LAYERS: Final[dict[str, str]] = {
    "kr": "КР",
    "ar": "АР: монолит, элементы",
    "masonry": "АР: кладка",
}
_MASONRY: Final = (ClashType.MASONRY_IN_KR_CONCRETE, ClashType.MASONRY_UNSUPPORTED)

_CSS: Final = """
:root {
  color-scheme: light dark;
  --bg: #f4f5f7; --surface: #ffffff; --text: #1b1f24; --muted: #57606a; --border: #d0d7de;
  --accent: #1f55c4; --bad: #a40e26; --warn: #7d4e00; --warn-soft: #fff4d6;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #0f1216; --surface: #181c22; --text: #e6eaef; --muted: #9da7b3; --border: #343b45;
    --accent: #9db4ff; --bad: #ff8f8f; --warn: #e8b455; --warn-soft: #33290f;
  }
}
* { box-sizing: border-box; }
body {
  margin: 0; background: var(--bg); color: var(--text);
  font: 16px/1.5 system-ui, sans-serif; overflow-wrap: anywhere;
}
main { max-width: 75rem; margin: 0 auto; padding: 1rem; }
h1 { font-size: 1.5rem; }
h2 { font-size: 1.2rem; margin-top: 0; }
h3 { font-size: 1rem; margin: 0; }
a { color: var(--accent); }
section, article, footer {
  margin: 1rem 0; padding: 1rem; background: var(--surface);
  border: 1px solid var(--border); border-radius: 8px;
}
dl { margin: .5rem 0; }
dl > div { padding: .3rem 0; border-bottom: 1px solid var(--border); }
dt, .muted, figcaption { color: var(--muted); }
dd { margin: 0; }
.banner { border-color: var(--warn); background: var(--warn-soft); }
.badge { font-weight: 600; }
.blocker { color: var(--bad); }
.major { color: var(--warn); }
.toc { margin: 0; padding-left: 1.2rem; }
.toc a { display: inline-block; min-height: 44px; padding: .6rem 0; }
.scroll { overflow-x: auto; }
table { width: 100%; border-collapse: collapse; }
th, td {
  min-width: 7rem; padding: .5rem; text-align: left; vertical-align: top;
  border-bottom: 1px solid var(--border);
}
th { color: var(--muted); font-weight: 600; }
figure { margin: .75rem 0; }
figcaption { font-size: .875rem; }
svg { display: block; width: 100%; max-width: 32rem; height: auto; }
svg text { font: 11px system-ui, sans-serif; fill: #1b1f24; }
svg .paper { fill: #ffffff; stroke: #d0d7de; }
svg .kr, svg .ar, svg .masonry { fill: none; stroke-width: 2; }
svg .kr { stroke: #1f5fd0; }
svg .ar { stroke: #3a3f47; }
svg .masonry { stroke: #b7791f; stroke-dasharray: 6 3; }
svg .clash { fill: #d1242f; fill-opacity: .3; stroke: #d1242f; }
svg .line { fill: none; stroke: #1b1f24; }
svg .empty { fill: none; stroke: #57606a; stroke-dasharray: 4 4; }
.response { margin-top: .75rem; padding: .75rem; border: 1px dashed var(--border); }
.response p { margin: 0 0 .5rem; }
.blank { height: 1.8rem; border-bottom: 1px solid var(--muted); }
@media (min-width: 48rem) {
  dl > div { display: grid; grid-template-columns: 16rem 1fr; gap: 1rem; }
}
@media print {
  :root {
    color-scheme: light;
    --bg: #ffffff; --surface: #ffffff; --text: #000000; --muted: #444444; --border: #999999;
    --accent: #000000; --bad: #8a0c20; --warn: #5c3a00; --warn-soft: #ffffff;
  }
  @page { margin: 15mm; }
  body { font-size: 10pt; }
  main { max-width: none; padding: 0; }
  article, figure, .response, tr { break-inside: avoid; }
  h2, h3 { break-after: avoid; }
  svg { max-width: 12cm; print-color-adjust: exact; -webkit-print-color-adjust: exact; }
  .toc a { min-height: 0; padding: 0; }
  .back { display: none; }
}
"""


def esc(value: object) -> str:
    """Экранировать текст. Адрес из данных читается так же, но ссылкой в файле не остаётся."""
    return escape(str(value), quote=True).replace("://", ":&#47;&#47;")


def number(value: float) -> str:
    if not math.isfinite(value):
        return UNKNOWN
    return f"{value:.3f}".rstrip("0").rstrip(".").replace(".", ",")


def as_utc(moment: datetime) -> datetime:
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)


def elevation_text(elevation_mm: int | None) -> str:
    if elevation_mm is None:
        return UNKNOWN
    return f"{elevation_mm / 1000:+.3f} м".replace(".", ",")


def measured_text(clash: ClashItemRead) -> str | None:
    """Измеренное значение с порогом. Перекрытие шахты расчёт отдаёт в м², остальное — в мм."""
    if clash.measured_value is None:
        return None
    limit = clash.tolerance_value
    area = clash.clash_type is ClashType.SHAFT_BLOCKED_BY_SLAB and limit is not None and limit < 1
    unit = "м²" if area else "мм"
    text = f"{number(clash.measured_value)} {unit}"
    return text if limit is None else f"{text} (порог {number(limit)} {unit})"


def box_size(box: Box | None) -> tuple[float, float] | None:
    if box is None:
        return None
    width, height = abs(box[2] - box[0]), abs(box[3] - box[1])
    return (width, height) if math.isfinite(width) and math.isfinite(height) else None


def _scale_step(limit_mm: float) -> float:
    """Круглая длина масштабной линейки, не больше `limit_mm`."""
    power = 10.0 ** math.floor(math.log10(limit_mm))
    return next((power * k for k in (5, 2) if power * k <= limit_mm), power)


def _rect(kind: str, width: float, height: float, gap: float = 0) -> str:
    x, y = _CENTER[0] - width / 2 - gap, _CENTER[1] - height / 2 - gap
    return (
        f'<rect class="{kind}" x="{x:.1f}" y="{y:.1f}" '
        f'width="{width + 2 * gap:.1f}" height="{height + 2 * gap:.1f}"/>'
    )


def _svg(clash: ClashItemRead) -> str:
    title = esc(f"Схема коллизии {clash.clash_id}")
    head = (
        f'<svg viewBox="0 0 440 240" role="img" aria-label="{title}">'
        '<rect class="paper" x="0.5" y="0.5" width="439" height="239"/>'
    )
    size = box_size(clash.bbox_mm)
    if size is None:
        return (
            f'{head}<rect class="empty" x="20" y="40" width="400" height="160"/>'
            f'<text x="20" y="24">{esc(clash.clash_id)}</text>'
            '<text x="40" y="115">Габарит коллизии на плане не определён.</text>'
            '<text x="40" y="133">Место смотрите по этажу, осям и листам.</text></svg>'
        )
    width, height = size
    scale = min(_FIELD[0] / max(width, _MIN_SIDE_MM), _FIELD[1] / max(height, _MIN_SIDE_MM))
    # Узкая зона рисуется не тоньше 3 точек, иначе её не видно.
    w, h = max(width * scale, 3), max(height * scale, 3)
    x, y = _CENTER[0] - w / 2, _CENTER[1] - h / 2
    layers = ("kr", "masonry") if clash.clash_type in _MASONRY else ("kr", "ar")
    frames = "".join(_rect(kind, w, h, 5 * i) for i, kind in enumerate(layers, 1))
    corners = f"{x:.1f},{y:.1f} {x + w:.1f},{y:.1f} {x + w:.1f},{y + h:.1f} {x:.1f},{y + h:.1f}"
    legend = [
        f'<line class="{kind}" x1="285" y1="{60 + 22 * i}" x2="309" y2="{60 + 22 * i}"/>'
        f'<text x="316" y="{64 + 22 * i}">{esc(_LAYERS[kind])}</text>'
        for i, kind in enumerate(layers)
    ]
    step = _scale_step(_BAR_PX / scale)
    bar = 20 + step * scale
    length = f"{number(step / 1000)} м" if step >= 1000 else f"{number(step)} мм"
    callout = f"{clash.clash_id}: {number(width)} × {number(height)} мм"
    return (
        f'{head}{frames}<polygon class="clash" points="{corners}"/>'
        f'<path class="line" d="M20 24H{_CENTER[0]:.1f}V{y:.1f}"/>'
        f'<text x="20" y="18">{esc(callout)}</text>{"".join(legend)}'
        '<rect class="clash" x="285" y="98" width="24" height="12"/>'
        '<text x="316" y="108">Зона коллизии</text>'
        f'<path class="line" d="M20 210V216H{bar:.1f}V210"/>'
        f'<text x="20" y="231">{esc(length)}</text></svg>'
    )


def _facts(rows: Iterable[tuple[str, object | None]]) -> str:
    cells = (
        f"<div><dt>{esc(name)}</dt><dd>{esc(UNKNOWN if value is None else value)}</dd></div>"
        for name, value in rows
    )
    return f"<dl>{''.join(cells)}</dl>"


def _table(headers: Sequence[str], rows: Iterable[Sequence[object]]) -> str:
    head = "".join(f'<th scope="col">{esc(name)}</th>' for name in headers)
    body = "".join(f"<tr>{''.join(f'<td>{esc(cell)}</td>' for cell in row)}</tr>" for row in rows)
    return (
        f'<div class="scroll"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>'
        "</div>"
    )


def _card(clash: ClashItemRead) -> str:
    size = box_size(clash.bbox_mm)
    point = f"{number(clash.cx_mm)}; {number(clash.cy_mm)}"
    rows: list[tuple[str, object | None]] = [
        ("Этаж", clash.floor_label),
        ("Корпус или секция", clash.group_key),
        ("Отметка", elevation_text(clash.elevation_mm)),
        ("Оси", clash.axes_label),
        ("Центр в координатах здания, мм", point if size else f"{point} (условно, центр плана)"),
        ("Лист АР", clash.ar_sheet_ref),
        ("Лист КР", clash.kr_sheet_ref),
        ("GlobalId АР", clash.global_id_ar),
        ("GlobalId КР", clash.global_id_kr),
        ("Решение", _DECISIONS[clash.decision_state]),
        ("Отпечаток", clash.clash_fingerprint),
    ]
    if (measured := measured_text(clash)) is not None:
        rows.append(("Измерено", measured))
    if clash.area_m2 is not None:
        rows.append(("Площадь", f"{number(clash.area_m2)} м²"))
    note = (
        "Схема по габариту коллизии. Рамки разделов показывают, что сравнивалось, и раздвинуты "
        "для наглядности. Контуры конструкций в отчёт не входят."
    )
    caption = f"<figcaption>{esc(note)}</figcaption>" if size else ""
    severity = esc(clash.severity.value)
    return (
        f'<article id="clash-{esc(clash.clash_id)}">'
        f"<h3>{esc(clash.clash_id)}. {esc(TYPE_LABELS[clash.clash_type])}</h3>"
        f'<p class="badge {severity}">{esc(SEVERITY_LABELS[clash.severity])} ({severity})</p>'
        f"<p>{esc(clash.description)}</p>"
        f"<figure>{_svg(clash)}{caption}</figure>{_facts(rows)}"
        f"<p><strong>Рекомендация.</strong> {esc(clash.recommendation)}</p>"
        '<div class="response"><p><strong>Ответ проектировщика</strong></p>'
        "<p>☐ Принято &nbsp; ☐ Отклонено &nbsp; ☐ Нужны данные</p>"
        '<p>Комментарий</p><div class="blank"></div><div class="blank"></div>'
        '<p>Фамилия, дата, подпись</p><div class="blank"></div></div>'
        '<p class="back"><a href="#contents">К содержанию</a></p></article>'
    )


def _summary(report: ClashReportRead) -> str:
    summary = report.summary
    moment = report.computed_at
    computed = f"{as_utc(moment):%d.%m.%Y %H:%M} UTC" if moment else None
    rows: list[tuple[str, object | None]] = [
        ("Рассчитано", computed),
        ("Версия хранения (stored_version)", report.stored_version),
        ("Этажей сверено", summary.proven_floors),
        ("Этажей не сверено", summary.held_floors),
        ("Подтверждено коллизий", summary.confirmed),
    ]
    for severity, label in SEVERITY_LABELS.items():
        # Без сверенных этажей ноль читался бы как «коллизий нет».
        count = None if summary.confirmed is None else summary.by_severity.get(severity, 0)
        rows.append((f"{label} ({severity.value})", count))
    rows.append(("Не сверено (holds)", len(report.holds)))
    rows.append(("Пропущено проверок (skipped_checks)", len(report.skipped_checks)))
    by_type = []
    for kind, label in TYPE_LABELS.items():
        found = summary.by_type.get(kind)
        by_type.append((label, "проверено не полностью" if found is None else found))
    return (
        f"<section><h2>Сводка</h2>{_facts(rows)}"
        f"{_table(('Тип коллизии', 'Подтверждено'), by_type)}</section>"
    )


def _banners(report: ClashReportRead) -> str:
    texts = []
    if report.holds or report.skipped_checks:
        texts.append(
            "Отчёт не является полной проверкой объекта. "
            f"Не сверено (HOLD): {len(report.holds)}. "
            f"Пропущено проверок (SKIPPED_NO_INPUT): {len(report.skipped_checks)}. "
            "Отсутствие коллизии в этих местах не означает, что её нет."
        )
    if report.stale:
        texts.append("Отчёт устарел: исходные данные изменились после расчёта.")
    return "".join(
        f'<section class="banner" role="note"><strong>Внимание.</strong> {esc(text)}</section>'
        for text in texts
    )


def _contents(report: ClashReportRead) -> str:
    items = "".join(
        f'<li><a href="#clash-{esc(c.clash_id)}">{esc(c.clash_id)}. '
        f"{esc(TYPE_LABELS[c.clash_type])}</a> "
        f'<span class="muted">{esc(SEVERITY_LABELS[c.severity])}, {esc(c.floor_label)}, '
        f"оси: {esc(c.axes_label or UNKNOWN)}</span></li>"
        for c in report.clashes
    )
    return (
        f'<section id="contents"><h2>Содержание</h2><ul class="toc">{items}'
        '<li><a href="#holds">Не сверено (HOLD_DO_NOT_GUESS)</a></li>'
        '<li><a href="#skipped">Пропущенные проверки (SKIPPED_NO_INPUT)</a></li></ul></section>'
    )


def _unchecked(report: ClashReportRead) -> str:
    holds = _table(
        ("Этаж", "Корпус или секция", "Отметка", "Лист АР", "Лист КР", "Причина", "Пояснение"),
        (
            (
                hold.floor_label,
                hold.group_key,
                elevation_text(hold.elevation_mm),
                hold.ar_sheet_ref or UNKNOWN,
                hold.kr_sheet_ref or UNKNOWN,
                hold.reason.value,
                hold.detail,
            )
            for hold in report.holds
        ),
    )
    skipped = _table(
        ("Этаж", "Корпус или секция", "Отметка", "Проверка", "Причина", "Пояснение"),
        (
            (
                check.floor_label,
                check.group_key,
                elevation_text(check.elevation_mm),
                TYPE_LABELS[check.clash_type],
                check.reason,
                check.detail,
            )
            for check in report.skipped_checks
        ),
    )
    empty = "<p>Записей нет.</p>"
    return (
        '<section id="holds"><h2>Не сверено (HOLD_DO_NOT_GUESS)</h2>'
        "<p>Посадка листов АР и КР не доказана, коллизии здесь не выводятся.</p>"
        f"{holds if report.holds else empty}</section>"
        '<section id="skipped"><h2>Пропущенные проверки (SKIPPED_NO_INPUT)</h2>'
        "<p>Для проверки не хватило исходных данных.</p>"
        f"{skipped if report.skipped_checks else empty}</section>"
    )


def render_clash_report_html(report: ClashReportRead, *, project_label: str = "Проект") -> str:
    """Собрать автономный отчёт. `project_label` — обезличенная подпись, её задаёт вызывающий."""
    title = f"Коллизии АР и КР: {project_label}"
    cards = "".join(_card(clash) for clash in report.clashes)
    if not cards:
        cards = "<section><p>Подтверждённых коллизий в отчёте нет.</p></section>"
    notes = ""
    if report.notes:
        items = "".join(f"<li>{esc(note)}</li>" for note in report.notes)
        notes = f"<section><h2>Примечания</h2><ul>{items}</ul></section>"
    policy = "default-src 'none'; style-src 'unsafe-inline'"
    return (
        '<!DOCTYPE html>\n<html lang="ru"><head><meta charset="utf-8">'
        f'<meta http-equiv="Content-Security-Policy" content="{policy}">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{esc(title)}</title><style>{_CSS}</style></head><body><main>"
        f"<h1>{esc(title)}</h1>{_banners(report)}{_summary(report)}{_contents(report)}"
        f"<h2>Коллизии</h2>{cards}{_unchecked(report)}{notes}"
        "<footer><p><strong>submission_ready=false.</strong> Это материал для проверки, а не "
        "официальное заключение. Автоматическая проверка не заменяет проверку и подпись "
        "инженера.</p></footer></main></body></html>\n"
    )
