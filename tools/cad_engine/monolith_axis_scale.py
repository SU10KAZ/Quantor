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
from collections import Counter
from collections.abc import Sequence
from itertools import pairwise
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, NamedTuple

if TYPE_CHECKING:
    import pymupdf

    from cad_monolith.axes import Axes
    from cad_monolith.dimension_ticks import Control
    from cad_monolith.params import Params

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
MISSING_EVIDENCE: Final = frozenset({"no_span_candidates", "insufficient_controls"})

_LABEL_RE: Final = re.compile(r"^\d{3,6}$")
_LABEL_MIN_MM: Final = 500
_LABEL_MAX_MM: Final = 200000
_SECTION_ONLY_RE: Final = re.compile(
    r"\s*(?:сечение|разрез)[^\S\r\n]+\d+(?:\.\d+)*"
    r"(?:[^\S\r\n]*[-–—][^\S\r\n]*\d+(?:\.\d+)*)?\s*",
    re.IGNORECASE,
)


def _dedup_coords(
    coords: Sequence[float], min_gap_pt: float = MIN_SPAN_PT
) -> list[float]:
    sorted_vals = sorted(float(c) for c in coords if math.isfinite(c))
    out: list[float] = []
    for val in sorted_vals:
        if not out or val - out[-1] >= min_gap_pt:
            out.append(val)
    return out


Window = tuple[float, float, float, float]
# Размер принадлежит наклонным осям, если его строка идёт вдоль них с этой точностью.
_TILTED_TEXT_DEG = 1.0


class Label(NamedTuple):
    x: float
    y: float
    value: int
    vertical: bool | None = None
    height: float = 0.0

    @property
    def text_id(self) -> str:
        return f"{self.x}:{self.y}:{self.value}"


RawLabel = Label | tuple[float, float, int]


class Pair(NamedTuple):
    text_id: str
    vertical: bool
    track: float
    start: float
    end: float
    value: int

    @property
    def ratio(self) -> float:
        return self.value / (self.end - self.start)

    @property
    def span(self) -> tuple[float, float]:
        return round(self.start, 1), round(self.end, 1)

    def record(self, view: str, grid: str, source: str) -> dict[str, object]:
        direction = "Y" if self.vertical else "X"
        return {
            **self._asdict(),
            "direction": direction,
            "chain": f"{direction}:{self.track}",
            "view": view,
            "grid": grid,
            "source": source,
            "mm_per_pt": self.ratio,
        }


def unique_labels(labels: Sequence[RawLabel]) -> list[Label]:
    """Дубли текстового слоя и OCR в одной позиции не являются контролями."""
    seen: dict[int, list[Label]] = {}
    for raw in labels:
        item = raw if isinstance(raw, Label) else Label(*raw)
        group = seen.setdefault(item.value, [])
        if not any(abs(v.x - item.x) <= 2 and abs(v.y - item.y) <= 2 for v in group):
            group.append(item)
    return [v for group in seen.values() for v in group]


def axis_pairs(
    xs: Sequence[float],
    ys: Sequence[float],
    labels: Sequence[Label],
    breaks: Sequence[tuple[float, float]] = (),
    plan: Window | None = None,
) -> list[Pair]:
    """Без засечек принимаем только наружные дорожки соответствующего направления.

    `breaks` — центры марок без своей линии. Между соседними осями сетки, разделёнными
    такой маркой, есть непрочитанная ось: размер в середине относится не ко всему пролёту.
    """
    x, y = _dedup_coords(xs), _dedup_coords(ys)
    if not x or not y:
        return []
    # У общего плана корпусов наружная дорожка лежит вне всех сеток, а не только своей.
    a0, b0, a1, b1 = plan or (x[0], y[0], x[-1], y[-1])
    pairs = []
    for label in labels:
        for vertical, along, cross in ((False, x, y), (True, y, x)):
            if label.vertical is not None and label.vertical != vertical:
                continue
            mid, track = (label.y, label.x) if vertical else (label.x, label.y)
            low, high = (a0, a1) if vertical else (b0, b1)
            if min(low, cross[0]) <= track <= max(high, cross[-1]):
                continue
            for a, b in pairwise(along):
                if any(a < point[vertical] < b for point in breaks):
                    continue
                if abs(mid - (a + b) / 2) <= (b - a) * SPAN_CENTER_TOL_SHARE:
                    pair = Pair(label.text_id, vertical, track, a, b, label.value)
                    if MIN_K_MM_PER_PT <= pair.ratio <= MAX_K_MM_PER_PT:
                        pairs.append(pair)
                    break
    return pairs


