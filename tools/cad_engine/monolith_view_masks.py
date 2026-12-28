"""Локальные маски КР: запускается только интерпретатором CAD после проверки осей ROI."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import asdict
from functools import partial
from itertools import combinations
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, NamedTuple, NotRequired, TypedDict

if TYPE_CHECKING:
    import pymupdf
    from cad_monolith.dimension_ticks import Control
    from cad_monolith.edge_bridges import Twin
    from cad_monolith.opening_marks import Stroke
    from cad_monolith.params import Params
    from cad_monolith.plan_evidence import Line
    from cad_monolith.plan_masks import Layers, MaskProfile
    from cad_monolith.scale import ScaleInfo
    from monolith_axis_scale import Label, RawLabel, Window
    from monolith_layers import Dimension
    from monolith_levels import SectionCandidate
    from shapely.geometry import Polygon


# Ступени и знак разрыва читаются только из тайлов. На смешанном листе подложка
# такая же, поэтому зоны проверки ищутся и там; на векторе и одном растре — нет.
STAIR_SOURCES: Final = frozenset({"tiles", "mixed"})

type SheetMasks = tuple[
    dict[str, object], SectionCandidate | None, dict[tuple[str, int], int]
]


class Grid(TypedDict):
    x_pt: dict[str, float]
    y_pt: dict[str, float]
    rotation_deg: int
    # Наклон осей к рамке листа; координаты сетки тогда — в осях, повёрнутых на него.
    tilt_deg: NotRequired[float]


class MarkGrid(TypedDict):
    loose_marks: list[str]
    loose_pt: NotRequired[list[list[float]]]


class View(TypedDict):
    roi: int
    bounds_norm: list[float]
    building_axes: dict[str, Grid]
    primary_building: NotRequired[str]
    line_confirmed_marks: NotRequired[list[str]]
    axes: Grid | None
    second_axes: NotRequired[list[Grid]]
    marker_warnings: NotRequired[list[str]]
    mark_grid: NotRequired[MarkGrid]


class TitleHints(TypedDict, total=False):
    """Что лист говорит о виде с заголовком; у вида без заголовка пусто."""

    titled: bool
    twin: Twin


class Ticks(NamedTuple):
    bars: list[Control]
    # Жирные засечки проверяют масштаб осей, но сами его не дают.
    check_only: bool


class ScaleError(ValueError):
    def __init__(self, reason: str, evidence: dict[str, object]) -> None:
        super().__init__(reason)
        self.evidence = evidence


class RasterLimit(ValueError):
    """Адрес отказавшего вида для офлайн-сверки; причина отказа остаётся прежней."""

    def __init__(self, reason: str, roi: int, scales: dict[str, ScaleInfo]) -> None:
        super().__init__(reason)
        self.roi = roi
        self.scales = scales


def _lone_rivals(result: dict[str, Any], true: float) -> bool:
    """Каждое несогласное прочтение держится на одной подписи."""
    import monolith_axis_scale as engine

    rows = [r["mm_per_pt"] for r in result["observations"]]
    return all(
        sum(engine._agree(value, row) for row in rows) == 1
        for found in result["alternatives"].values()
        for value in found
        if not engine._agree(value, true)
    )


def fit(
    digits: list[float],
    letters: list[float],
    rotation: int,
    labels: Sequence[RawLabel],
    printed: list[int],
    dimensions: list[Control],
    *,
    view: str = "plan",
    grid: str = "primary",
    claimed: set[str] | None = None,
    check_only: bool = False,
    loose: MarkGrid | None = None,
    plan: Window | None = None,
) -> tuple[ScaleInfo, dict[str, object]]:
    import monolith_axis_scale as engine
    from cad_monolith.scale import ScaleInfo

    xs, ys = (letters, digits) if rotation == 90 else (digits, letters)
    unique_words = engine.unique_labels(labels)
    non_axis_ids: set[str] = set()
    if dimensions:
        for word in unique_words:
            matched = [tick for tick in dimensions if engine.labels_tick(word, tick)]
            if len(matched) != 1:
                continue
            tick = matched[0]
            if sum(1 for other in unique_words if engine.labels_tick(other, tick)) != 1:
                continue
            along = ys if tick.vertical else xs
            # На общем плане размер через несколько осей не принадлежит соседнему пролёту:
            # из пролётов он убирается, а проверяют его засечки.
            through = plan is not None and any(
                tick.start + 0.25 < v < tick.end - 0.25 for v in along
            )
            if (
                not through
                and along
                and all(min(abs(v - pt) for v in along) <= 0.25 for pt in (tick.start, tick.end))
            ):
                continue
            non_axis_ids.add(word.text_id)
    axis_labels = (
        [word for word in unique_words if word.text_id not in non_axis_ids]
        if non_axis_ids
        else labels
    )
    result = engine.fit_axis_grid_scale(
        digits_coords=digits,
        letters_coords=letters,
        numeric_labels=axis_labels,
        rotation_deg=rotation,
        printed_denominators=printed,
        view=view,
        grid=grid,
        breaks=[(x, y) for x, y in loose.get("loose_pt", ())] if loose else (),
        plan=plan,
    )
    selected = [c for c in dimensions if engine.local_control(c, xs, ys)]
    source = "axis_grid"
    k = result.get("mm_per_pdf_point_fitted")
    check = engine.check_ticks(selected, labels, view, grid, k)
    evidence: dict[str, object] = {"axis_fit": result, "tick_check": check}
    if result.get("reason") == "ambiguous_scale" and check["confirmed"]:
        # Одинокая подпись попала к чужой паре осей: засечки обоих направлений показывают верное
        # прочтение. Ряд из нескольких несогласных пролётов — настоящий спор, его не решаем.
        true = check["mm_per_pdf_point_fitted"]
        near = [
            [v for v in row if engine._agree(v, true)]
            for row in result["alternatives"].values()
        ]
        rivals = sum(len(row) for row in result["alternatives"].values()) - 2
        lone = _lone_rivals(result, true)
        if len(near) == 2 and all(len(row) == 1 for row in near) and rivals == 1 and lone:
            k = round(sum(row[0] for row in near) / 2, 6)
            evidence["ambiguity"] = "resolved_by_ticks"
    for diagnostic in (result, check):
        if diagnostic is result and "ambiguity" in evidence:
            continue
        if (
            not diagnostic["confirmed"]
            and diagnostic["reason"] not in engine.MISSING_EVIDENCE
        ):
            raise ScaleError(diagnostic["reason"], evidence)
    if check["confirmed"]:
        ratio = check["mm_per_pdf_point_fitted"]
        evidence["dimensions"] = [asdict(c) for c in selected]
        denom = ratio * engine.PT_PER_INCH / engine.MM_PER_INCH
        match = engine._matches_printed(denom, printed)
        if match is False:
            raise ScaleError("scale_conflict", evidence)
        if k is None and match is True and not check_only:
            if any(
                not engine._agree(ratio, item["mm_per_pt"])
                for item in result["observations"]
            ):
                raise ScaleError("scale_conflict", evidence)
            source = "dimension_chains"
            k = round(ratio, 6)
    # Марка без своей линии: сетка неполная, пролёты осей без засечек её не доказывают.
    if (
        loose
        and loose["loose_marks"]
        and not check["confirmed"]
        and (k is not None or loose.get("loose_pt"))
    ):
        raise ScaleError("loose_axis_marks", evidence)
    if k is None or not engine.MIN_K_MM_PER_PT <= k <= engine.MAX_K_MM_PER_PT:
        raise ScaleError(result.get("reason", "unconfirmed_scale"), evidence)
    if claimed is not None:
        ids = {
            row["text_id"]
            for proof in (result, check)
            if proof["confirmed"]
            for row in proof["observations"]
            if row["inlier"]
        }
        if ids & claimed:
            raise ScaleError("shared_grid_dimensions", evidence)
        claimed.update(ids)
    scale = ScaleInfo("confirmed", k, source, "dimension_checks_passed", None)
    return scale, {**evidence, **scale.out()}


def view_ticks(page: pymupdf.Page, win: Window) -> Ticks:
    """Размеры вида с засечками: тонкие, а если их на виде нет совсем — жирные.

    Жирные только добавляют проверку масштаба. Размер со второй засечкой вплотную к концу
    контролем не становится: до какой из них он проставлен, по подписи не решить.
    """
    from cad_monolith.dimension_ticks import controls

    if thin := controls(page, win):
        return Ticks(thin, False)
    return Ticks(controls(page, win, bold_ticks=True, sure_ends=True), True)


def _plan_scale(
    grid: Grid,
    labels: list[Label],
    printed: list[int],
    ticks: list[Control],
    exclude: list[Window],
    view: str,
    building: str,
    claimed: set[str],
    *,
    check_only: bool = False,
    loose: MarkGrid | None = None,
    plan: Window | None = None,
) -> tuple[ScaleInfo, dict[str, object]]:
    """Штамп и таблица не могут доказывать масштаб. Конфликты проверяем до отбора."""
    import monolith_axis_scale as engine

    def inside(x: float, y: float) -> bool:
        return any(a <= x <= u and b <= y <= v for a, b, u, v in exclude)

    def solve(
        words: list[Label], bars: list[Control], used: set[str]
    ) -> tuple[ScaleInfo, dict[str, object]]:
        return fit(
            list(grid["x_pt"].values()),
            list(grid["y_pt"].values()),
            grid["rotation_deg"],
            words,
            printed,
            bars,
            view=view,
            grid=building or "primary",
            claimed=used,
            check_only=check_only,
            loose=loose,
            plan=plan,
        )

    local = [word for word in labels if not inside(word.x, word.y)]
    if len(local) == len(labels):
        return solve(labels, ticks, claimed)
    full, proof = solve(labels, ticks, claimed.copy())
    # Удаляем вместе с подписью её размер. Не перепривязываем засечки к соседнему числу.
    omitted = [word for word in labels if inside(word.x, word.y)]
    bars = [
        tick for tick in ticks if not any(engine.labels_tick(w, tick) for w in omitted)
    ]
    try:
        scale, result = solve(local, bars, claimed)
    except ScaleError as exc:
        raise ScaleError(
            "service_dimension", {"full": proof, "plan": exc.evidence}
        ) from exc
    if (
        full.mm_per_pt is None
        or scale.mm_per_pt is None
        or not engine._agree(full.mm_per_pt, scale.mm_per_pt)
    ):
        raise ScaleError("service_dimension", {"full": proof, "plan": result})
    return scale, {**result, "excluded_labels": len(omitted)}


def _grid_box(grid: Grid) -> Window:
    """Рамка сетки в пунктах листа; у наклонной сетки — рамка её повёрнутых углов."""
    xs, ys = list(grid["x_pt"].values()), list(grid["y_pt"].values())
    if grid["rotation_deg"] == 90:
        xs, ys = ys, xs
    corners = [(x, y) for x in (min(xs), max(xs)) for y in (min(ys), max(ys))]
    if tilt := grid.get("tilt_deg", 0.0):
        from cad_monolith.ray_grid import turn

        corners = [turn(point, -tilt) for point in corners]
    u, v = zip(*corners, strict=True)
    return min(u), min(v), max(u), max(v)


def _common_box(grids: dict[str, Grid]) -> Window | None:
    """Рамка всех сеток общего плана; у плана с одной сеткой прежнее правило."""
    if len(grids) < 2:
        return None
    rows = [_grid_box(g) for g in grids.values()]
    return (
        min(b[0] for b in rows),
        min(b[1] for b in rows),
        max(b[2] for b in rows),
        max(b[3] for b in rows),
    )


def _tilted_scale(
    page: pymupdf.Page,
    win: Window,
    exclude: list[Window],
    view: View,
    grids: list[Grid],
    printed: list[int],
    straight: list[Label],
) -> tuple[ScaleInfo, dict[str, object]]:
    """Масштаб вида с наклонными осями: каждая сетка вида проверяется по своим размерам.

    Засечки наклонных размеров не читаются, там довод один — пролёты осей. Сетка без
    вывода масштаба ничего не портит, а противоречие двух сеток — отказ.

    Марка без своей линии: какие пролёты полные, неизвестно, одного довода мало. Второй —
    засечки прямой сетки или сетка другого наклона: у неё свои оси и свои размеры.
    """
    import monolith_axis_scale as engine
    from cad_monolith.mark_grid import MIN_AXES
    from cad_monolith.ray_grid import turn
    from cad_monolith.scale import ScaleInfo

    def short(grid: Grid) -> bool:
        return min(len(grid["x_pt"]), len(grid["y_pt"])) < MIN_AXES

    loose = view["mark_grid"].get("loose_pt", ())
    first = grids[0].get("tilt_deg", 0.0)
    proofs: dict[str, object] = {}
    found: list[float] = []
    proved: list[float] = []
    ticked = False
    unsure: list[list[float]] = []
    for i, grid in enumerate(grids):
        tilt = grid.get("tilt_deg", 0.0)
        breaks = [
            list(turn(turn((x, y), -first), tilt)) for x, y in loose
        ]
        key = f"grid_{i}"
        if not tilt:
            # У прямой сетки засечки видны: размер не от оси к оси в пролёты не попадёт.
            ticks = view_ticks(page, win)
            try:
                scale, check = _plan_scale(
                    grid,
                    straight,
                    printed,
                    ticks.bars,
                    exclude,
                    str(view["roi"]),
                    "",
                    set(),
                    check_only=ticks.check_only,
                    loose={"loose_marks": [], "loose_pt": breaks},
                )
            except ScaleError as exc:
                proofs[key] = exc.evidence
                fitted = exc.evidence.get("axis_fit")
                if str(exc) == "ambiguous_scale" and isinstance(fitted, dict):
                    unsure += [row for row in fitted["alternatives"].values() if row]
                elif str(exc) not in engine.MISSING_EVIDENCE:
                    raise ScaleError(str(exc), proofs) from exc
                continue
            proofs[key] = check
            if scale.mm_per_pt is not None:
                found.append(scale.mm_per_pt)
                proved.append(tilt)
                bars = check.get("tick_check")
                ticked = isinstance(bars, dict) and bars["confirmed"]
            continue
        labels = [
            word
            for word in engine.tilted_labels(page, win, tilt)
            if not any(
                a <= x <= u and b <= y <= v
                for x, y in [turn((word.x, word.y), -tilt)]
                for a, b, u, v in exclude
            )
        ]
        result = engine.fit_axis_grid_scale(
            digits_coords=list(grid["x_pt"].values()),
            letters_coords=list(grid["y_pt"].values()),
            numeric_labels=labels,
            rotation_deg=0,
            printed_denominators=printed,
            view=str(view["roi"]),
            grid=f"tilt:{tilt}",
            breaks=breaks,
        )
        proofs[key] = {"axis_fit": result}
        if result["confirmed"]:
            found.append(result["mm_per_pdf_point_fitted"])
            proved.append(tilt)
        elif result["reason"] == "ambiguous_scale":
            unsure += [row for row in result["alternatives"].values() if row]
        elif result["reason"] == "direction_mismatch" and i and short(grid):
            # Две оси — один пролёт: чужую подпись рядом с его серединой нечем опровергнуть.
            # Доказывает другое направление, и оно обязано сойтись с основной сеткой.
            side = "Y" if len(grid["x_pt"]) < MIN_AXES else "X"
            unsure.append(result["alternatives"][side])
        elif result["reason"] not in engine.MISSING_EVIDENCE:
            raise ScaleError(result["reason"], proofs)
    if not found:
        raise ScaleError("unconfirmed_scale", proofs)
    if not engine._agree(min(found), max(found)) or any(
        not any(engine._agree(k, found[0]) for k in row) for row in unsure
    ):
        raise ScaleError("scale_conflict", proofs)
    if marks := view["mark_grid"]["loose_marks"]:
        second = any(engine.separate_tilts(a, b) for a, b in combinations(proved, 2))
        if not ticked and not second:
            raise ScaleError("loose_axis_marks", proofs)
        by = "ticks" if ticked else "second_grid"
        proofs["loose_marks"] = {"marks": marks, "proved_by": by}
    scale = ScaleInfo(
        "confirmed", found[0], "axis_grid", "dimension_checks_passed", None
    )
    return scale, {**proofs, **scale.out()}


def _check_edges(
    proof: dict[str, object], shape: Polygon, edges: dict[str, list[Dimension]]
) -> dict[str, object]:
    """Не выдавать размерную линию за независимое подтверждение грани проёма."""
    hits = proof.get("edges")
    if not edges or not isinstance(hits, list):
        return proof
    conflicts = []
    coords = shape.exterior.coords
    for hit in hits:
        side = hit["side"]
        for bar in edges.get(hit["primitive"], []):
            x, _, u, _ = bar.segment
            axis = int(x == u)
            a, b = sorted((coords[side][axis], coords[side + 1][axis]))
            lo, hi = bar.segment[axis::2]
            if min(b, hi) > max(a, lo):
                conflicts.append({**hit, "segment_pt": bar.segment, "value": bar.value})
                break
    if not conflicts:
        return proof
    return {
        **proof,
        "dimension_edges": conflicts,
        "edge_match": False,
        "source_ring_pt": None,
        "suggestion": "review",
    }


def window(
    page: pymupdf.Page, bounds: list[float]
) -> tuple[float, float, float, float]:
    import pymupdf

    x, y, u, v = bounds
    if not (0 <= x < u <= 1 and 0 <= y < v <= 1):
        raise ValueError("invalid_bounds")
    w, h = page.rect.width, page.rect.height
    rect = pymupdf.Rect(x * w, y * h, u * w, v * h) * page.derotation_matrix
    return rect.x0, rect.y0, rect.x1, rect.y1


def _mask_profile(params: Params) -> MaskProfile:
    from cad_monolith.plan_masks import MaskProfile

    # До смены пина в v0.14 палитра отсутствует, подсказки штриховки идут через Params.
    if hasattr(MaskProfile, "from_params"):
        return MaskProfile.from_params(params)
    return MaskProfile()


def directed_view(
    page: pymupdf.Page,
    params: Params,
    win: tuple[float, float, float, float],
    exclude: list[tuple[float, float, float, float]],
    kind: str,
    neighbor: tuple[float, float, float, float] | None = None,
) -> tuple[Layers, ScaleInfo, dict[str, object]] | None:
    """Резерв для пустого листа. Не проецировать косые оси на X/Y."""
    import monolith_axis_scale as engine
    from cad_monolith.directed_dimensions import fit_dimensions, inspect_view
    from cad_monolith.plan_masks import control_window, directed_layers
    from cad_monolith.scale import ScaleInfo

    controls = control_window(win, neighbor) if neighbor else win
    markers, dimensions = inspect_view(page, controls)
    if len({m.label for m in markers}) < 3:
        return None
    k = fit_dimensions(dimensions, engine.REL_AGREE_TOL)
    extended = k is None
    if extended:
        markers, additional = inspect_view(page, controls, overrun=True)
        # Уточнение не должно убирать противоречащие размеры первого прохода.
        dimensions = sorted(set(dimensions).union(additional))
        k = fit_dimensions(dimensions, engine.REL_AGREE_TOL)
    if k is None or not engine.MIN_K_MM_PER_PT <= k <= engine.MAX_K_MM_PER_PT:
        raise ValueError("unconfirmed_scale")
    printed = engine.local_printed(page, controls, params)
    denom = k * engine.PT_PER_INCH / engine.MM_PER_INCH
    if any(
        not d or abs(denom / d - 1) > params.num("printed_scale_tolerance")
        for d in printed
    ):
        raise ValueError("scale_conflict")
    points = [p for m in markers for p in (m.center, m.line)]
    points.extend(p for c in dimensions for p in (c.start, c.end))
    xs, ys = zip(*points, strict=True)
    support = (min(xs), min(ys), max(xs), max(ys))
    scale = ScaleInfo(
        "confirmed", round(k, 6), "dimension_chains", "dimension_checks_passed", None
    )
    layers, shades = directed_layers(
        page,
        win,
        exclude,
        support,
        scale,
        kind,
        _mask_profile(params),
        neighbor=neighbor,
    )
    return (
        layers,
        scale,
        {
            **scale.out(),
            "markers": [asdict(m) for m in markers],
            "dimensions": [asdict(c) for c in dimensions],
            "fill_grays": shades,
            "extended_ticks": extended,
            "control_window": controls,
            "parapet_window": neighbor,
            **({"key_corner": asdict(layers.key_corner)} if layers.key_corner else {}),
            **(
                {"hatch_match": asdict(layers.hatch_match)}
                if layers.hatch_match
                else {}
            ),
            "printed_denominators": sorted(printed),
        },
    )


def _lines_of(
    page: pymupdf.Page, text_page: pymupdf.TextPage | None = None
) -> list[Line]:
    import pymupdf
    from cad_monolith.plan_evidence import Line

    result: list[Line] = []
    matrix = page.rotation_matrix
    for block in page.get_text("dict", flags=0, textpage=text_page)["blocks"]:
        for line in block.get("lines", []):
            text = "".join(span["text"] for span in line["spans"]).strip()
            rect = pymupdf.Rect(line["bbox"]) * matrix
            result.append(Line(text, (rect.x0, rect.y0, rect.x1, rect.y1)))
    return result


def _strokes_of(params: Params, page: pymupdf.Page) -> list[Stroke]:
    """Сплошные линии листа без подложки соседних корпусов: точки в пунктах листа и перо."""
    from cad_monolith import line_plans, page_cache
    from cad_monolith.context import Ctx

    ctx = Ctx(page, params, page_cache.drawings(page), tuple(page.rect), None, None)
    return line_plans.strokes_of(ctx, underlay=False)


_SLAB_TITLE = re.compile(
    r"^схема расположения (фундаментных плит|плит(?:ы)? (?:перекрыти[яй]|покрыти[яй]))\b",
    re.IGNORECASE,
)


def slab_title(text: str) -> tuple[str, str] | None:
    """Запасной заголовок из PDF для уже отобранного плана. Штамп бывает усечён."""
    titles: dict[str, str] = {}
    for raw in text.splitlines():
        line = " ".join(raw.split())
        if re.match(
            r"^(ведомость (?:графической|рабочих|листов|чертежей)|"
            r"схема расположения вертикальных|план вертикальных)\b",
            line,
            re.IGNORECASE,
        ):
            return None
        if match := _SLAB_TITLE.match(line):
            titles[line] = (
                "foundation" if match[1].lower().startswith("фунд") else "horizontal"
            )
    if not titles:
        return None
    title = max(titles, key=len)
    if (
        len(title) > 250
        or title.count("(") != title.count(")")
        or not all(title.startswith(t) for t in titles)
    ):
        return None
    if titles[title] == "horizontal" and not re.search(
        r"\bотм\.\s*[+−-]\d{1,3}[.,]\d{3}(?!\d)", title, re.IGNORECASE
    ):
        return None
    return titles[title], title


def only_review(elements: Sequence[dict[str, object]]) -> bool:
    """Одни спорные контуры (например, снятые с компоновочной схемы) — листа ещё нет."""
    return all(e["class"] == "review" for e in elements)


def composite_marks(text: str) -> bool:
    """Повторяемые серии — подсказка о формате осей, не подтверждение сетки."""
    families: dict[tuple[str, str], set[str]] = {}
    for word in text.split():
        if match := re.fullmatch(r"([А-ЯA-Z]{1,3}/?)([0-9]{1,3})([₀-₉]{1,3})", word):
            families.setdefault((match[1], match[3]), set()).add(match[2])
    return sum(len(numbers) >= 3 for numbers in families.values()) >= 2


# Рамки соседних видов заходят друг на друга на пустое поле: не больше этой доли вида.
_MAX_STRIP = 0.12


def split_overlaps(
    windows: list[tuple[float, float, float, float]], grids: list[list[float]]
) -> list[tuple[float, float, float, float]]:
    """Узкое перекрытие рамок делится пополам, если сетки видов остаются внутри.

    grids — охват осей каждого вида; [] означает, что вид делить нельзя.
    """
    cut = [list(w) for w in windows]
    for i, j in combinations(range(len(windows)), 2):
        a, b = cut[i], cut[j]
        over = [min(a[k + 2], b[k + 2]) - max(a[k], b[k]) for k in (0, 1)]
        if min(over) <= 0:
            continue
        if not grids[i] or not grids[j]:
            raise ValueError("overlapping_views")
        k = 0 if over[0] < over[1] else 1
        first, second = (a, b) if a[k] <= b[k] else (b, a)
        width = min(a[k + 2] - a[k], b[k + 2] - b[k])
        if over[k] > _MAX_STRIP * width or first[k + 2] > second[k + 2]:
            raise ValueError("overlapping_views")
        first[k + 2] = second[k] = (first[k + 2] + second[k]) / 2
    result = [(w[0], w[1], w[2], w[3]) for w in cut]
    for win, grid in zip(result, grids, strict=True):
        if grid and not (
            win[0] <= grid[0]
            and win[1] <= grid[1]
            and grid[2] <= win[2]
            and grid[3] <= win[3]
        ):
            raise ValueError("overlapping_views")
    return result


def _twin(
    view: View, views: list[View], windows: list[Window], titles: dict[int, str]
) -> Twin | None:
    """План вертикалей того же листа, совмещённый с этим видом по общим осям."""
    from cad_monolith.edge_bridges import Twin
    from cad_monolith.twin_plan import plan_shift

    def axes_of(item: View) -> list[tuple[dict[str, float], dict[str, float], float]]:
        grids = [item["axes"], *item.get("second_axes", ())]
        return [(g["x_pt"], g["y_pt"], g.get("tilt_deg", 0.0)) for g in grids if g]

    found = [
        Twin(win, *shift)
        for other, win in zip(views, windows, strict=True)
        if titles.get(other["roi"]) == "vertical"
        and (shift := plan_shift(axes_of(view), axes_of(other))) is not None
    ]
    return found[0] if len(found) == 1 else None


def by_view_titles(read: Callable[[], SheetMasks]) -> SheetMasks | None:
    """Второй проход листа, которому прежний отказал: None — заголовки тоже не помогли."""
    from shapely.errors import ShapelyError

    try:
        found = read()
    except (ArithmeticError, ValueError, ShapelyError, RuntimeError):
        return None
    elements = found[0]["elements"]
    return found if isinstance(elements, list) and not only_review(elements) else None


def process(
    pdf: pymupdf.Document,
    page: pymupdf.Page,
    params: Params,
    views: list[View],
    exclusions: list[list[float]],
    kind: str,
    *,
    empty_sheet: bool,
    title: str = "",
    legacy: bool = False,
    protected_mode: str | None = None,
    by_titles: bool = False,
) -> SheetMasks:
    """by_titles — тип каждого вида берётся с его заголовка, вид без заголовка — отказ."""
    import cad_monolith
    import monolith_axis_scale as engine
    import pymupdf
    from cad_monolith.geom import poly_rings
    from cad_monolith.plan_evidence import (
        ShapeEvidence,
        floors,
        shape_evidence,
        slab_tags,
        table_levels,
    )
    from cad_monolith.plan_masks import extract, roof_pair
    from cad_monolith.slab_frames import slab_frames
    from cad_monolith.titled_views import view_kind
    from monolith_axis_spans import axis_spans, shared_axis_lines
    from monolith_layers import coverage_outline, dimension_edges, dimensions
    from monolith_levels import section_candidate
    from monolith_raster_stairs import tile_stairs
    from shapely import box, union_all

    windows = [window(page, v["bounds_norm"]) for v in views]
    # Область без сетки сохраняется в диагностике, но масок не порождает.
    active = [
        win
        for view, win in zip(views, windows, strict=True)
        if view["axes"] is not None
    ]
    # Заголовок задаёт тип, только если на листе несколько видов со своими заголовками и у
    # вида сетка по местным маркам: лист с одним планом читается по штампу, как прежде.
    titles: dict[int, str] = {}
    if any("mark_grid" in view for view in views):
        named = {
            view["roi"]: view_kind(page, win)
            for view, win in zip(views, windows, strict=True)
        }
        if by_titles or sum(found is not None for found in named.values()) >= 2:
            titles = {
                view["roi"]: found
                for view in views
                if view["axes"] is not None
                and "mark_grid" in view
                and (found := named[view["roi"]]) is not None
            }
    if by_titles and not titles:
        raise ValueError("untitled_view")
    if any(box(*a).intersection(box(*b)).area > 0 for a, b in combinations(active, 2)):
        if len(titles) != len(active):
            raise ValueError("overlapping_views")
        reach = []
        for view in views:
            if (grid := view["axes"]) is not None:
                boxes_of = [_grid_box(g) for g in (grid, *view.get("second_axes", ()))]
                reach.append(
                    [
                        *(min(b[i] for b in boxes_of) for i in (0, 1)),
                        *(max(b[i] for b in boxes_of) for i in (2, 3)),
                    ]
                )
        parts = iter(split_overlaps(active, reach))
        windows = [
            win if view["axes"] is None else next(parts)
            for view, win in zip(views, windows, strict=True)
        ]
    skipped: dict[str, str] = {}

    def skip(view: View, win: tuple[float, float, float, float], reason: str) -> None:
        """Соседний план листа с этим видом не связан: отказ остаётся за видом."""
        skipped[str(view["roi"])] = reason
        items.append(
            {
                "id": f"{view['roi']}-review-skipped",
                "class": "review",
                "polygons_pt": [poly_rings(box(*win))],
                "details": {
                    "index": 0,
                    "roi": view["roi"],
                    "reason": "view_skipped",
                    "origin": "view",
                },
            }
        )
        counts["review"] += 1

    exclude = [window(page, bounds) for bounds in exclusions]
    text_page = None
    words: list[Label] = []
    items: list[dict[str, object]] = []
    counts: Counter[str] = Counter()
    evidence: dict[str, object] = {}
    single_scale = None
    sources: set[str] = set()
    profile = _mask_profile(params)
    profiles: dict[str, object] = {}
    spans: list[dict[str, object]] = []
    raster_stairs: list[dict[str, object]] = []
    stair_views: list[int] = []
    stair_holds: list[int] = []
    directed_roi = None
    frames = None
    plan_evidence: dict[str, object] | None = None
    candidate = None
    anchors: dict[tuple[str, int], int] = {}
    classifications: dict[str, ShapeEvidence] = {}
    roof = (
        roof_pair(page, windows)
        if not active and empty_sheet and kind == "horizontal"
        else None
    )
    sheet_kind = kind
    for view, win in zip(views, windows, strict=True):
        axes = view["axes"]
        titled = titles.get(view["roi"])
        kind = titled or sheet_kind
        bars: list[Dimension] = []
        view_scale_k: float | None = None
        if by_titles and titled is None and axes is not None:
            # Тип вида без своего заголовка неизвестен: штамп описывает весь лист.
            skip(view, win, "untitled_view")
            continue
        if axes is None:
            if (
                active
                or not empty_sheet
                or kind not in {"foundation", "horizontal", "vertical"}
            ):
                continue
            if roof and win != roof[0]:
                continue
            directed = directed_view(
                page, params, win, exclude, kind, roof[1] if roof else None
            )
            if directed is None:
                continue
            if directed_roi is not None:
                raise ValueError("multiple_directed_views")
            layers, scale, check = directed
            directed_roi = view["roi"]
            evidence[str(directed_roi)] = check
            if (
                scale.mm_per_pt is not None
                and math.isfinite(scale.mm_per_pt)
                and scale.mm_per_pt > 0
            ):
                view_scale_k = float(scale.mm_per_pt)
            if len(views) == 1:
                single_scale = scale.out()
        else:
            # У одиночной сетки без суффиксов нет ключа корпуса.
            grids = view["building_axes"] or {"": axes}
            tilted = [axes, *view.get("second_axes", ())]
            if not any(grid.get("tilt_deg") for grid in tilted):
                tilted = []
            ticks: Ticks | None = None
            claimed: set[str] = set()
            scales = []
            boxes = []
            axis_lines: list[tuple[list[float], list[float]]] = []
            grid_order = sorted(
                grids, key=lambda key: key != view.get("primary_building")
            )
            try:
                for building in grid_order:
                    grid = grids[building]
                    marks = grid["x_pt"].keys() | grid["y_pt"].keys()
                    if not marks.issubset(view.get("line_confirmed_marks", [])):
                        raise ValueError("missing_axis_line")
                    # Не разбираем все штрихи тяжёлого PDF ради неполной сетки.
                    if ticks is None:
                        if text_page is None:
                            text_page = page.get_textpage(flags=0)
                            words = engine._extract_numeric_labels(page, text_page)
                        clip = pymupdf.Rect(win)
                        labels = [word for word in words if (word.x, word.y) in clip]
                        printed = engine.local_printed(page, win, params)
                        ticks = Ticks([], True) if tilted else view_ticks(page, win)
                    if tilted:
                        scale, check = _tilted_scale(
                            page, win, exclude, view, tilted, printed, labels
                        )
                        evidence[str(view["roi"])] = check
                        scales.append(scale)
                        parts_of = [_grid_box(g) for g in tilted]
                        boxes.append(
                            (
                                min(b[0] for b in parts_of),
                                min(b[1] for b in parts_of),
                                max(b[2] for b in parts_of),
                                max(b[3] for b in parts_of),
                            )
                        )
                        continue
                    x, y = list(grid["x_pt"].values()), list(grid["y_pt"].values())
                    scale, check = _plan_scale(
                        grid,
                        labels,
                        printed,
                        ticks.bars,
                        exclude,
                        str(view["roi"]),
                        building,
                        claimed,
                        check_only=ticks.check_only,
                        loose=view.get("mark_grid"),
                        plan=_common_box(grids),
                    )
                    key = f"{view['roi']}.{building}" if building else str(view["roi"])
                    evidence[key] = check
                    scales.append(scale)
                    if grid["rotation_deg"] == 90:
                        x, y = y, x
                    boxes.append((min(x), min(y), max(x), max(y)))
                    axis_lines.append((x, y))
            except ScaleError as exc:
                # Чужой вид без масштаба не отменяет соседний план: отказ остаётся за ним.
                if not titled or len(active) < 2:
                    raise
                skip(view, win, str(exc))
                continue
            if len(grids) > 1:
                shared = axis_spans(page, view["roi"], win, grids, tuple(exclude))
                spans.extend(shared)
                # Общие оси между корпусами — только опора для колонн вне рамок:
                # в границы сеток и в масштаб они не входят.
                if (lines := shared_axis_lines(page, shared)) is not None:
                    axis_lines.append(lines)
            # Общую плиту над несколькими сетками обрабатываем ровно один раз.
            if ticks and ticks.bars and scales[0].mm_per_pt is not None:
                bars = dimensions(ticks.bars, scales[0].mm_per_pt)
            if protected_mode is None:
                hints: TitleHints = {"titled": True} if titled else {}
                if titled == "horizontal" and (
                    twin := _twin(view, views, windows, titles)
                ):
                    hints["twin"] = twin
                try:
                    layers = extract(
                        pdf,
                        page,
                        win,
                        exclude,
                        boxes,
                        scales,
                        kind,
                        params,
                        profile,
                        axis_lines=axis_lines,
                        **hints,
                    )
                except ValueError as exc:
                    if str(exc) not in {
                        "raster_budget",
                        "raster_run_budget",
                        "raster_component_budget",
                        "raster_rect_budget",
                        "raster_review_budget",
                    }:
                        raise
                    raise RasterLimit(
                        str(exc),
                        view["roi"],
                        dict(zip(grid_order, scales, strict=True)),
                    ) from exc
                tiled = layers.source in STAIR_SOURCES
            else:
                tiled = protected_mode == "revit_raster_tiles"
            if tiled and kind in (
                "horizontal",
                "vertical",
                "combined",
            ):
                try:
                    zones = tile_stairs(pdf, page, win, view["roi"], tuple(exclude))
                    if len(raster_stairs) + len(zones) > 128:
                        raise ValueError("stair_zone_budget")
                    raster_stairs.extend(zones)
                    if zones:
                        stair_views.append(view["roi"])
                except (ArithmeticError, RuntimeError, ValueError):
                    stair_holds.append(view["roi"])
            if protected_mode is not None:
                continue
            if (
                scales
                and scales[0].mm_per_pt is not None
                and math.isfinite(scales[0].mm_per_pt)
                and scales[0].mm_per_pt > 0
            ):
                view_scale_k = float(scales[0].mm_per_pt)
            if len(views) == 1 and len(grids) == 1:
                single_scale = scales[0].out()
        sources.add(layers.source)
        proofs = getattr(layers, "evidence", {})
        edges = dimension_edges(
            page,
            win,
            bars,
            {hit["primitive"] for proof in proofs.values() for hit in proof["edges"]},
        )
        view_profile: dict[str, object] = {
            "source": layers.source,
            "dimension_segments": len(bars),
            "profile": asdict(profile),
            "raster": getattr(layers, "raster_stats", {}),
            "review_truncated": getattr(layers, "review_truncated", False),
        }
        profiles[str(view["roi"])] = view_profile
        if getattr(layers, "capital_note", None):
            # Отказ поиска капителей: маски вида от него не зависят.
            view_profile["capital_note"] = layers.capital_note
        if getattr(layers, "parts_log", None):
            view_profile["parts"] = layers.parts_log
        if getattr(layers, "mixed_hatch", False):
            view_profile["mixed_hatch_step"] = True
        if (
            layers.source == "single_raster"
            and len(layers.slab) == 1
            and not layers.review
            and not layers.notes
            and not exclude
        ):
            suggestion = coverage_outline(
                page,
                win,
                layers.slab[0],
                layers.raster_stats.get("px_per_pt", 0),
                profile.gray_min,
                profile.gray_max,
            )
            if suggestion:
                view_profile["coverage_outline"] = suggestion
        if titled:
            view_profile["view_kind"] = titled
        if layers.notes:
            if not titled or len(active) < 2:
                raise ValueError("incomplete_layers:" + ",".join(layers.notes))
            skip(view, win, ",".join(layers.notes))
            continue
        if (
            union_all(layers.openings)
            .intersection(union_all(layers.slab + layers.vertical))
            .area
            > 0.001
        ):
            raise ValueError("overlapping_openings")
        if (
            layers.vertical
            and sum(g.area for g in layers.vertical) - union_all(layers.vertical).area
            > 0.001
        ):
            raise ValueError("overlapping_masks")

        slab_class = "foundation" if kind == "foundation" else "slab"
        slab_evidence: dict[str, object] | None = None
        if (
            len(active) == 1
            and axes is not None
            and kind in ("combined", "horizontal")
            and layers.slab
        ):
            w, h = page.rect.width, page.rect.height
            bx0, by0, bx1, by1 = view["bounds_norm"]
            plan_visual = (bx0 * w, by0 * h, bx1 * w, by1 * h)
            excl_visual = [
                (ex0 * w, ey0 * h, ex1 * w, ey1 * h)
                for ex0, ey0, ex1, ey1 in exclusions
            ]
            lines = _lines_of(page, text_page)
            tags = slab_tags(lines, plan_visual, excl_visual)
            fl = floors(title)
            thickness_mm = sorted({t.thickness_mm for t in tags})
            tbl = table_levels(lines, fl)
            tops_mm: dict[str, int] = {
                str(n): ln.z_mm for n, ln in tbl.items() if ln.z_mm is not None
            }
            direct = {
                t.top.z_mm for t in tags if t.top is not None and t.top.z_mm is not None
            }
            conflict = len(direct) > 1 or bool(tbl and direct - set(tops_mm.values()))
            # Отсутствие отметки и несколько возможных отметок — разные случаи.
            # Если у подписи есть конкуренты, разрез не должен выбрать за нас.
            for tag in tags:
                if tag.top is not None:
                    continue
                left, top, right, bottom = tag.label.bounds
                if any(
                    line.z_mm is not None
                    and left <= (line.bounds[0] + line.bounds[2]) / 2 <= right
                    and 0 < top - line.bounds[1] <= 2.2 * (bottom - top)
                    for line in lines
                ):
                    conflict = True
            if len(fl) == 1 and len(direct) == 1 and all(t.top for t in tags):
                tops_mm[str(fl[0])] = next(iter(direct))
            if conflict:
                tops_mm.clear()
            if (
                len(views) == 1
                and len(view["building_axes"]) == 1
                and len(layers.slab) == len(thickness_mm) == 1
                and not view.get("marker_warnings")
                and not conflict
                and "фрагмент" not in title.casefold()
            ):
                (grid_name,) = view["building_axes"]
                anchors = {(grid_name, int(f)): z for f, z in tops_mm.items()}
                if len(fl) == 1 and not direct and len(tags) == 1:
                    candidate = section_candidate(
                        grid_name,
                        frozenset(view.get("line_confirmed_marks", [])),
                        fl[0],
                        thickness_mm[0],
                        plan_visual,
                        lines,
                    )
            if fl or thickness_mm or tops_mm:
                slab_evidence = {
                    "roi": view["roi"],
                    "floors": fl,
                    "thickness_mm": thickness_mm,
                    "tops_mm": tops_mm,
                    "source": "table" if tbl else "plan" if tops_mm else None,
                    "conflict": conflict,
                }
                plan_evidence = slab_evidence

        classified_verticals: list[tuple[str, Polygon, ShapeEvidence | None]] = []
        if layers.vertical:
            slab_bounds = union_all(layers.slab).bounds if layers.slab else None
            for shape in layers.vertical:
                if shape.is_empty or not shape.is_valid:
                    raise ValueError("invalid_polygon")
                if view_scale_k is not None:
                    evidence_shape = shape_evidence(
                        shape, layers.openings, view_scale_k, params, slab_bounds
                    )
                    classified_verticals.append(
                        (evidence_shape.kind, shape, evidence_shape)
                    )
                else:
                    classified_verticals.append(("vertical", shape, None))

        groups: list[tuple[str, list[Polygon]]] = [
            (slab_class, layers.slab),
            ("slab_hole", layers.openings),
            ("review", [f.shape for f in layers.review]),
        ]
        if legacy:
            groups.insert(1, ("vertical", layers.vertical))
        if directed_roi is not None and kind == "horizontal":
            from cad_monolith.plan_masks import control_window

            frame_win = control_window(win, roof[1]) if roof else win
            shapes_by_id = {
                f"{view['roi']}-{key}-{index}": shape
                for key, shapes in groups
                for index, shape in enumerate(shapes)
                if key == "slab"
                or (key == "review" and layers.review[index].reason == "adjacent_fill")
            }
            frames = slab_frames(page, frame_win, exclude, shapes_by_id)
        for key, shapes in groups:
            if (
                key != "review"
                and sum(g.area for g in shapes) - union_all(shapes).area > 0.001
            ):
                raise ValueError("overlapping_masks")
            for index, shape in enumerate(shapes):
                if shape.is_empty or not shape.is_valid:
                    raise ValueError("invalid_polygon")
                details: dict[str, object] = {"index": index, "roi": view["roi"]}
                proof = proofs.get(f"{key}-{index}")
                if proof:
                    proof = _check_edges(proof, shape, edges)
                    if proof.get("dimension_edges"):
                        details["dimension_conflict"] = True
                    details["primitive_review"] = proof
                    details["primitive_suggestion"] = proof["suggestion"]
                if roof:
                    details["roof_without_parapets"] = True
                if key == "slab" and layers.key_corner:
                    details["key_corner_cells"] = layers.key_corner.cells
                if key == "slab" and slab_evidence is not None and not legacy:
                    details["thickness"] = slab_evidence["thickness_mm"]
                    details["tops"] = slab_evidence["tops_mm"]
                if key == "vertical" and layers.hatch_match:
                    details["verified_hatch"] = True
                    details["legend_conflict"] = (
                        layers.hatch_match.sample_gray
                        != layers.hatch_match.color_sample_gray
                    )
                if key == "review":
                    f = layers.review[index]
                    details.update(reason=f.reason, origin=f.origin)
                    if getattr(f, "applied", None) is not None:
                        details["applied"] = f.applied
                items.append(
                    {
                        "id": f"{view['roi']}-{key}-{index}",
                        "class": key,
                        "polygons_pt": [poly_rings(shape)],
                        "details": details,
                    }
                )
                counts[key] += 1
        vert_indices: Counter[str] = Counter()
        for position, (cls_name, shape, ev) in enumerate(classified_verticals):
            if legacy:
                if ev is not None:
                    classifications[f"{view['roi']}-vertical-{position}"] = ev
                continue
            idx = vert_indices[cls_name]
            vert_indices[cls_name] += 1
            # Ссылки lower_index адресуют все вертикали вида, независимо от класса.
            details = {"index": position, "roi": view["roi"]}
            if ev is not None:
                details["classification"] = asdict(ev)
            if any(shape is item for item in getattr(layers, "off_grid", ())):
                details["outside_grid"] = True
            if layers.hatch_match:
                details["verified_hatch"] = True
                details["legend_conflict"] = (
                    layers.hatch_match.sample_gray
                    != layers.hatch_match.color_sample_gray
                )
            items.append(
                {
                    "id": f"{view['roi']}-{cls_name}-{idx}",
                    "class": cls_name,
                    "polygons_pt": [poly_rings(shape)],
                    "details": details,
                }
            )
            counts[cls_name] += 1
        # Капители — отдельный перечень движка: в плиту, проёмы и спорные участки плиты
        # не входят. Принятая — class=capital, рамка без подтверждения — frame, подпись
        # без рамки — review. Объём добавки считает движок; null — «не определено».
        for index, cap in enumerate(getattr(layers, "capitals", ())):
            if cap.shape.is_empty or not cap.shape.is_valid:
                # Негодная рамка одной капители не отменяет маски вида.
                view_profile["capital_note"] = f"capital_geometry: h={cap.h_mm}"
                continue
            key = "capital" if cap.accepted else "frame" if cap.framed else "review"
            data = cap.out()
            details = {
                "index": index,
                "roi": view["roi"],
                "mm": cap.h_mm,
                "evidence": {**data, "mm": cap.h_mm, "status": key},
            }
            if not cap.accepted:
                details.update(reason=f"capital_{cap.reasons[0]}", origin="capital")
            items.append(
                {
                    "id": f"{view['roi']}-capital-{index}",
                    "class": key,
                    **({"area_m2": data["area_m2"]} if cap.accepted else {}),
                    "polygons_pt": [poly_rings(cap.shape)],
                    "details": details,
                }
            )
            counts[key] += 1
        # Участки толщины и балки движок отдаёт готовыми элементами: они дополняют плиту
        # вида и её контур не меняют.
        for part in getattr(layers, "parts", ()):
            items.append(
                {
                    "id": f"{view['roi']}-{part.id}",
                    "class": part.cls,
                    "polygons_pt": [poly_rings(part.geom)],
                    "details": {"roi": view["roi"], **part.details},
                }
            )
            counts[part.cls] += 1
    if raster_stairs and protected_mode is None and not sources <= STAIR_SOURCES:
        stair_holds.extend(stair_views)
        raster_stairs.clear()
    overlay = {
        **({"axis_spans": spans} if 0 < len(spans) <= 512 else {}),
        **({"raster_stairs": raster_stairs} if raster_stairs else {}),
        **({"raster_stair_holds": stair_holds} if stair_holds else {}),
    }
    if protected_mode is not None:
        return {"review": overlay, "scales": evidence}, None, {}
    if not items or len(skipped) == len(items):
        raise ValueError("no_view_masks")
    cache_reads = getattr(getattr(cad_monolith, "page_cache", None), "reads", None)
    result: dict[str, object] = {
        "status": "ok",
        "elements": items,
        "totals": {key: {"n": n} for key, n in counts.items()},
        "scale": single_scale,
        "axes": views[0]["axes"] if single_scale else None,
        "diagnostics": {
            **(
                {
                    "vertical_classes": {
                        key: asdict(ev) for key, ev in classifications.items()
                    }
                }
                if classifications
                else {}
            ),
            **({"directed_roi": directed_roi} if directed_roi is not None else {}),
            **({"slab_frames": asdict(frames)} if frames is not None else {}),
            **({"plan_evidence": plan_evidence} if plan_evidence is not None else {}),
            "view_scales": evidence,
            "view_profiles": profiles,
            **({"view_skipped": skipped} if skipped else {}),
            **overlay,
            **({"cache_reads": cache_reads(page)} if cache_reads else {}),
            "region_candidates": views,
            "rotation": page.rotation,
            "page_size_pt": [round(page.rect.width, 2), round(page.rect.height, 2)],
        },
        "sources": sorted(sources),
    }
    return result, candidate, anchors


def _check_protected_scales(
    verified: dict[str, object], saved: dict[str, dict[str, object]]
) -> None:
    """Сверяем также сами размерные цепочки, а не только итоговый коэффициент."""
    fields = ("status", "mm_per_pt", "source", "engine_status", "dimensions")
    if (
        not saved
        or verified.keys() != saved.keys()
        or any(
            not isinstance(scale, dict)
            or scale.get("status") != "confirmed"
            or scale.get("engine_status") != "dimension_checks_passed"
            or any(scale.get(k) != saved[key].get(k) for k in fields)
            for key, scale in verified.items()
        )
    ):
        raise ValueError("different_protected_scale")


def section_grids(views: list[View]) -> dict[str, set[str]]:
    grids: dict[str, set[str]] = {}
    for view in views:
        if view.get("marker_warnings") or len(view["building_axes"]) != 1:
            continue
        grid = next(iter(view["building_axes"]))
        grids.setdefault(grid, set()).update(view.get("line_confirmed_marks", []))
    return grids


def main() -> None:
    parser = argparse.ArgumentParser()
    for name in ("pdf", "generators", "params", "masks", "exclusions", "out"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--axes", type=Path)
    parser.add_argument("--line-pages", type=int, nargs="+", default=[])
    parser.add_argument("--line-scales", type=Path)
    parser.add_argument("--legacy-pages", type=int, nargs="*", default=[])
    parser.add_argument("--protected-masks", type=Path)
    parser.add_argument("--profile", type=Path)
    # Решение владельца: неподтверждённый край в объём не входит. Без аргумента край,
    # который подтвердили соседние листы, остаётся спорным, рядом пишется основание.
    parser.add_argument("--accept-supported-edges", action="store_true")
    # Маски других томов: край, совпавший с их принятой плитой, подтверждён.
    parser.add_argument("--neighbour-masks", type=Path, action="append", default=[])
    args = parser.parse_args()
    sys.path[:0] = [
        str(Path(__file__).resolve().parent),
        str(args.generators / "cad_monolith"),
    ]
    import monolith_axis_scale as engine
    import monolith_axis_series as series
    import pymupdf
    from cad_monolith import line_plans, page_cache
    from cad_monolith.params import load_params
    from cad_monolith.profile import apply_profile
    from monolith_edge_review import review
    from monolith_levels import check_sections
    from monolith_line_sheets import build
    from monolith_line_views import bind, cached_frame, checked_axes
    from monolith_plan_heights import add_plan_views
    from shapely.errors import ShapelyError

    base = load_params(args.params)
    params, profile = apply_profile(base, args.profile)
    masks = json.loads(args.masks.read_bytes())
    axes = json.loads(args.axes.read_bytes()) if args.axes else {**masks, "pages": []}
    if masks.get("volume_profile") != (profile.out() if profile else None):
        raise ValueError("different_volume_profile")
    exclusions = json.loads(args.exclusions.read_bytes())
    with args.pdf.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if axes["generator_version"] != masks["generator_version"] or any(
        d["source"]["pdf_sha256"] != digest or d["params"]["sha256"] != params.sha256
        for d in (axes, masks)
    ):
        raise ValueError("different_input")
    pages = {p["page"]: p for p in masks["pages"]}
    protected = {}
    if args.protected_masks:
        raw = args.protected_masks.read_bytes()
        prior = json.loads(raw)
        if (
            prior["schema"] != masks["schema"]
            or prior["source"]["pdf_sha256"] != digest
            or prior["params"]["sha256"] != params.sha256
            or prior.get("volume_profile") != masks.get("volume_profile")
            or len({p["page"] for p in prior["pages"]}) != len(prior["pages"])
        ):
            raise ValueError("different_protected_input")
        previous_sha = hashlib.sha256(raw).hexdigest()
        protected = {
            p["page"]: p
            for p in prior["pages"]
            if p["page"] in args.legacy_pages
            and p["status"] == "ok"
            and p["elements"]
            and p["sheet"]["mode"] in ("revit_raster_tiles", "vector_fill")
            and p["diagnostics"].get("view_scales")
            and not p["diagnostics"].get("directed_roi")
        }
    candidates: dict[int, SectionCandidate] = {}
    anchors: dict[str, dict[int, list[int]]] = {}
    with pymupdf.open(args.pdf) as pdf:
        if set(args.line_pages).intersection(p["page"] for p in axes["pages"]):
            raise ValueError("ambiguous_line_scope")
        review(pdf, params, pages, accepted=args.accept_supported_edges)
        for n in args.line_pages:
            page = pdf[n - 1]
            row = pages[n]
            # При отказе оставляем исходные маски без частичной привязки.
            candidate_row = {
                **row,
                "sheet": row["sheet"].copy(),
                "diagnostics": row["diagnostics"].copy(),
                "elements": [
                    {**e, "details": e["details"].copy()} for e in row["elements"]
                ],
            }
            try:
                frame = cached_frame(args.line_scales, row, digest)
                bind(page, candidate_row, params, _lines_of(page), frame)
            except (
                ArithmeticError,
                ValueError,
                ShapelyError,
                RuntimeError,
                LookupError,
            ):
                row["diagnostics"]["view_fallback"] = "unverified_line_plan"
            else:
                pages[n] = candidate_row
        for record in axes["pages"]:
            n = record["page"]
            page = pdf[n - 1]
            diag = record["diagnostics"]
            if diag["rotation"] != page.rotation or diag["page_size_pt"] != [
                round(page.rect.width, 2),
                round(page.rect.height, 2),
            ]:
                raise ValueError("different_page_geometry")
            if line_plans.is_line_plan(page):
                if n in protected:
                    raise ValueError("different_protected_mode")
                if diag.get("line_views"):
                    # На листе несколько планов: масштаб и маски — по видам.
                    pages[n] = build(
                        page, params, base, record, pages[n], _lines_of(page)
                    )
                continue
            sheet = record["sheet"]
            original = pages[n]
            old = protected.get(n)
            if old:
                # Для защищённой маски обновляем только подсказки. Оси и масштаб
                # проверяем заново. При отказе масштаба лист остаётся с прежней
                # маской и пометкой на проверку: решение владельца, чтобы один лист
                # не ронял весь том. Расхождение сетки и проверенных масштабов
                # по-прежнему останавливает задание.
                before = old["diagnostics"]
                if before.pop("protected_scale_rejection", None) is not None:
                    before.pop("scale_rejection", None)
                if (
                    old["sheet"] != {**sheet, "mode": old["sheet"]["mode"]}
                    or any(
                        before[k] != diag[k]
                        for k in ("rotation", "page_size_pt", "region_candidates")
                    )
                    or not any(v["axes"] for v in diag["region_candidates"])
                ):
                    raise ValueError("different_protected_grid")
                supplement: dict[str, object] | None = None
                try:
                    supplement, _, _ = process(
                        pdf,
                        page,
                        params,
                        diag["region_candidates"],
                        exclusions[str(n)],
                        sheet["kind"],
                        empty_sheet=False,
                        protected_mode=old["sheet"]["mode"],
                    )
                except ScaleError as error:
                    # Подсказки прежней проверки тоже остаются без изменений.
                    before["protected_scale_rejection"] = str(error)[:100]
                    before["scale_rejection"] = error.evidence
                if supplement is not None:
                    verified = supplement["scales"]
                    if not isinstance(verified, dict):
                        raise ValueError("different_protected_scale")
                    _check_protected_scales(verified, before["view_scales"])
                    for field in ("axis_spans", "raster_stairs", "raster_stair_holds"):
                        before.pop(field, None)
                    review = supplement["review"]
                    if not isinstance(review, dict):
                        raise ValueError("invalid_review")
                    before.update(review)
                before.setdefault(
                    "protected_source",
                    {
                        "masks_sha256": previous_sha,
                        "generator_version": prior["generator_version"],
                    },
                )
                pages[n] = old
                continue
            fallback = None
            if (
                not sheet["kind"]
                and original["status"] == "sheet_kind_unknown"
                and not original["elements"]
            ):
                fallback = slab_title(page_cache.text(page))
                if fallback:
                    sheet = {**sheet, "kind": fallback[0], "title": fallback[1]}
            read = partial(
                process,
                pdf,
                page,
                params,
                diag["region_candidates"],
                exclusions[str(n)],
                sheet["kind"],
                empty_sheet=fallback is not None
                or (
                    only_review(original["elements"])
                    and original["status"] in ("no_plan", "scale_unconfirmed")
                ),
                title=str(sheet.get("title") or ""),
                legacy=n in args.legacy_pages,
            )
            try:
                try:
                    updated, candidate, known = read()
                except ValueError as refused:
                    # Лист с готовой маской остаётся при ней; без неё терять нечего.
                    if (
                        original["status"] == "ok"
                        or not str(refused).startswith("incomplete_layers")
                        or not (again := by_view_titles(partial(read, by_titles=True)))
                    ):
                        raise
                    updated, candidate, known = again
            except (ArithmeticError, ValueError, ShapelyError, RuntimeError) as error:
                reason = str(error)[:100]
                if reason == "missing_axis_line":
                    # Локальная сетка не даёт права заменять маски всего листа.
                    checked = checked_axes(page, params, diag["region_candidates"])
                    if checked:
                        original["diagnostics"]["axis_checks"] = checked
                        if all(
                            v["axes"]
                            and not v["building_axes"]
                            and (v["axes"]["x_pt"].keys() | v["axes"]["y_pt"].keys())
                            == set(v.get("line_confirmed_marks", []))
                            for v in checked
                        ):
                            reason = "unassigned_grid"
                if isinstance(error, ScaleError):
                    original["diagnostics"]["scale_rejection"] = error.evidence
                    if reason not in engine.MISSING_EVIDENCE:
                        # Общий проход не может разрешить конфликт локальных доказательств.
                        original.update(
                            status="scale_unconfirmed",
                            scale=None,
                            elements=[],
                            totals={},
                        )
                if (
                    reason == "no_view_masks"
                    and only_review(original["elements"])
                    and composite_marks(page_cache.text(page))
                ):
                    reason = "composite_axis_marks"
                    # Лист без классификации мог не получить геометрию в первом проходе.
                    # Размеры и поворот axes уже сверены с этой страницей PDF выше.
                    original["diagnostics"].update(
                        rotation=diag["rotation"], page_size_pt=diag["page_size_pt"]
                    )
                    regions = series.split_columns(
                        page,
                        [
                            (v["roi"], v["bounds_norm"])
                            for v in diag["region_candidates"]
                        ],
                    )
                    # Отделение колонок геометрическое; надписи проверяются после разделения.
                    regions = series.exclusive_columns(page, regions, [])
                    windows = [window(page, bounds) for _, bounds in regions]
                    original["diagnostics"]["axis_series"] = [
                        {
                            "roi": roi,
                            "bounds_norm": bounds,
                            "title": heading,
                            "series": [asdict(s) for s in found],
                            "candidate_mm_per_pt": series.scale_candidate(
                                found, engine.local_printed(page, region_win, params)
                            ),
                        }
                        for (roi, bounds), region_win, found, heading in zip(
                            regions,
                            windows,
                            series.inspect(page, windows),
                            series.headings(page, windows),
                            strict=True,
                        )
                        if found
                    ]
                original["diagnostics"]["view_fallback"] = reason
                original["diagnostics"].pop("raster_limit_roi", None)
                if isinstance(error, RasterLimit):
                    original["diagnostics"]["raster_limit_roi"] = error.roi
                if fallback:
                    original["sheet"].update(kind=fallback[0], title=fallback[1])
                    original["status"] = "no_plan"
            else:
                if candidate is not None:
                    candidates[n] = candidate
                for (grid, floor), top in known.items():
                    anchors.setdefault(grid, {}).setdefault(floor, []).append(top)
                mode = "mixed"
                if updated["sources"] == ["tiles"]:
                    mode = "revit_raster_tiles"
                elif updated["sources"] == ["single_raster"]:
                    mode = "single_raster"
                elif updated["sources"] == ["vector"]:
                    mode = "vector_fill"
                pages[n] = {
                    **updated,
                    "page": n,
                    "sheet": {**sheet, "mode": mode},
                }
        grids = section_grids(
            [
                r
                for p in pages.values()
                for r in p["diagnostics"].get("region_candidates", [])
                if r.get("building_axes")
            ]
        )
        # section_levels требует ряд как минимум из трёх разных марок с суффиксом.
        grids = {
            grid: marks
            for grid, marks in grids.items()
            if sum(m.endswith(f"/{grid}") for m in marks) >= 3
        }
        sections: dict[str, dict[str, object]] = {}
        for n, proof in check_sections(
            pdf, set(pages), anchors, candidates, _lines_of, grids, sections
        ).items():
            c = candidates[n]
            ev = pages[n]["diagnostics"]["plan_evidence"]
            ev["tops_mm"][str(c.floor)] = c.top
            ev.update(source="section", section=proof)
        strokes = partial(_strokes_of, params)
        add_plan_views(pdf, list(pages.values()), _lines_of, strokes)
        # Только здесь есть виды с заголовком и отметки их плит.
        if args.neighbour_masks:
            from monolith_edge_neighbours import confirm, read_neighbours

            rows = confirm(
                pdf,
                params,
                pages,
                read_neighbours(args.neighbour_masks),
                accepted=args.accept_supported_edges,
                kept=protected,
                pdf_sha256=digest,
            )
            if any(row["accepted"] for row in rows):
                # Сведения вида ссылались на спорный край, а его заменила плита.
                add_plan_views(pdf, list(pages.values()), _lines_of, strokes)
    masks["sections"] = sections
    masks["pages"] = list(pages.values())
    args.out.write_text(
        json.dumps(masks, ensure_ascii=False, allow_nan=False, separators=(",", ":")),
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
