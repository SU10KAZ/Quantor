"""Лёгкий расчёт масштаба `scale.json` по сетке координационных осей КР (`axis_grid`).

Работает в изолированном интерпретаторе движка (`CAD_ENGINE_PYTHON`, где доступен `pymupdf` и
модули `cad_monolith` из `CAD_GENERATORS_ROOT`). Определяет `mm_per_pdf_point_fitted` по пролётам
между найденными осями и размерными подписями в центре пролёта с проверкой согласия двух
независимых направлений (цифры и буквы) и контролем печатной надписи `М 1:NN` (вето по ADR-0045
и ADR-0057: надпись никогда не служит источником масштаба).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import statistics
import sys
from collections.abc import Sequence
from itertools import pairwise
from pathlib import Path
from typing import Any, Final

PT_PER_INCH: Final = 72.0
MM_PER_INCH: Final = 25.4
SCHEMA_NAME: Final = "quantor.cad_monolith.scale.v1"

MIN_SPAN_PT: Final = 5.0
MIN_K_MM_PER_PT: Final = 1.0
MAX_K_MM_PER_PT: Final = 500.0
SPAN_CENTER_TOL_SHARE: Final = 0.25
REL_AGREE_TOL: Final = 0.005
DIRECTION_AGREE_TOL: Final = 0.005
PRINTED_VETO_TOL: Final = 0.01
MIN_TOTAL_CONTROLS: Final = 3

_LABEL_RE: Final = re.compile(r"^\d{3,6}$")
_LABEL_MIN_MM: Final = 500
_LABEL_MAX_MM: Final = 200000


def _dedup_coords(coords: Sequence[float], min_gap_pt: float = MIN_SPAN_PT) -> list[float]:
    sorted_vals = sorted(float(c) for c in coords if math.isfinite(c))
    out: list[float] = []
    for val in sorted_vals:
        if not out or val - out[-1] >= min_gap_pt:
            out.append(val)
    return out


def _span_candidates(
    axis_coords: Sequence[float],
    labels: Sequence[tuple[float, float, int]],
    *,
    use_y: bool,
) -> list[list[float]]:
    """Для каждого последовательного пролёта осей вернуть кандидаты `k = mm / dp`."""
    coords = _dedup_coords(axis_coords)
    spans: list[list[float]] = []
    for a, b in pairwise(coords):
        dp = b - a
        if dp < MIN_SPAN_PT:
            continue
        mid = (a + b) * 0.5
        tol = dp * SPAN_CENTER_TOL_SHARE
        ks: list[float] = []
        seen_vals: set[int] = set()
        for cx, cy, val in labels:
            coord = cy if use_y else cx
            if abs(coord - mid) > tol:
                continue
            if val in seen_vals:
                continue
            seen_vals.add(val)
            k = val / dp
            if MIN_K_MM_PER_PT <= k <= MAX_K_MM_PER_PT:
                ks.append(k)
        if ks:
            spans.append(ks)
    return spans


def _best_for_spans(spans: Sequence[Sequence[float]], target_k: float) -> list[float]:
    matched: list[float] = []
    for span_ks in spans:
        best_k: float | None = None
        best_err = REL_AGREE_TOL + 1.0
        for k in span_ks:
            err = abs(k / target_k - 1.0)
            if err <= REL_AGREE_TOL and err < best_err:
                best_err = err
                best_k = k
        if best_k is not None:
            matched.append(best_k)
    return matched


def _matches_printed(denom: float, printed_denominators: Sequence[int]) -> bool | None:
    if not printed_denominators:
        return None
    return any(abs(denom / q - 1.0) <= PRINTED_VETO_TOL for q in printed_denominators if q > 0)


def fit_axis_grid_scale(
    *,
    digits_coords: Sequence[float],
    letters_coords: Sequence[float],
    numeric_labels: Sequence[tuple[float, float, int]],
    rotation_deg: int,
    printed_denominators: Sequence[int] = (),
) -> dict[str, Any]:
    """Подобрать и проверить масштаб по пролётам осей и размерным подписям (чистая функция).

    При `rotation_deg == 90` цифровые оси (1..N) идут по Y, буквенные (А..Я) — по X;
    при `rotation_deg == 0` цифровые оси идут по X, буквенные — по Y.
    """
    use_y_digits = rotation_deg == 90
    digit_spans = _span_candidates(digits_coords, numeric_labels, use_y=use_y_digits)
    letter_spans = _span_candidates(letters_coords, numeric_labels, use_y=not use_y_digits)

    if not digit_spans or not letter_spans:
        return {
            "confirmed": False,
            "reason": "no_span_candidates",
            "digits_spans": len(digit_spans),
            "letters_spans": len(letter_spans),
        }

    # Перебираем уникальные кандидатные коэффициенты из обоих направлений.
    seeds = sorted({round(k, 6) for group in (*digit_spans, *letter_spans) for k in group})
    best_score: tuple[int, int, float] | None = None
    best_result: dict[str, Any] | None = None
    vetoed_count = 0

    for seed in seeds:
        d_matched = _best_for_spans(digit_spans, seed)
        l_matched = _best_for_spans(letter_spans, seed)
        if not d_matched or not l_matched:
            continue
        total = len(d_matched) + len(l_matched)
        if total < MIN_TOTAL_CONTROLS:
            continue
        k_d = statistics.median(d_matched)
        k_l = statistics.median(l_matched)
        dir_dev = abs(k_d / k_l - 1.0)
        if dir_dev > DIRECTION_AGREE_TOL:
            continue
        k_fit = statistics.median([*d_matched, *l_matched])
        denom = k_fit * PT_PER_INCH / MM_PER_INCH
        printed_ok = _matches_printed(denom, printed_denominators)
        if printed_ok is False:
            vetoed_count += 1
            continue

        all_vals = [*d_matched, *l_matched]
        max_rel_spread = max(abs(v / k_fit - 1.0) for v in all_vals)
        score = (total, min(len(d_matched), len(l_matched)), -max_rel_spread)
        if best_score is None or score > best_score:
            best_score = score
            best_result = {
                "confirmed": True,
                "mm_per_pdf_point_fitted": round(k_fit, 6),
                "scale_denominator_fitted": round(denom, 4),
                "fit_controls": total,
                "digits_controls": len(d_matched),
                "letters_controls": len(l_matched),
                "direction_deviation": round(dir_dev, 6),
                "max_rel_spread": round(max_rel_spread, 6),
                "printed_scale_labels": list(printed_denominators),
                "printed_scale_consistent": printed_ok,
            }

    if best_result is None:
        return {
            "confirmed": False,
            "reason": "printed_scale_veto" if vetoed_count > 0 else "no_two_direction_agreement",
            "digits_spans": len(digit_spans),
            "letters_spans": len(letter_spans),
        }
    return best_result


def _extract_numeric_labels(page: Any) -> list[tuple[float, float, int]]:
    out: list[tuple[float, float, int]] = []
    seen: list[tuple[float, float, int]] = []
    for w in page.get_text("words"):
        text = str(w[4]).strip()
        if not _LABEL_RE.fullmatch(text):
            continue
        val = int(text)
        if not (_LABEL_MIN_MM <= val <= _LABEL_MAX_MM):
            continue
        cx = (float(w[0]) + float(w[2])) * 0.5
        cy = (float(w[1]) + float(w[3])) * 0.5
        if any(sv == val and abs(sx - cx) <= 2.0 and abs(sy - cy) <= 2.0 for sx, sy, sv in seen):
            continue
        entry = (cx, cy, val)
        seen.append(entry)
        out.append(entry)
    return out


def compute_scales_for_pdf(
    *,
    pdf_path: Path,
    generators_root: Path,
    out_dir: Path,
    pages: Sequence[int] | None = None,
    params_path: Path | None = None,
) -> dict[str, Any]:
    """Вычислить `pXXXX_scale.json` для страниц PDF через `cad_monolith.axes.locate_plan`."""
    monolith_root = generators_root / "cad_monolith"
    if str(monolith_root) not in sys.path:
        sys.path.insert(0, str(monolith_root))

    import pymupdf
    from cad_monolith import line_plans
    from cad_monolith.axes import PlanNotFoundError, locate_plan
    from cad_monolith.dimension_ticks import consensus, controls
    from cad_monolith.params import load_params
    from cad_monolith.scale import ScaleInfo, printed_scale_check

    params = load_params(params_path)
    out_dir.mkdir(parents=True, exist_ok=True)
    pdf_sha256 = hashlib.sha256(pdf_path.read_bytes()).hexdigest()

    doc = pymupdf.open(str(pdf_path))
    confirmed_pages: list[int] = []
    unconfirmed: dict[str, str] = {}
    try:
        target_pages = (
            list(pages)
            if pages is not None
            else list(range(1, doc.page_count + 1))
        )
        dummy_scale = ScaleInfo("unconfirmed", None, None, None, "probe")
        for pno in target_pages:
            if not (1 <= pno <= doc.page_count):
                unconfirmed[str(pno)] = "page_out_of_range"
                continue
            page = doc[pno - 1]
            try:
                linear = line_plans.is_line_plan(page)
                if linear:
                    plan = line_plans.locate(page, params)
                    if plan is None:
                        unconfirmed[str(pno)] = "ambiguous_prefix_grid"
                        continue
                    ax = plan.axes
                else:
                    ax, _win, _info = locate_plan(page, params)
            except PlanNotFoundError as exc:
                unconfirmed[str(pno)] = f"no_axes:{exc}"
                continue
            except (ValueError, RuntimeError, LookupError, ArithmeticError) as exc:
                unconfirmed[str(pno)] = f"axes_error:{type(exc).__name__}"
                continue

            printed_info = printed_scale_check(page, dummy_scale, params)
            raw_denoms = printed_info.get("printed_denominators")
            printed_denoms = (
                [int(v) for v in raw_denoms]
                if isinstance(raw_denoms, list)
                else []
            )
            labels = _extract_numeric_labels(page)
            if linear:
                clip = pymupdf.Rect(plan.clip)
                labels = [v for v in labels if v[:2] in clip]
            res = fit_axis_grid_scale(
                digits_coords=list(ax.x_by_num.values()),
                letters_coords=list(ax.y_by_let.values()),
                numeric_labels=labels,
                rotation_deg=ax.rotation_deg,
                printed_denominators=printed_denoms,
            )
            if not res.get("confirmed"):
                unconfirmed[str(pno)] = str(res.get("reason") or "unconfirmed")
                continue

            if linear:
                xs, ys = list(ax.x_by_num.values()), list(ax.y_by_let.values())
                if ax.rotation_deg == 90:
                    xs, ys = ys, xs
                chosen = []
                for tick in controls(page, plan.clip, bold_ticks=True):
                    along = ys if tick.vertical else xs
                    if all(min(abs(x-v) for x in along) <= .25 for v in (tick.start, tick.end)):
                        chosen.append(tick)
                check = consensus(chosen, REL_AGREE_TOL)
                if not check or abs(check[0]/res["mm_per_pdf_point_fitted"]-1) > REL_AGREE_TOL:
                    unconfirmed[str(pno)] = "unverified_prefix_dimensions"
                    continue
            payload = {
                "schema": SCHEMA_NAME,
                "source": "axis_grid",
                "status": "dimension_checks_passed",
                "mm_per_pdf_point_fitted": res["mm_per_pdf_point_fitted"],
                "scale_denominator_fitted": res["scale_denominator_fitted"],
                "fit_controls": res["fit_controls"],
                "digits_controls": res["digits_controls"],
                "letters_controls": res["letters_controls"],
                "direction_deviation": res["direction_deviation"],
                "printed_scale_labels": res["printed_scale_labels"],
                "printed_scale_consistent": res["printed_scale_consistent"],
                "pdf_sha256": pdf_sha256,
            }
            scale_path = out_dir / f"p{pno:04d}_scale.json"
            scale_path.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
            confirmed_pages.append(pno)
    finally:
        doc.close()

    return {
        "ok": True,
        "confirmed_pages": confirmed_pages,
        "unconfirmed": unconfirmed,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Расчёт scale.json по сетке осей КР")
    parser.add_argument("--pdf", type=Path, required=True)
    parser.add_argument("--generators-root", type=Path, required=True)
    parser.add_argument("--pages", type=int, nargs="+", default=None)
    parser.add_argument("--params", type=Path, default=None)
    parser.add_argument("--out-dir", type=Path, required=True)
    ns = parser.parse_args(argv)
    summary = compute_scales_for_pdf(
        pdf_path=ns.pdf,
        generators_root=ns.generators_root,
        out_dir=ns.out_dir,
        pages=ns.pages,
        params_path=ns.params,
    )
    sys.stdout.write(json.dumps(summary, ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