def _agree(a: float, b: float, tolerance: float = REL_AGREE_TOL) -> bool:
    return max(a, b) <= min(a, b) * (1 + tolerance)


def _modes(pairs: list[Pair]) -> list[tuple[float, list[Pair]]]:
    """Робастная оценка одного направления; повтор пролёта не увеличивает вес."""
    modes: list[tuple[float, list[Pair]]] = []
    for seed in sorted({p.ratio for p in pairs}):
        spans: dict[tuple[float, float], Pair] = {}
        for p in pairs:
            if _agree(p.ratio, seed) and (
                p.span not in spans
                or abs(p.ratio - seed) < abs(spans[p.span].ratio - seed)
            ):
                spans[p.span] = p
        used = list(spans.values())
        k = statistics.median(p.ratio for p in used)
        if all(_agree(p.ratio, k) for p in used):
            modes.append((k, used))
    best = max((len(group) for _, group in modes), default=0)
    return [(k, group) for k, group in modes if len(group) == best]


def validate_pairs(
    pairs: list[Pair],
    view: str,
    grid: str,
    source: str,
    *,
    digits_vertical: bool = False,
) -> dict[str, Any]:
    # Откладываем ВСЕ цепочки Y при подборе X, затем наоборот.
    # Ни надпись масштаба, ни отложенное направление не участвуют в выборе моды.
    x, y = ([p for p in pairs if p.vertical == vertical] for vertical in (False, True))
    mx, my = _modes(x), _modes(y)
    result: dict[str, Any] = {
        "confirmed": False,
        "digits_spans": len({p.span for p in (y if digits_vertical else x)}),
        "letters_spans": len({p.span for p in (x if digits_vertical else y)}),
        "alternatives": {
            axis: sorted({k for k, _ in modes})
            for axis, modes in (("X", mx), ("Y", my))
        },
        "observations": [p.record(view, grid, source) for p in pairs],
    }
    for modes in (mx, my):
        values = [k for k, _ in modes]
        if values and not _agree(min(values), max(values)):
            return {**result, "reason": "ambiguous_scale"}
    if not mx or not my:
        return {**result, "reason": "no_span_candidates"}
    (kx, ux), (ky, uy) = mx[0], my[0]
    dev = max(kx, ky) / min(kx, ky) - 1
    result.update(k_x=kx, k_y=ky, direction_deviation=round(dev, 6))
    used = ux + uy
    for p, record in zip(pairs, result["observations"], strict=True):
        predicted = kx if p.vertical else ky
        record.update(
            held_out_mm_per_pt=predicted,
            residual_mm=(p.end - p.start) * predicted - p.value,
            relative_error=abs(p.ratio / predicted - 1),
            inlier=p in used,
        )
    if dev > DIRECTION_AGREE_TOL:
        return {**result, "reason": "direction_mismatch"}
    if len(used) < MIN_TOTAL_CONTROLS:
        return {**result, "reason": "insufficient_controls"}
    k = statistics.median(p.ratio for p in used)
    if any(
        not _agree(p.ratio, k) or not _agree(p.ratio, kx if p.vertical else ky)
        for p in used
    ):
        return {**result, "reason": "held_out_failure"}
    return {
        **result,
        "confirmed": True,
        "mm_per_pdf_point_fitted": round(k, 6),
        "scale_denominator_fitted": round(k * PT_PER_INCH / MM_PER_INCH, 4),
        "fit_controls": len(used),
        "digits_controls": len(uy if digits_vertical else ux),
        "letters_controls": len(ux if digits_vertical else uy),
        "max_rel_spread": round(max(abs(p.ratio / k - 1) for p in used), 6),
    }


