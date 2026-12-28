"""Повторная проверка масштаба видов АР по размерным цепочкам. Только отчёт.

Размеры, засечки, надписи и допуски — из `site_fragment_scale`, `monolith_view_masks` и
`monolith_axis_scale`. Здесь добавлены рамки видов, порог 2 направления / 3 пролёта и причина
отказа: `site_fragment_scale.evidence` возвращает только «нет». Правила:

- вид решается по своим размерам; размер, задевающий рамку другого вида, не считается;
- один несогласованный размер — отказ, большинство не выбирается;
- печатная надпись «М 1:NN» может только отменить масштаб;
- без рамок видов масштаб страницы — лишь кандидат: чей он, неизвестно.

Запуск интерпретатором CAD, страницы с единицы, рамки в долях видимой страницы:

    $CAD_ENGINE_PYTHON -I -B tools/cad_engine/ar_scale_review.py \
        --pdf план.pdf --pages 12 13 --generators-root "$CAD_GENERATORS_ROOT" \
        --view 12 0 0 0.5 1 --view 12 0.5 0 1 1 --out /tmp/ar_scale.json

Вместо `--view` рамки берутся из `--regions regions.json` (`pages.<N>.plan_regions_norm`)
или из `--run КАТАЛОГ` — результата раннера этого же PDF (`views/pNNN_vNN/scale.json`).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
from collections.abc import Sequence
from dataclasses import astuple, dataclass, field
from pathlib import Path
from statistics import median
from typing import TYPE_CHECKING, Any, Final, NamedTuple

if TYPE_CHECKING:
    import pymupdf
    from monolith_axis_scale import Window

SCHEMA_NAME: Final = "quantor.ar_scale_review.v1"
MIN_SPAN_PT: Final = (
    30.0  # как в site_fragment_scale._spans: короче мешает сетка печати
)
END_TOL_PT: Final = 0.25  # точность концов короткого размера, как в local_control
SAME_SPAN_PT: Final = 2.0
SAME_DIRECTION_DEG: Final = 1.0
CROSS_DIRECTION_DEG: Final = 45.0  # как в monolith_axis_series.scale_candidate

REASONS: Final = {
    "no_span_candidates": "нет размеров с засечками на обоих концах и своей подписью",
    "shared_dimensions": "все размеры задевают рамку другого вида или служебную область",
    "insufficient_controls": "меньше трёх разных пролётов достаточной длины",
    "one_direction": "размеры только одного направления",
    "direction_mismatch": "направления дают разный масштаб",
    "scale_conflict": "размеры вида противоречат друг другу",
    "axis_conflict": "размеры противоречат пролётам между осями",
    "scale_out_of_range": "масштаб вне допустимых пределов",
    "printed_scale_veto": "печатный масштаб не совпал с размерами",
    "view_bounds_missing": "рамки видов не заданы, масштаб страницы — только кандидат",
    "invalid_bounds": "неверная рамка вида",
    "page_out_of_range": "такой страницы нет в PDF",
}


class Size(NamedTuple):
    """Размер в пунктах неповёрнутой страницы; порядок полей как у `Dimension`."""

    start: tuple[float, float]
    end: tuple[float, float]
    value: int

    @property
    def length(self) -> float:
        return math.dist(self.start, self.end)

    @property
    def ratio(self) -> float:
        return self.value / self.length

    @property
    def angle(self) -> float:
        dx, dy = self.end[0] - self.start[0], self.end[1] - self.start[1]
        return math.degrees(math.atan2(dy, dx)) % 180


@dataclass(frozen=True)
class View:
    number: int
    bounds: list[float] | None = None
    existing: dict[str, Any] | None = None


@dataclass(frozen=True)
class Sheet:
    views: list[View] = field(default_factory=list)
    excluded: list[list[float]] = field(default_factory=list)


def _turned(a: float, b: float) -> float:
    return abs(math.remainder(a - b, 180))


def _directions(sizes: Sequence[Size]) -> list[list[Size]]:
    groups: list[list[Size]] = []
    for size in sorted(sizes, key=lambda s: (-s.length, s)):
        for group in groups:
            if _turned(size.angle, group[0].angle) <= SAME_DIRECTION_DEG:
                group.append(size)
                break
        else:
            groups.append([size])
    return groups


def _distinct(group: Sequence[Size]) -> int:
    """Повтор того же пролёта на параллельной цепочке новым доводом не является."""
    from monolith_axis_series import _dot

    spans: list[tuple[float, float]] = []
    for size in group:
        lo, hi = sorted(_dot(p, group[0].angle) for p in (size.start, size.end))
        if not any(max(abs(lo - a), abs(hi - b)) <= SAME_SPAN_PT for a, b in spans):
            spans.append((lo, hi))
    return len(spans)


def judge(
    sizes: Sequence[Size], printed: Sequence[int], axis_ratios: Sequence[float] = ()
) -> dict[str, Any]:
    """Решение по размерам одного вида (чистая функция)."""
    import monolith_axis_scale as engine

    voters = [s for s in sizes if s.length >= MIN_SPAN_PT]
    groups = _directions(voters)
    spans = [_distinct(group) for group in groups]
    result: dict[str, Any] = {
        "confirmed": False,
        "reason": None,
        "fit_controls": sum(spans),
        "short_dimensions": len(sizes) - len(voters),
        "directions": [
            {
                "angle_deg": round(group[0].angle, 2),
                "spans": count,
                "mm_per_pt": round(median(s.ratio for s in group), 6),
            }
            for group, count in zip(groups, spans, strict=True)
        ],
        "printed_scale_labels": list(printed),
    }
    if not voters:
        reason = "insufficient_controls" if sizes else "no_span_candidates"
        return {**result, "reason": reason}

    k = median(s.ratio for s in voters)

    def differs(size: Size) -> bool:
        if size.length >= MIN_SPAN_PT:
            return abs(size.ratio / k - 1) > engine.REL_AGREE_TOL
        # Короткий размер не голосует, но и противоречить не может.
        slack = END_TOL_PT + engine.REL_AGREE_TOL * size.length
        return abs(size.value / k - size.length) > slack

    if conflicts := [s for s in sizes if differs(s)]:
        whole = all(s.length >= MIN_SPAN_PT for s in conflicts) and all(
            engine._agree(min(ratios), max(ratios))
            for ratios in ([s.ratio for s in group] for group in groups)
        )
        return {
            **result,
            "reason": "direction_mismatch" if whole else "scale_conflict",
            "conflicts": [
                {**s._asdict(), "mm_per_pt": round(s.ratio, 6)} for s in conflicts
            ],
        }
    if not any(
        _turned(a[0].angle, b[0].angle) >= CROSS_DIRECTION_DEG
        for a in groups
        for b in groups
    ):
        return {**result, "reason": "one_direction"}
    if sum(spans) < engine.MIN_TOTAL_CONTROLS:
        return {**result, "reason": "insufficient_controls"}
    if not engine.MIN_K_MM_PER_PT <= k <= engine.MAX_K_MM_PER_PT:
        return {**result, "reason": "scale_out_of_range"}
    if any(abs(r / k - 1) > engine.REL_AGREE_TOL for r in axis_ratios):
        return {**result, "reason": "axis_conflict"}
    denominator = k * engine.PT_PER_INCH / engine.MM_PER_INCH
    match = engine._matches_printed(denominator, printed)
    result["printed_scale_consistent"] = match
    if match is False:
        return {**result, "reason": "printed_scale_veto"}
    return {
        **result,
        "confirmed": True,
        "source": "dimension_chains",
        "mm_per_pdf_point_fitted": round(k, 6),
        "scale_denominator_fitted": round(denominator, 4),
        "max_rel_spread": round(max(abs(s.ratio / k - 1) for s in voters), 6),
    }


def _sizes(page: pymupdf.Page, win: Window) -> list[Size]:
    """Прямые и косые размеры; тонкие засечки `_dimensions` не читает, их даёт `view_ticks`."""
    import pymupdf
    from monolith_view_masks import view_ticks
    from site_fragment_scale import _dimensions

    found = {Size(*astuple(d)) for d in _dimensions(page, win)}
    for t in view_ticks(page, win).bars:
        if t.vertical:
            found.add(Size((t.track, t.start), (t.track, t.end), t.value))
        else:
            found.add(Size((t.start, t.track), (t.end, t.track), t.value))
    clip = pymupdf.Rect(win)
    return sorted(s for s in found if s.start in clip and s.end in clip)


def _overlaps(size: Size, other: Window) -> bool:
    from cad_monolith.directed_dimensions import Dimension
    from site_fragment_scale import _overlaps as overlaps

    return overlaps(Dimension(size.start, size.end, size.value), other)


def review_page(page: pymupdf.Page, sheet: Sheet) -> list[dict[str, Any]]:
    """Каждый вид страницы отдельно; без рамок — одна запись-кандидат на всю страницу."""
    from cad_monolith.params import load_params
    from monolith_axis_scale import local_printed
    from monolith_axis_series import inspect
    from monolith_view_masks import window

    views = [v for v in sheet.views if v.bounds]
    lost = [v for v in sheet.views if not v.bounds]
    declared = bool(sheet.views)
    if not declared:
        views = [View(0, [0, 0, 1, 1])]
    wins = [window(page, v.bounds) for v in views if v.bounds]
    service = [window(page, bounds) for bounds in sheet.excluded]
    params = load_params()
    rows = []
    for i, (view, win, series) in enumerate(
        zip(views, wins, inspect(page, wins), strict=True)
    ):
        foreign = [w for j, w in enumerate(wins) if j != i] + service
        found = _sizes(page, win)
        own = [s for s in found if not any(_overlaps(s, w) for w in foreign)]
        row = judge(
            own,
            local_printed(page, win, params),
            [mm / (b - a) for s in series for a, b, mm in s.controls],
        )
        if found and not own:
            row["reason"] = "shared_dimensions"
        if not declared:
            row["page_check"] = row["reason"]
            row["candidate_mm_per_pt"] = row.pop("mm_per_pdf_point_fitted", None)
            row.pop("scale_denominator_fitted", None)
            row.update(confirmed=False, reason="view_bounds_missing")
        row.update(
            view=view.number,
            bounds_norm=view.bounds,
            shared_dimensions=len(found) - len(own),
            dimensions=[s._asdict() for s in own],
        )
        if view.existing is not None:
            row["existing"] = view.existing
            old = view.existing["mm_per_pt"]
            if row["confirmed"] and old:
                row["existing_deviation"] = round(
                    old / row["mm_per_pdf_point_fitted"] - 1, 6
                )
        rows.append(row)
    rows += [
        {**_refusal(v.number, "view_bounds_missing"), "existing": v.existing}
        for v in lost
    ]
    return rows


def _refusal(view: int, reason: str) -> dict[str, Any]:
    return {"view": view, "confirmed": False, "reason": reason}


def _from_regions(path: Path, pages: Sequence[int]) -> dict[int, Sheet]:
    data = json.loads(path.read_bytes())["pages"]
    result = {}
    for n in pages:
        meta = data.get(str(n), {})
        if isinstance(meta, list):
            meta = {"plan_regions_norm": meta}
        result[n] = Sheet(
            [View(i, b) for i, b in enumerate(meta.get("plan_regions_norm") or [], 1)],
            meta.get("exclude_regions_norm") or [],
        )
    return result


def _from_run(
    root: Path, doc: pymupdf.Document, pages: Sequence[int]
) -> dict[int, Sheet]:
    """Рамки прежнего прогона. Его масштаб только показывается рядом, в решение не входит."""
    result = {}
    for n in pages:
        views = []
        for path in sorted(root.glob(f"views/p{n:03d}_v*/scale.json")):
            raw = json.loads(path.read_bytes())
            by_operator = raw.get("source") == "operator_calibration"
            key = "operator_mm_per_pt" if by_operator else "mm_per_pdf_point_fitted"
            existing = {
                "status": raw.get("status"),
                "source": raw.get("source"),
                "mm_per_pt": raw.get(key),
            }
            crop = raw.get("source_context_crop_pdf_display_pt")
            bounds = None
            if crop and 1 <= n <= len(doc):
                w, h = doc[n - 1].rect.width, doc[n - 1].rect.height
                bounds = [
                    min(max(v / side, 0.0), 1.0)
                    for v, side in zip(crop, (w, h, w, h), strict=True)
                ]
            number = int(re.sub(r".*_v", "", path.parent.name))
            views.append(View(number, bounds, existing))
        result[n] = Sheet(views)
    return result


def _from_args(rows: Sequence[Sequence[float]]) -> dict[int, Sheet]:
    result: dict[int, Sheet] = {}
    for page, *bounds in rows:
        views = result.setdefault(int(page), Sheet()).views
        views.append(View(len(views) + 1, list(bounds)))
    return result


def review(
    doc: pymupdf.Document, pages: Sequence[int], sheets: dict[int, Sheet]
) -> list[dict[str, Any]]:
    rows = []
    for n in dict.fromkeys(pages):
        sheet = sheets.get(n, Sheet())
        numbers = [v.number for v in sheet.views] or [0]
        if not 1 <= n <= len(doc):
            found = [_refusal(v, "page_out_of_range") for v in numbers]
        else:
            try:
                found = review_page(doc[n - 1], sheet)
            except (ValueError, RuntimeError, LookupError, ArithmeticError) as exc:
                known = str(exc) == "invalid_bounds"
                reason = str(exc) if known else f"page_error:{type(exc).__name__}"
                found = [_refusal(v, reason) for v in numbers]
        for row in found:
            text = REASONS.get(row["reason"], "страницу не удалось прочитать")
            message = None if row["confirmed"] else text
            rows.append({"page": n, **row, "message": message})
    return rows


def _line(row: dict[str, Any]) -> str:
    head = f"стр. {row['page']}, вид {row['view'] or 'не задан'}: "
    if row["confirmed"]:
        return (
            f"{head}подтверждён 1:{round(row['scale_denominator_fitted'], 1):g}, "
            f"{row['mm_per_pdf_point_fitted']} мм/pt, пролётов {row['fit_controls']}"
        )
    if row["reason"] == "roof_regions_recovered":
        values = ", ".join(f"{r['mm_per_pt']:.6f}" for r in row["roof_retry"]["views"])
        return f"{head}{row['message']} {values} мм/pt"
    line = f"{head}не подтверждён — {row['message']} [{row['reason']}]"
    if candidate := row.get("candidate_mm_per_pt"):
        return f"{line}; кандидат {candidate} мм/pt"
    if check := row.get("page_check"):
        return f"{line}; на странице: {REASONS[check]} [{check}]"
    return line


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Повторная проверка масштаба видов АР по размерным цепочкам"
    )
    parser.add_argument("--pdf", type=Path, required=True)
    parser.add_argument("--pages", type=int, nargs="+", required=True, help="с единицы")
    parser.add_argument("--generators-root", type=Path, required=True)
    parser.add_argument("--out", type=Path, help="новый JSON; существующий не меняется")
    source = parser.add_mutually_exclusive_group()
    source.add_argument(
        "--view",
        type=float,
        nargs=5,
        action="append",
        default=[],
        metavar=("PAGE", "X0", "Y0", "X1", "Y1"),
        help="рамка вида в долях видимой страницы, можно повторять",
    )
    source.add_argument("--regions", type=Path, help="regions.json с рамками планов")
    source.add_argument("--run", type=Path, help="результат раннера этого же PDF")
    ns = parser.parse_args(argv)
    if ns.out and ns.out.exists():
        parser.error(f"--out уже существует: {ns.out}")
    if {int(row[0]) for row in ns.view} - set(ns.pages):
        parser.error("--view указывает страницу вне --pages")

    here = Path(__file__).resolve().parent
    sys.path[:0] = [str(here), str(ns.generators_root / "cad_monolith")]
    import pymupdf

    with ns.pdf.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    with pymupdf.open(ns.pdf) as doc:
        if ns.regions:
            sheets = _from_regions(ns.regions, ns.pages)
        elif ns.run:
            report = ns.run / "report.json"
            if (
                report.is_file()
                and json.loads(report.read_bytes()).get("input", {}).get("sha256")
                != digest
            ):
                parser.error("Результат расчёта относится к другому PDF")
            sheets = _from_run(ns.run, doc, ns.pages)
        else:
            sheets = _from_args(ns.view)
        rows = review(doc, ns.pages, sheets)
        if ns.run:
            from ar_roof_retry import local_scales, regions

            for n in set(ns.pages):
                if not 1 <= n <= len(doc) or list(
                    ns.run.glob(f"views/p{n:03d}_v*/*.dxf")
                ):
                    continue
                diagnostics = regions(doc[n - 1])
                if diagnostics:
                    diagnostics["views"] = local_scales(
                        doc[n - 1], diagnostics.get("bounds_norm", [])
                    )
                    for row in rows:
                        if row["page"] == n:
                            row["roof_retry"] = diagnostics
                            if (
                                not row["confirmed"]
                                and diagnostics["views"]
                                and all(
                                    v["status"] == "closed_axes"
                                    for v in diagnostics["views"]
                                )
                            ):
                                row["initial_reason"] = row["reason"]
                                row["reason"] = "roof_regions_recovered"
                                row["message"] = (
                                    "Размеры проверены по двум направлениям отдельно для каждого плана. Нужна проверка границ кровли и уклонов."
                                )
    if ns.run and (ns.run / "report.json").is_file():
        from ar_dimension_retry import supplement

        supplement(rows, ns.run)
    if ns.out:
        payload = {
            "schema": SCHEMA_NAME,
            "accepted": False,
            "pdf_sha256": digest,
            "views": rows,
        }
        with ns.out.open("x", encoding="utf-8") as target:
            json.dump(payload, target, ensure_ascii=False, indent=2)
            target.write("\n")
    sys.stdout.write("".join(f"{_line(row)}\n" for row in rows))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
