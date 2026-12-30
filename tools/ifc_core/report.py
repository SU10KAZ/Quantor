"""Сравнение ревизий и отчёт инженера: строка ведомости -> GlobalId -> место в PDF.

Отчёт - один файл HTML без скриптов и внешних ссылок. Любая строка из данных
проходит через `_esc`: текст PDF и ответы резолвера считаются недоверенными.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from html import escape
from typing import Final, Literal

from .contracts import (
    EvidenceRef,
    QuantityLine,
    ResolutionSource,
    ResolvedElement,
    ReviewStatus,
)
from .moscow_profile import MoscowProfileReport
from .pipeline import PipelineOutput, _net_area_m2, explain_quantity

_Tone = Literal["good", "bad", "warn"]

_REVIEW_STATUS: Final[dict[ReviewStatus, str]] = {
    "ambiguous": "Неоднозначно",
    "missing": "Нет данных",
    "conflict": "Противоречие",
    "error": "Ошибка",
}
_SOURCE: Final[dict[ResolutionSource, str]] = {
    "confirmed": "Подтверждено человеком",
    "auto_parsed": "Разобрано автоматически",
    "ai_resolved": "Выбрано ИИ",
    "rule_derived": "Выведено правилом",
    "skill_assumption": "Допущение скилла — требует проверки инженера",
}
_UNCHECKED_ITEMS: Final[dict[str, str]] = {
    "msk77_georeferencing": "привязка к системе координат МСК-77",
    "moscow_psets_and_classification": "наборы свойств и классификация Москвы",
    "clashes_and_xml_schedules": "коллизии и ведомости XML",
    "npm_vpm_fbx_package": "комплект НПМ и ВПМ в формате FBX",
}
_LEDGER_HEADERS: Final = (
    "Строка",
    "Марка",
    "Тип",
    "GlobalId",
    "Отметки, мм",
    "Объём нетто",
    "Формула",
    "Статус",
)
_REVIEW_HEADERS: Final = ("Элемент", "Статус", "Причина", "Варианты", "Источники")
_MODIFIED_HEADERS: Final = (
    "Элемент",
    "GlobalId",
    "Отметки, мм",
    "Объём, м³",
    "Δ, м³",
    "GlobalId сохранён",
)
_CHECK_HEADERS: Final = ("Проверка", "Поле", "Итог")

_CSS: Final = """
:root {
  color-scheme: light dark;
  --bg: #f4f5f7; --surface: #ffffff; --text: #1b1f24; --muted: #57606a;
  --border: #d0d7de; --good: #116329; --bad: #a40e26; --warn: #7d4e00;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #0f1216; --surface: #181c22; --text: #e6eaef; --muted: #9da7b3;
    --border: #343b45; --good: #5fd07a; --bad: #ff8f8f; --warn: #e8b455;
  }
}
* { box-sizing: border-box; }
body {
  margin: 0; background: var(--bg); color: var(--text);
  font: 16px/1.5 system-ui, sans-serif; overflow-wrap: anywhere;
}
main { max-width: 90rem; margin: 0 auto; padding: 1rem; }
h1 { font-size: 1.5rem; }
h2 { font-size: 1.2rem; margin-top: 0; }
h3 { font-size: 1rem; }
section {
  margin: 1rem 0; padding: 1rem; background: var(--surface);
  border: 1px solid var(--border); border-radius: 8px;
}
dl > div { padding: .4rem 0; border-bottom: 1px solid var(--border); }
dt, .muted { color: var(--muted); }
dd { margin: 0; }
ul { margin: 0; padding-left: 1.2rem; }
code, pre { font: .875rem/1.5 ui-monospace, monospace; }
pre { white-space: pre-wrap; }
summary { min-height: 44px; padding: .6rem 0; cursor: pointer; }
.badge { font-weight: 600; }
.good { color: var(--good); }
.bad { color: var(--bad); }
.warn { color: var(--warn); }
.triage { display: grid; gap: 1rem; }
.triage > div {
  min-width: 0; padding: .75rem; border: 1px solid var(--border); border-radius: 8px;
}
.triage h3, .triage p { margin: 0; }
.count { font-size: 2rem; font-weight: 600; font-variant-numeric: tabular-nums; }
table{ width: 100%; border-collapse: collapse; }
th, td { padding: .5rem; text-align: left; vertical-align: top; }
th { color: var(--muted); font-weight: 600; }
tr { border-bottom: 1px solid var(--border); }
tr.main { border-bottom: 0; }
@media (max-width: 63.99rem) {
  thead { display: none; }
  table, tbody, tr, td { display: block; }
  td { padding: .25rem 0; }
  td[data-label]::before {
    content: attr(data-label); display: block;
    color: var(--muted); font-size: .875rem;
  }
}
@media (min-width: 48rem) {
  dl > div { display: grid; grid-template-columns: 16rem 1fr; gap: 1rem; }
  .triage { grid-template-columns: repeat(3, minmax(0, 1fr)); }
}
"""


@dataclass(frozen=True, slots=True)
class ModifiedElementDiff:
    """Элемент с тем же ключом, но другими данными; отметки - `(низ, верх)`."""

    element_key: str
    global_id: str
    before_volume_m3: float
    after_volume_m3: float
    delta_volume_m3: float
    before_elev_mm: tuple[int, int]
    after_elev_mm: tuple[int, int]
    global_id_preserved: bool


@dataclass(frozen=True, slots=True)
class RevisionDiff:
    """Разница двух сборок по построенным элементам, в порядке ключей.

    `unchanged_global_ids` содержит только сохранившиеся GlobalId; доля потерянных
    видна по `unchanged_stability_ratio`. Смена `resolution_source` геометрию не
    меняет, поэтому перечислена отдельно, в `source_changed_keys`.
    """

    unchanged_global_ids: tuple[str, ...]
    modified: tuple[ModifiedElementDiff, ...]
    added_keys: tuple[str, ...]
    removed_keys: tuple[str, ...]
    unchanged_stability_ratio: float
    source_changed_keys: tuple[str, ...] = ()


def _elements_by_key(output: PipelineOutput) -> dict[str, ResolvedElement]:
    elements = {element.element_key: element for element in output.build.elements}
    if len(elements) != len(output.build.elements):
        raise ValueError("duplicate_element_key")
    return {k: e for k, e in elements.items() if not e.has_skill_assumption}


def _content(element: ResolvedElement) -> tuple[object, ...]:
    """Данные, при совпадении которых элемент считается неизменённым."""
    return (
        element.kind,
        element.mark,
        element.storey,
        element.plan_polygon_mm.outer,
        element.plan_polygon_mm.holes,
        element.bottom_mm,
        element.top_mm,
    )


def _volume_m3(element: ResolvedElement, ledger: dict[str, float]) -> float:
    """Взять объём из ведомости, а без строки - посчитать по контуру и высоте."""
    volume = ledger.get(element.element_key)
    if volume is not None:
        return volume
    height_m = (element.top_mm - element.bottom_mm) / 1000
    return _net_area_m2(element.plan_polygon_mm) * height_m


def diff_revisions(before: PipelineOutput, after: PipelineOutput) -> RevisionDiff:
    """Сравнить построенные элементы двух сборок по `element_key`.

    Элемент, ушедший из построенных в очередь вопросов, попадает в `removed_keys`.
    """
    old, new = _elements_by_key(before), _elements_by_key(after)
    old_ledger = {line.element_key: line.net_volume_m3 for line in before.quantities}
    new_ledger = {line.element_key: line.net_volume_m3 for line in after.quantities}

    unchanged_count = 0
    preserved_ids: list[str] = []
    modified: list[ModifiedElementDiff] = []
    for key in sorted(old.keys() & new.keys()):
        was, now = old[key], new[key]
        preserved = was.global_id == now.global_id
        if _content(was) == _content(now):
            unchanged_count += 1
            if preserved:
                preserved_ids.append(now.global_id)
            continue
        before_m3 = _volume_m3(was, old_ledger)
        after_m3 = _volume_m3(now, new_ledger)
        modified.append(
            ModifiedElementDiff(
                element_key=key,
                global_id=now.global_id,
                before_volume_m3=before_m3,
                after_volume_m3=after_m3,
                delta_volume_m3=after_m3 - before_m3,
                before_elev_mm=(was.bottom_mm, was.top_mm),
                after_elev_mm=(now.bottom_mm, now.top_mm),
                global_id_preserved=preserved,
            )
        )
    return RevisionDiff(
        unchanged_global_ids=tuple(preserved_ids),
        modified=tuple(modified),
        added_keys=tuple(sorted(new.keys() - old.keys())),
        removed_keys=tuple(sorted(old.keys() - new.keys())),
        unchanged_stability_ratio=(
            len(preserved_ids) / unchanged_count if unchanged_count else 1.0
        ),
        source_changed_keys=tuple(
            key
            for key in sorted(old.keys() & new.keys())
            if old[key].resolution_source != new[key].resolution_source
        ),
    )


def _esc(value: object) -> str:
    return escape(str(value), quote=True)


def _code(value: object) -> str:
    return f"<code>{_esc(value)}</code>"


def _badge(text: str, tone: _Tone) -> str:
    return f'<span class="badge {tone}">{_esc(text)}</span>'


def _passed(ok: bool) -> str:
    return _badge("Пройдено", "good") if ok else _badge("Не пройдено", "bad")


def _list(items: Sequence[str], empty: str) -> str:
    """Собрать список из готовых фрагментов HTML."""
    if not items:
        return f'<p class="muted">{_esc(empty)}</p>'
    return "<ul>" + "".join(f"<li>{item}</li>" for item in items) + "</ul>"


def _facts(rows: Sequence[tuple[str, str]]) -> str:
    """Собрать пары «подпись - значение»; значения - готовый HTML."""
    body = "".join(
        f"<div><dt>{_esc(name)}</dt><dd>{value}</dd></div>" for name, value in rows
    )
    return f"<dl>{body}</dl>"


def _row(headers: Sequence[str], cells: Sequence[str], css_class: str = "") -> str:
    """Собрать строку таблицы; ячейки - готовый HTML."""
    body = "".join(
        f'<td data-label="{_esc(header)}">{cell}</td>'
        for header, cell in zip(headers, cells, strict=True)
    )
    return f'<tr class="{css_class}">{body}</tr>'


def _table(headers: Sequence[str], rows: Sequence[str]) -> str:
    head = "".join(f'<th scope="col">{_esc(header)}</th>' for header in headers)
    body = "\n".join(rows)
    return f"<table><thead><tr>{head}</tr></thead>\n<tbody>{body}</tbody></table>"


def _section(title: str, *parts: str) -> str:
    body = "\n".join(parts)
    return f"<section>\n<h2>{_esc(title)}</h2>\n{body}\n</section>"


def _evidence_html(evidence_id: str, evidence: EvidenceRef | None) -> str:
    if evidence is None:
        return f"{_code(evidence_id)}: {_badge('источник не найден', 'bad')}"
    bbox = ", ".join(f"{value:g}" for value in evidence.bbox_pt)
    text = "без текста" if evidence.source_text is None else f"«{evidence.source_text}»"
    return (
        f"{_code(evidence_id)}: стр. {evidence.page}, "
        f"ревизия {_code(evidence.revision_id)}, bbox_pt ({_esc(bbox)}), "
        f"вид {_code(evidence.kind)}, текст: {_esc(text)}, "
        f"документ sha256 {_code(evidence.document_sha256)}"
    )


def _evidence_list(
    evidence_ids: Sequence[str], evidences: dict[str, EvidenceRef]
) -> str:
    items = [_evidence_html(item, evidences.get(item)) for item in evidence_ids]
    return _list(items, "Источники не указаны")


def _alternatives(alternatives: Sequence[str]) -> str:
    return _list([_esc(item) for item in alternatives], "Других вариантов нет")


def _incomplete_reasons(output: PipelineOutput) -> str:
    reasons: list[str] = []
    if output.build.review_queue:
        reasons.append(f"вопросов инженеру: {len(output.build.review_queue)}")
    if output.build.skill_assumption_count:
        reasons.append("допущения скилла исключены из принятого IFC и объёмов")
    unverified = sum(not line.verified for line in output.quantities)
    if unverified:
        reasons.append(f"строк без замера по IFC: {unverified}")
    if not output.build.elements:
        reasons.append("не построено ни одного элемента")
    return _esc("; ".join(reasons) or "причина не указана")


def _summary_section(output: PipelineOutput) -> str:
    build = output.build
    rows = [
        ("Сборка", _code(build.build_id)),
        ("IFC sha256", _code(build.ifc_sha256 or "файл IFC не создан")),
    ]
    if build.complete:
        rows.append(("Полнота", _badge("Полная", "good")))
    else:
        rows.append(("Полнота", _badge("Неполная — есть вопросы", "warn")))
        rows.append(("Почему неполная", _incomplete_reasons(output)))

    report = output.verification
    if report is None:
        rows.append(("Проверка IFC", _badge("Не выполнялась", "bad")))
    else:
        rows.append(("Проверка IFC", _passed(report.ok)))
        if report.ifc_sha256 != build.ifc_sha256:
            rows.append(("Файл проверки", _badge("Проверен другой файл IFC", "bad")))
        issues = [_esc(issue) for issue in report.issues]
        rows.append(("Проверено элементов", _esc(report.checked_elements)))
        rows.append(("Замечания проверки", _list(issues, "Замечаний нет")))
    assumptions = build.skill_assumption_count
    rows.append(("Построено элементов", _esc(len(build.elements) - assumptions)))
    if assumptions:
        rows.append(("Допущения скилла", _badge("Черновик, complete = False", "warn")))
    rows.append(("Строк ведомости", _esc(len(output.quantities))))
    return _section("Сводка сборки", _facts(rows))


def _triage_column(
    title: str, tone: _Tone, note: str, items: Sequence[tuple[str, str]]
) -> str:
    """Собрать колонку: число и список пар «название - ключ элемента»."""
    parts = [
        f'<h3 class="{tone}">{_esc(title)}</h3>',
        f'<p class="count">{len(items)}</p>',
        f'<p class="muted">{_esc(note)}</p>',
    ]
    if items:
        rows = [f"{_esc(name)} — {_code(key)}" for name, key in items]
        parts.append(f"<details><summary>Список</summary>{_list(rows, '')}</details>")
    return "<div>" + "\n".join(parts) + "</div>"


def _triage_section(output: PipelineOutput) -> str:
    """Показать, что готово, а что ждёт решения инженера."""
    groups: dict[ResolutionSource, list[tuple[str, str]]] = {
        source: [] for source in _SOURCE
    }
    for element in output.build.elements:
        source: ResolutionSource = (
            "skill_assumption"
            if element.has_skill_assumption
            else element.resolution_source
        )
        groups[source].append((element.mark, element.element_key))
    pending = [
        (_REVIEW_STATUS[item.status], item.element_key)
        for item in output.build.review_queue
    ]
    columns = (
        _triage_column(
            _SOURCE["confirmed"], "good", "Принято инженером", groups["confirmed"]
        ),
        _triage_column(
            _SOURCE["auto_parsed"], "good", "Однозначный разбор", groups["auto_parsed"]
        ),
        _triage_column(
            _SOURCE["ai_resolved"], "good", "Выбор по источникам", groups["ai_resolved"]
        ),
        _triage_column(
            _SOURCE["rule_derived"], "good", "Расчёт по правилу", groups["rule_derived"]
        ),
        _triage_column(
            _SOURCE["skill_assumption"],
            "warn" if groups["skill_assumption"] else "good",
            "Исключено из принятого IFC и объёмов",
            groups["skill_assumption"],
        ),
        _triage_column(
            "Требует решения инженера",
            "warn" if pending else "good",
            "Конфликты, пропуски и ошибки",
            pending,
        ),
    )
    return _section(
        "Что готово и что решить", f'<div class="triage">{"".join(columns)}</div>'
    )


def _ledger_rows(
    line: QuantityLine, element: ResolvedElement, output: PipelineOutput
) -> str:
    """Собрать строку ведомости и под ней раскрывающееся обоснование."""
    status = (
        _badge("Проверено", "good") if line.verified else _badge("Не проверено", "bad")
    )
    cells = (
        _code(line.line_id),
        _esc(line.mark),
        _esc(line.kind),
        _code(line.global_id),
        f"{element.bottom_mm}..{element.top_mm}",
        f"{line.net_volume_m3:.6f} м³",
        _esc(line.formula),
        status,
    )
    details = "\n".join(
        (
            "<details><summary>Обоснование и источники</summary>",
            f"<h3>Основание</h3><p>{_esc(_SOURCE[element.resolution_source])}</p>",
            f"<h3>Выбор отметок</h3><p>{_esc(element.decision.reason)}</p>",
            f"<h3>Варианты</h3>{_alternatives(element.decision.alternatives)}",
            f"<h3>Источники</h3>{_evidence_list(line.evidence_ids, output.evidences)}",
            "<h3>Полное объяснение</h3>",
            f"<pre>{_esc(explain_quantity(line.line_id, output))}</pre>",
            "</details>",
        )
    )
    return (
        _row(_LEDGER_HEADERS, cells, "main")
        + f'\n<tr><td colspan="{len(_LEDGER_HEADERS)}">{details}</td></tr>'
    )


def _ledger_section(output: PipelineOutput) -> str:
    title = "Ведомость объёмов"
    if not output.quantities:
        return _section(title, '<p class="muted">Строк ведомости нет</p>')
    elements = _elements_by_key(output)
    rows: list[str] = []
    for line in output.quantities:
        element = elements.get(line.element_key)
        if element is None:
            raise ValueError(f"элемент строки не найден: {line.element_key}")
        rows.append(_ledger_rows(line, element, output))
    return _section(title, _table(_LEDGER_HEADERS, rows))


def _review_section(output: PipelineOutput) -> str:
    title = "Вопросы инженеру"
    rows = [
        _row(
            _REVIEW_HEADERS,
            (
                _code(item.element_key),
                f"{_badge(_REVIEW_STATUS[item.status], 'warn')} {_code(item.status)}",
                _esc(item.reason),
                _alternatives(item.alternatives),
                _evidence_list(item.evidence_ids, output.evidences),
            ),
        )
        for item in output.build.review_queue
    ]
    for element in output.build.elements:
        if not element.has_skill_assumption:
            continue
        refs = element.assumptions or element.decision.assumptions
        questions = [
            _esc(f"{ref.question_for_engineer} {ref.rationale}") for ref in refs
        ]
        rows.append(
            _row(
                _REVIEW_HEADERS,
                (
                    _code(element.element_key),
                    _badge(_SOURCE["skill_assumption"], "warn"),
                    _list(questions, "Нужно уточнить основание допущения"),
                    _alternatives(tuple(a for ref in refs for a in ref.alternatives)),
                    _evidence_list(element.evidence_ids, output.evidences),
                ),
            )
        )
    if not rows:
        return _section(title, "<p>Открытых вопросов нет</p>")
    return _section(title, _table(_REVIEW_HEADERS, rows))


def _moscow_section(report: MoscowProfileReport, output: PipelineOutput) -> str:
    checks = (
        ("Синтаксис STEP", "spf_ok", report.spf_ok),
        ("Схема IFC4", "ifc4_ok", report.ifc4_ok),
        ("Вид ReferenceView 1.2", "reference_view_ok", report.reference_view_ok),
        ("Допустимые сущности", "entities_ok", report.entities_ok),
        ("Размер файла", "size_ok", report.size_ok),
        ("Проверка по схеме", "schema_validated", report.schema_validated),
        ("Содержимое файла в целом", "content_verified", report.content_verified),
    )
    rows = [
        _row(_CHECK_HEADERS, (_esc(name), _code(field), _passed(ok)))
        for name, field, ok in checks
    ]
    unchecked = [
        f"{_code(item)} — {_esc(_UNCHECKED_ITEMS.get(item, 'без описания'))}"
        for item in report.unchecked_submission_items
    ]
    parts = [
        (
            f"<p>{_badge('Не готово к подаче', 'bad')} "
            f"{_code(f'submission_ready = {report.submission_ready}')}</p>"
        ),
    ]
    if report.ifc_sha256 != output.build.ifc_sha256:
        parts.append(f"<p>{_badge('Профиль относится к другому файлу IFC', 'bad')}</p>")
    parts += [
        _facts(
            (
                ("IFC sha256", _code(report.ifc_sha256)),
                ("Размер, байт", _esc(report.size_bytes)),
                ("Сущностей в файле", _esc(report.entity_count)),
            )
        ),
        _table(_CHECK_HEADERS, rows),
        "<h3>Недопустимые сущности</h3>",
        _list([_code(item) for item in report.disallowed_entities], "Не найдены"),
        "<h3>Замечания схемы</h3>",
        _list([_esc(item) for item in report.schema_issues], "Замечаний нет"),
        "<h3>Не проверялось, нужно для подачи</h3>",
        _list(unchecked, "Перечень пуст"),
    ]
    return _section("Профиль IFC Москвы", *parts)


def _modified_row(item: ModifiedElementDiff) -> str:
    before, after = item.before_elev_mm, item.after_elev_mm
    elevations = f"{before[0]}..{before[1]} → {after[0]}..{after[1]}"
    if before == after:
        elevations += " (изменены контур, марка, тип или этаж)"
    # Прибавление нуля убирает «-0.000000» после округления.
    delta = round(item.delta_volume_m3, 6) + 0.0
    return _row(
        _MODIFIED_HEADERS,
        (
            _code(item.element_key),
            _code(item.global_id),
            _esc(elevations),
            f"{item.before_volume_m3:.6f} → {item.after_volume_m3:.6f}",
            f"{delta:+.6f}",
            _badge("Да", "good") if item.global_id_preserved else _badge("Нет", "bad"),
        ),
    )


def _revision_section(diff: RevisionDiff, output: PipelineOutput) -> str:
    stable = diff.unchanged_stability_ratio >= 1.0
    ratio = _badge(f"{diff.unchanged_stability_ratio:.1%}", "good" if stable else "bad")
    if not stable:
        ratio += " — часть неизменённых элементов получила новый GlobalId"
    if diff.modified:
        rows = [_modified_row(item) for item in diff.modified]
        modified = _table(_MODIFIED_HEADERS, rows)
    else:
        modified = _list((), "Изменённых элементов нет")

    in_review = {item.element_key for item in output.build.review_queue}
    removed = [
        _code(key) + (" — ждёт ответа инженера" if key in in_review else "")
        for key in diff.removed_keys
    ]
    sources = {
        item.element_key: _SOURCE[item.resolution_source]
        for item in output.build.elements
    }
    source_changed = [
        f"{_code(key)} — теперь: {_esc(sources.get(key, 'нет данных'))}"
        for key in diff.source_changed_keys
    ]
    return _section(
        "Сравнение ревизий",
        _facts((("Сохранность GlobalId неизменённых", ratio),)),
        "<h3>Изменённые элементы</h3>",
        modified,
        "<h3>Изменилось основание данных</h3>",
        _list(source_changed, "Основание данных не менялось"),
        "<h3>Добавленные элементы</h3>",
        _list([_code(key) for key in diff.added_keys], "Добавленных элементов нет"),
        "<h3>Удалённые элементы</h3>",
        _list(removed, "Удалённых элементов нет"),
        "<h3>Неизменённые GlobalId</h3>",
        _list(
            [_code(item) for item in diff.unchanged_global_ids],
            "Неизменённых элементов с прежним GlobalId нет",
        ),
    )


def render_engineer_report(
    output: PipelineOutput,
    *,
    moscow: MoscowProfileReport | None = None,
    revision_diff: RevisionDiff | None = None,
    title: str = "Отчёт инженера Quantor",
) -> str:
    """Вернуть самодостаточный документ HTML5 на русском языке.

    При `revision_diff` в `output` передаётся новая из двух сравниваемых сборок.
    Строка ведомости без построенного элемента - ошибка `ValueError`.
    """
    sections = [
        _summary_section(output),
        _triage_section(output),
        _ledger_section(output),
        _review_section(output),
    ]
    if moscow is not None:
        sections.append(_moscow_section(moscow, output))
    if revision_diff is not None:
        sections.append(_revision_section(revision_diff, output))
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