def _matches_printed(denom: float, printed_denominators: Sequence[int]) -> bool | None:
    if not printed_denominators:
        return None
    return all(
        q > 0 and abs(denom / q - 1.0) <= PRINTED_VETO_TOL for q in printed_denominators
    )


def fit_axis_grid_scale(
    *,
    digits_coords: Sequence[float],
    letters_coords: Sequence[float],
    numeric_labels: Sequence[RawLabel],
    rotation_deg: int,
    printed_denominators: Sequence[int] = (),
    view: str = "plan",
    grid: str = "primary",
    breaks: Sequence[tuple[float, float]] = (),
    plan: Window | None = None,
) -> dict[str, Any]:
    """Подобрать и проверить масштаб по пролётам осей и размерным подписям (чистая функция).

    При `rotation_deg == 90` цифровые оси (1..N) идут по Y, буквенные (А..Я) — по X;
    при `rotation_deg == 0` цифровые оси идут по X, буквенные — по Y.
    """
    xs, ys = digits_coords, letters_coords
    if rotation_deg == 90:
        xs, ys = ys, xs
    pairs = axis_pairs(xs, ys, unique_labels(numeric_labels), breaks, plan)
    result = validate_pairs(
        pairs, view, grid, "axis_grid", digits_vertical=rotation_deg == 90
    )
    result["printed_scale_labels"] = list(printed_denominators)
    if result["confirmed"]:
        match = _matches_printed(
            result["scale_denominator_fitted"], printed_denominators
        )
        result["printed_scale_consistent"] = match
        if match is False:
            result.update(confirmed=False, reason="printed_scale_veto")
            del result["mm_per_pdf_point_fitted"], result["scale_denominator_fitted"]
    return result


def separate_tilts(a: float, b: float) -> bool:
    """Ни одна строка размера не идёт вдоль осей обеих сеток: подписи у них разные."""
    off = abs(a - b) % 90
    return min(off, 90 - off) > 2 * _TILTED_TEXT_DEG


def tilted_labels(page: pymupdf.Page, win: Window, tilt: float) -> list[Label]:
    """Размеры вида вдоль осей с наклоном tilt, в повёрнутых координатах этих осей."""
    from cad_monolith.ray_grid import turn

    labels = []
    for block in page.get_text("dict", flags=0)["blocks"]:
        for line in block.get("lines", []):
            dx, dy = line["dir"]
            off = (math.degrees(math.atan2(dy, dx)) - tilt) % 180
            across = abs(off - 90) <= _TILTED_TEXT_DEG
            if not across and min(off, 180 - off) > _TILTED_TEXT_DEG:
                continue
            for span in line["spans"]:
                text = span["text"].strip()
                if not _LABEL_RE.fullmatch(text) or not (
                    _LABEL_MIN_MM <= int(text) <= _LABEL_MAX_MM
                ):
                    continue
                x0, y0, x1, y1 = span["bbox"]
                x, y = (x0 + x1) / 2, (y0 + y1) / 2
                if win[0] <= x <= win[2] and win[1] <= y <= win[3]:
                    labels.append(Label(*turn((x, y), tilt), int(text), across))
    return unique_labels(labels)


