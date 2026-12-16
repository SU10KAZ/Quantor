"""report.md: таблица по листам, сравнение с эталоном, итог против целей $ и минут."""

from .models import (
    DoorMatch,
    DoorsCompare,
    SheetResult,
    TypeCompare,
    UnmatchedDoor,
    WallConnectivity,
)
from .runner import SetResult


def _f(value: float | None, digits: int = 1) -> str:
    return "—" if value is None else f"{value:.{digits}f}"


def _pct(value: float | None) -> str:
    return "—" if value is None else f"{value * 100:.1f}%"


def _mark(ok: bool) -> str:
    return "да" if ok else "нет"


def _main_row(s: SheetResult) -> str:
    c, m = s.chain, s.metrics
    cells = [
        s.id,
        (c.model or "—") if c else "—",
        _f(c.cost_usd, 2) if c else "—",
        _f(c.minutes) if c else "—",
        str(c.corrector_rounds) if c else "—",
        (c.stop_reason or "—") if c else "—",
        _f(m.classes["masonry"].length_m) if m and "masonry" in m.classes else "—",
        _f(m.masonry_no_nominal.length_m) if m else "—",
        _f(m.classes["monolith"].length_m) if m and "monolith" in m.classes else "—",
        f"{m.ai_rejected.length_m:.1f} ({m.ai_rejected.count})" if m else "—",
        f"{m.doors.count} ({m.doors.door_without_gap})" if m else "—",
        _f(m.slab_area_m2) if m else "—",
    ]
    return "| " + " | ".join(cells) + " |"


def _cmp_row(s: SheetResult) -> str:
    cmp = s.comparison
    if cmp is None:
        return f"| {s.id} | — | — | — | — | — | — | — | — |"
    ln = cmp.lengths_by_class
    iou = cmp.iou_by_class
    cells = [
        s.id,
        _pct(ln["masonry"].rel_err) if "masonry" in ln else "—",
        _pct(ln["monolith"].rel_err) if "monolith" in ln else "—",
        _f(cmp.masonry_no_nominal.delta),
        _f(iou["masonry"].iou, 3) if "masonry" in iou else "—",
        _f(iou["monolith"].iou, 3) if "monolith" in iou else "—",
        _f(cmp.doors.recall, 3),
        _f(cmp.doors.precision, 3),
        _f(cmp.slab_area_m2.rel_err * 100, 1) + "%"
        if cmp.slab_area_m2 and cmp.slab_area_m2.rel_err is not None
        else "—",
    ]
    return "| " + " | ".join(cells) + " |"


def _type_row(t: TypeCompare) -> str:
    nominal = "—" if t.nominal_mm is None else f"{t.nominal_mm:g}"
    cells = [
        t.label,
        nominal,
        _f(t.pred_area_m2, 2),
        _f(t.ref_area_m2, 2),
        _pct(t.iou),
        _pct(t.recall),
        _pct(t.precision),
        _pct(t.coverage),
        _f(t.pred_m),
        _f(t.ref_m),
    ]
    return "| " + " | ".join(cells) + " |"


def _connectivity(title: str, c: WallConnectivity) -> str:
    return (
        f"- {title}: компонент в эталоне / результате — {c.expected} / {c.observed};"
        f" разорваны {c.split}, соединены {c.joined}, пропущены {c.missing}, лишние {c.extra}."
    )


def _slices(title: str, d: DoorMatch) -> list[str]:
    return [
        f"**{title} — {d.metric_version}**, основной допуск {d.tolerance_mm:g} мм",
        "",
        "| допуск, мм | совпало | полнота | точность | сумма расстояний, мм |",
        "|---|---|---|---|---|",
        *(
            f"| {s.tolerance_mm:g} | {s.matched} | {_pct(s.recall)} | {_pct(s.precision)}"
            f" | {_f(s.total_distance_mm)} |"
            for s in d.slices
        ),
        "",
    ]


def _door_lines(d: DoorsCompare) -> list[str]:
    err = (
        f"{_f(d.width_err_mean_mm)} / {_f(d.width_err_mean_abs_mm)} / {_f(d.width_err_max_abs_mm)}"
    )
    lines = [
        f"Двери: сопоставление «один к одному» по центру проёма, допуск {d.tolerance_mm:g} мм;"
        " ошибка ширины — движок минус эталон (среднее со знаком / среднее по модулю / максимум"
        f" по модулю). Исключено зонами: эталон {d.excluded_ref}, движок {d.excluded_pred}.",
        "",
        "| двери | эталон | движок | совпало | полнота | точность | ошибка ширины, мм"
        " | без разрыва среди совпавших | полотно неопределено среди совпавших |",
        "|---|---|---|---|---|---|---|---|---|",
        f"| двери | {d.ref_count} | {d.pred_count} | {d.matched} | {_pct(d.recall)}"
        f" | {_pct(d.precision)} | {err} | {d.without_gap} | {d.ambiguous_matched} |",
        "",
    ]

    def listing(title: str, items: list[UnmatchedDoor]) -> list[str]:
        if not items:
            return []
        return [
            f"- {title} ({len(items)}):",
            *(
                f"  - {u.id}: центр ({u.center_pt[0]:g}; {u.center_pt[1]:g}) pt,"
                f" ширина {_f(u.width_mm, 0)} мм"
                for u in items
            ),
        ]

    return [
        *_slices("Двери растрового эталона", d),
        *lines,
        *listing("без пары в walls.json (есть в эталоне)", d.unmatched_ref),
        *listing("без пары в эталоне (есть в walls.json)", d.unmatched_pred),
        *([""] if d.unmatched_ref or d.unmatched_pred else []),
    ]