def _extract_numeric_labels(
    page: pymupdf.Page, text_page: pymupdf.TextPage | None = None
) -> list[Label]:
    labels = []
    if text_page is None:
        text_page = page.get_textpage(flags=0)
    directions = {
        (block["number"], index): line["dir"]
        for block in text_page.extractDICT()["blocks"]
        for index, line in enumerate(block.get("lines", []))
    }
    for x0, y0, x1, y1, text, block_no, line_no, _ in text_page.extractWORDS():
        if _LABEL_RE.fullmatch(text) and _LABEL_MIN_MM <= int(text) <= _LABEL_MAX_MM:
            dx, dy = directions.get((block_no, line_no), (0, 0))
            if max(abs(dx), abs(dy)) < 0.99995:
                continue  # Косые размеры проверяет directed_dimensions без проекции.
            width, height = x1 - x0, y1 - y0
            labels.append(
                Label(
                    (x0 + x1) / 2,
                    (y0 + y1) / 2,
                    int(text),
                    abs(dy) > abs(dx),
                    min(width, height),
                )
            )
    return unique_labels(labels)


def _printed_from_blocks(blocks: Sequence[dict[str, Any]], rx: str) -> list[int]:
    """Номиналы `М 1:NN` окна без подписей отдельных сечений и разрезов.

    Свой масштаб сечения не относится к плану и не должен накладывать на него вето.
    Вычитается только блок из одной подписи сечения с её масштабом: остальной текст
    читается целиком, поэтому «М» и «1:100» в соседних блоках не теряются. Если других
    номиналов в окне нет, сечение и есть вид: его масштаб остаётся проверкой.
    """
    texts = [
        "\n".join(
            "".join(span["text"] for span in line.get("spans", ()))
            for line in block.get("lines", ())
        )
        for block in blocks
        if block.get("type") == 0
    ]
    printed = Counter(int(m[1]) for m in re.finditer(rx, "\n".join(texts)))
    sections: Counter[int] = Counter()
    for text in texts:
        found = [int(m[1]) for m in re.finditer(rx, text)]
        if len(found) == 1 and _SECTION_ONLY_RE.fullmatch(re.sub(rx, " ", text)):
            sections.update(found)
    return sorted((printed - sections) or printed)


def local_printed(page: pymupdf.Page, win: Window, params: Params) -> list[int]:
    import pymupdf

    blocks = page.get_text("dict", flags=0, clip=pymupdf.Rect(win))["blocks"]
    return _printed_from_blocks(blocks, params.text("printed_scale_regex"))


def local_control(
    tick: Control, xs: list[float], ys: list[float], *, axes_only: bool = False
) -> bool:
    along, cross = (ys, xs) if tick.vertical else (xs, ys)
    if all(min(abs(v - p) for v in along) <= 0.25 for p in (tick.start, tick.end)):
        return True
    return (
        not axes_only
        and min(along) - 0.25 <= tick.start < tick.end <= max(along) + 0.25
        and min(cross) <= tick.track <= max(cross)
    )


def labels_tick(word: Label, tick: Control) -> bool:
    if word.value != tick.value or word.vertical not in (None, tick.vertical):
        return False
    mid, track = (word.y, word.x) if tick.vertical else (word.x, word.y)
    return (
        abs(mid - (tick.start + tick.end) / 2) <= 1
        and abs(track - tick.track) <= word.height
    )


def own_label(found: Sequence[Label], tick: Control) -> Label | None:
    """Подпись размера. У соседней цепочки бывает такая же подпись напротив того же пролёта.

    Числа одинаковы, на масштаб выбор не влияет: он нужен, чтобы подпись не досталась дважды.
    Берётся явно ближняя, при близких расстояниях связи нет.
    """

    def gap(word: Label) -> float:
        return abs((word.x if tick.vertical else word.y) - tick.track)

    ranked = sorted(found, key=gap)
    if len(ranked) > 1 and gap(ranked[1]) - gap(ranked[0]) < 0.3 * ranked[0].height:
        return None
    return ranked[0] if ranked else None


def check_ticks(
    ticks: list[Control],
    labels: Sequence[RawLabel],
    view: str,
    grid: str,
    axis_k: float | None,
) -> dict[str, Any]:
    """Засечки проверяют оси, но не суммируются с голосами тех же подписей."""
    from cad_monolith.dimension_ticks import consensus

    words = unique_labels(labels)
    pairs: list[Pair] = []
    for tick in ticks:
        own = own_label([word for word in words if labels_tick(word, tick)], tick)
        if own is None:
            return {"confirmed": False, "reason": "unlinked_dimension"}
        pairs.append(
            Pair(
                own.text_id, tick.vertical, tick.track, tick.start, tick.end, tick.value
            )
        )
    if len({p.text_id for p in pairs}) != len(pairs):
        return {"confirmed": False, "reason": "reused_dimension"}
    result = validate_pairs(pairs, view, grid, "dimension_chains")

    def rejected(reason: str) -> dict[str, Any]:
        result.pop("mm_per_pdf_point_fitted", None)
        result.pop("scale_denominator_fitted", None)
        return {**result, "confirmed": False, "reason": reason}

    # У засечки уже проверены концы, направление и единственная подпись.
    # Даже один такой конфликт нельзя отбросить как шум при оценке моды.
    if axis_k is not None and any(not _agree(t.ratio, axis_k) for t in ticks):
        return rejected("scale_conflict")
    check = consensus(ticks, REL_AGREE_TOL)
    if not check:
        return rejected(result.get("reason", "insufficient_controls"))
    ratio, used = check
    if any(not _agree(t.ratio, ratio) for t in ticks):
        return rejected("scale_conflict")
    if (
        not result["confirmed"]
        or not _agree(ratio, result["mm_per_pdf_point_fitted"])
        or (axis_k is not None and not _agree(ratio, axis_k))
    ):
        return rejected(result.get("reason", "scale_conflict"))
    return {
        **result,
        "mm_per_pdf_point_fitted": ratio,
        "scale_denominator_fitted": ratio * PT_PER_INCH / MM_PER_INCH,
        "used": len(used),
    }