def _raster_section(sheets: list[SheetResult]) -> list[str]:
    """Таблицы по типам легенды для листов с растровым эталоном (пусто, если таких нет)."""
    with_raster = [s for s in sheets if s.raster_comparison is not None]
    if not with_raster:
        return []
    lines = [
        "## Сравнение с растровым эталоном по типам легенды",
        "",
        "Площади — м², «м» — площадь / номинальная толщина типа (pred и эталон). Полнота — доля"
        " эталона, покрытая pred того же типа; точность — доля pred внутри эталона; покрытие —"
        " доля эталона типа, покрытая pred всей группы (для типов, неразличимых у pred, это"
        " единственная применимая метрика: IoU, полнота и точность «—»). Зоны исключения"
        " вычтены и из pred, и из эталона.",
        "",
    ]
    for s in with_raster:
        rc = s.raster_comparison
        if rc is None:
            continue
        regions = "; ".join(
            "[" + ", ".join(f"{v:g}" for v in r) + "]" for r in rc.ignore_regions_pt
        )
        lines += [
            f"### {s.id}",
            "",
            f"Эталон: {rc.ref_file} (sha256 {rc.ref_sha256[:12]}), сетка {rc.grid_mm:g} мм;"
            f" зоны исключения, pt: {regions or 'нет'} (площадь {rc.ignored_area_m2:.2f} м²).",
            "",
            "| тип | номинал, мм | pred м² | эталон м² | IoU | полнота | точность | покрытие"
            " | pred м | эталон м |",
            "|---|---|---|---|---|---|---|---|---|---|",
            *(_type_row(t) for t in rc.rows),
            "",
            _connectivity("Стены всех типов после исключений", rc.connectivity),
            "",
            *(f"- {note}" for note in rc.notes),
            *([""] if rc.notes else []),
            *(_door_lines(rc.doors) if rc.doors else []),
        ]
    return lines


def render_report(result: SetResult) -> str:
    t, sm = result.targets, result.summary
    lines = [
        "# Бенчмарк обводки CAD",
        "",
        "Длины — по оси конструкции, м; площадь плиты — м². «Без номинала» — кладка без"
        " thickness_nominal_mm. Двери: число (door_without_gap). Эталон — walls.json того же"
        " формата; без эталона колонки сравнения «—».",
        "",
        "## Листы",
        "",
        "| лист | модель | $ | мин | кругов правщика | stop_reason | кладка м | без номинала м"
        " | монолит м | ai_rejected м (шт) | двери (без разрыва) | плита м² |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
        *(_main_row(s) for s in result.sheets),
        "",
        "## Сравнение с эталоном",
        "",
        "| лист | кладка, ошибка длины | монолит, ошибка длины | без номинала Δ м"
        " | IoU кладка | IoU монолит | двери полнота | двери точность | плита, ошибка |",
        "|---|---|---|---|---|---|---|---|---|",
        *(_cmp_row(s) for s in result.sheets),
        "",
        "Связность стен по стороне ячейки. Разрыв — одна компонента эталона перекрыта"
        " несколькими раздельными компонентами результата. Соединение — обратная ситуация."
        " Считаются затронутые компоненты, а не физические проёмы.",
        "",
        *(
            _connectivity(f"{s.id}, {name}, сетка {s.comparison.grid_mm:g} мм", m.connectivity)
            for s in result.sheets
            if s.comparison
            for name, m in s.comparison.iou_by_class.items()
            if name in ("masonry", "monolith")
        ),
        "",
        "Двери v2: максимум пар, затем минимум суммы расстояний. При наличии признаков"
        " требуются одинаковый host_id, расхождение осей ≤ 15° и ширины ≤ 25% эталона."
        " С v1 напрямую не сравнивать: пересчитать базу на тех же артефактах.",
        "",
        *(
            line
            for s in result.sheets
            if s.comparison
            for line in _slices(s.id, s.comparison.doors)
        ),
        *_raster_section(result.sheets),
        "## Итог",
        "",
        f"- листов: {sm.sheets}, с цепочкой: {sm.with_chain}, с эталоном: {sm.with_reference}"
        + (
            f", с растровым эталоном: {sm.with_raster_reference}"
            if sm.with_raster_reference
            else ""
        ),
        f"- $ на лист (среднее): {_f(sm.mean_cost_usd, 2)}; цель ≤ {t.cost_usd:.2f};"
        f" укладываются: {sm.within_cost} из {sm.with_chain}",
        f"- минут на лист (среднее): {_f(sm.mean_minutes)}; цель ≤ {t.minutes:.1f};"
        f" укладываются: {sm.within_minutes} из {sm.with_chain}",
    ]
    for s in result.sheets:
        for note in s.notes:
            lines.append(f"- {s.id}: {note}")
    for s in result.sheets:
        if s.chain and s.chain.scale:
            sc = s.chain.scale
            lines.append(
                f"- {s.id}: масштаб {_f(sc.mm_per_pt, 4)} мм/пт, источник {sc.source or '—'},"
                f" подбор по размерам {_f(sc.fitted_mm_per_pt, 4)}"
            )
    return "\n".join(lines) + "\n"