def plan_scale(
    page: pymupdf.Page,
    params: Params,
    ax: Axes,
    win: Window,
    view: str,
    *,
    linear: bool,
) -> dict[str, Any]:
    """Масштаб одного плана: пролёты осей и размеры с засечками внутри его рамки.

    У линейного плана засечки обязательны: без них масштаб не подтверждён.
    """
    import pymupdf

    from cad_monolith.dimension_ticks import controls

    clip = pymupdf.Rect(win)
    labels = [v for v in _extract_numeric_labels(page) if (v.x, v.y) in clip]
    grid = ax.building_suffix or "primary"
    res = fit_axis_grid_scale(
        digits_coords=list(ax.x_by_num.values()),
        letters_coords=list(ax.y_by_let.values()),
        numeric_labels=labels,
        rotation_deg=ax.rotation_deg,
        printed_denominators=local_printed(page, win, params),
        view=view,
        grid=grid,
    )
    if res["confirmed"]:
        xs, ys = list(ax.x_by_num.values()), list(ax.y_by_let.values())
        if ax.rotation_deg == 90:
            xs, ys = ys, xs
        chosen = [
            tick
            for tick in controls(page, win, bold_ticks=linear)
            if local_control(tick, xs, ys, axes_only=linear)
        ]
        check = check_ticks(chosen, labels, view, grid, res["mm_per_pdf_point_fitted"])
        res["tick_check"] = check
        if not check["confirmed"] and (
            linear or check["reason"] not in MISSING_EVIDENCE
        ):
            res.update(
                confirmed=False,
                reason="unverified_prefix_dimensions" if linear else check["reason"],
            )
            del res["mm_per_pdf_point_fitted"], res["scale_denominator_fitted"]
    return res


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
    from cad_monolith.params import load_params

    params = load_params(params_path)
    out_dir.mkdir(parents=True, exist_ok=True)
    with pdf_path.open("rb") as stream:
        pdf_sha256 = hashlib.file_digest(stream, "sha256").hexdigest()

    doc = pymupdf.open(str(pdf_path))
    confirmed_pages: list[int] = []
    unconfirmed: dict[str, str] = {}
    try:
        target_pages = (
            list(pages) if pages is not None else list(range(1, doc.page_count + 1))
        )
        for pno in target_pages:
            if not (1 <= pno <= doc.page_count):
                unconfirmed[str(pno)] = "page_out_of_range"
                continue
            page = doc[pno - 1]
            plan = None
            try:
                linear = line_plans.is_line_plan(page)
                if linear:
                    plan = line_plans.locate(page, params)
                    if plan is None:
                        unconfirmed[str(pno)] = "ambiguous_prefix_grid"
                        continue
                    ax = plan.axes
                    win = plan.clip
                else:
                    ax, win, _info = locate_plan(page, params)
            except PlanNotFoundError as exc:
                unconfirmed[str(pno)] = f"no_axes:{exc}"
                continue
            except (ValueError, RuntimeError, LookupError, ArithmeticError) as exc:
                unconfirmed[str(pno)] = f"axes_error:{type(exc).__name__}"
                continue

            res = plan_scale(page, params, ax, win, str(pno), linear=linear)
            if not res.get("confirmed"):
                unconfirmed[str(pno)] = str(res.get("reason") or "unconfirmed")
                (out_dir / f"p{pno:04d}_diagnostics.json").write_text(
                    json.dumps(res, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                )
                continue
            payload = {
                **res,
                "schema": SCHEMA_NAME,
                "source": "axis_grid",
                "status": "dimension_checks_passed",
                "pdf_sha256": pdf_sha256,
            }
            scale_path = out_dir / f"p{pno:04d}_scale.json"
            if plan is not None:
                from monolith_line_views import frame

                payload["line_frame"] = frame(plan, pno)
            scale_path.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            confirmed_pages.append(pno)
    finally:
        doc.close()

    return {
        "ok": True,
        "confirmed_pages": confirmed_pages,
        "unconfirmed": unconfirmed,
    }


def select_plans(pdf: Path, root: Path, params_path: Path | None, target: Path) -> None:
    """Ровно предикат extract_pages(pages=None), без преждевременного построения осей."""
    sys.path.insert(0, str(root / "cad_monolith"))
    import pymupdf

    from cad_monolith.params import load_params
    from cad_monolith.version import GENERATOR_VERSION
    from monolith_selection import selection_classifier

    sheet_kind = selection_classifier()
    params = load_params(params_path)
    with pdf.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    with pymupdf.open(pdf) as doc:
        pages = [
            i + 1
            for i, page in enumerate(doc)
            if sheet_kind(page, params)[0] is not None
        ]
    target.write_text(
        json.dumps(
            {
                "schema": "cad_monolith.selection.v1",
                "generator_version": GENERATOR_VERSION,
                "pdf_sha256": digest,
                "params_sha256": params.sha256,
                "pages": pages,
            }
        ),
        encoding="utf-8",
    )


def main(argv: Sequence[str] | None = None) -> int:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    parser = argparse.ArgumentParser(description="Расчёт scale.json по сетке осей КР")
    parser.add_argument("--pdf", type=Path, required=True)
    parser.add_argument("--generators-root", type=Path, required=True)
    parser.add_argument("--pages", type=int, nargs="+", default=None)
    parser.add_argument("--params", type=Path, default=None)
    outputs = parser.add_mutually_exclusive_group(required=True)
    outputs.add_argument("--out-dir", type=Path)
    outputs.add_argument("--select-plans", type=Path)
    ns = parser.parse_args(argv)
    if ns.select_plans:
        if ns.pages:
            parser.error("--select-plans требует весь PDF")
        select_plans(ns.pdf, ns.generators_root, ns.params, ns.select_plans)
        return 0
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
