"""Локальные маски КР: запускается только интерпретатором CAD после проверки осей ROI."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
from collections import Counter
from collections.abc import Sequence
from dataclasses import asdict
from itertools import combinations
from pathlib import Path
from typing import TYPE_CHECKING, NotRequired, TypedDict

if TYPE_CHECKING:
    import pymupdf
    from cad_monolith.dimension_ticks import Control
    from cad_monolith.params import Params
    from cad_monolith.plan_evidence import Line
    from cad_monolith.plan_masks import Layers, MaskProfile
    from cad_monolith.scale import ScaleInfo
    from monolith_axis_scale import RawLabel
    from monolith_levels import SectionCandidate


class Grid(TypedDict):
    x_pt: dict[str, float]
    y_pt: dict[str, float]
    rotation_deg: int


class View(TypedDict):
    roi: int
    bounds_norm: list[float]
    building_axes: dict[str, Grid]
    primary_building: NotRequired[str]
    line_confirmed_marks: NotRequired[list[str]]
    axes: Grid | None
    marker_warnings: NotRequired[list[str]]


class ScaleError(ValueError):
    def __init__(self, reason: str, evidence: dict[str, object]) -> None:
        super().__init__(reason)
        self.evidence = evidence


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
) -> tuple[ScaleInfo, dict[str, object]]:
    import monolith_axis_scale as engine
    from cad_monolith.scale import ScaleInfo

    xs, ys = (letters, digits) if rotation == 90 else (digits, letters)
    result = engine.fit_axis_grid_scale(
        digits_coords=digits,
        letters_coords=letters,
        numeric_labels=labels,
        rotation_deg=rotation,
        printed_denominators=printed,
        view=view,
        grid=grid,
    )
    selected = [c for c in dimensions if engine.local_control(c, xs, ys)]
    source = "axis_grid"
    k = result.get("mm_per_pdf_point_fitted")
    check = engine.check_ticks(selected, labels, view, grid, k)
    evidence: dict[str, object] = {"axis_fit": result, "tick_check": check}
    for diagnostic in (result, check):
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
        if k is None and match is True:
            if any(
                not engine._agree(ratio, item["mm_per_pt"])
                for item in result["observations"]
            ):
                raise ScaleError("scale_conflict", evidence)
            source = "dimension_chains"
            k = round(ratio, 6)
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


def _lines_of(page: pymupdf.Page) -> list[Line]:
    import pymupdf
    from cad_monolith.plan_evidence import Line

    result: list[Line] = []
    for block in page.get_text("dict", flags=0)["blocks"]:
        for line in block.get("lines", []):
            text = "".join(span["text"] for span in line["spans"]).strip()
            rect = pymupdf.Rect(line["bbox"]) * page.rotation_matrix
            result.append(Line(text, (rect.x0, rect.y0, rect.x1, rect.y1)))
    return result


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


def composite_marks(text: str) -> bool:
    """Повторяемые серии — подсказка о формате осей, не подтверждение сетки."""
    families: dict[tuple[str, str], set[str]] = {}
    for word in text.split():
        if match := re.fullmatch(r"([А-ЯA-Z]{1,3}/?)([0-9]{1,3})([₀-₉]{1,3})", word):
            families.setdefault((match[1], match[3]), set()).add(match[2])
    return sum(len(numbers) >= 3 for numbers in families.values()) >= 2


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
) -> tuple[dict[str, object], SectionCandidate | None, dict[tuple[str, int], int]]:
    import cad_monolith
    import monolith_axis_scale as engine
    import pymupdf
    from cad_monolith.dimension_ticks import controls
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
    from monolith_levels import section_candidate
    from shapely import box, union_all
    from shapely.geometry import Polygon

    windows = [window(page, v["bounds_norm"]) for v in views]
    # Область без сетки сохраняется в диагностике, но масок не порождает.
    active = [
        win
        for view, win in zip(views, windows, strict=True)
        if view["axes"] is not None
    ]
    if any(box(*a).intersection(box(*b)).area > 0 for a, b in combinations(active, 2)):
        raise ValueError("overlapping_views")
    exclude = [window(page, bounds) for bounds in exclusions]
    words = engine._extract_numeric_labels(page)
    items: list[dict[str, object]] = []
    counts: Counter[str] = Counter()
    evidence: dict[str, object] = {}
    single_scale = None
    sources: set[str] = set()
    profile = _mask_profile(params)
    profiles: dict[str, object] = {}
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
    for view, win in zip(views, windows, strict=True):
        axes = view["axes"]
        view_scale_k: float | None = None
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
            clip = pymupdf.Rect(win)
            labels = [word for word in words if (word.x, word.y) in clip]
            printed = engine.local_printed(page, win, params)
            ticks: list[Control] | None = None
            claimed: set[str] = set()
            scales = []
            boxes = []
            for building in sorted(
                grids, key=lambda key: key != view.get("primary_building")
            ):
                grid = grids[building]
                marks = grid["x_pt"].keys() | grid["y_pt"].keys()
                if not marks.issubset(view.get("line_confirmed_marks", [])):
                    raise ValueError("missing_axis_line")
                # Не разбираем все штрихи тяжёлого PDF ради неполной сетки.
                if ticks is None:
                    ticks = controls(page, win)
                x, y = list(grid["x_pt"].values()), list(grid["y_pt"].values())
                scale, check = fit(
                    x,
                    y,
                    grid["rotation_deg"],
                    labels,
                    printed,
                    ticks,
                    view=str(view["roi"]),
                    grid=building or "primary",
                    claimed=claimed,
                )
                key = f"{view['roi']}.{building}" if building else str(view["roi"])
                evidence[key] = check
                scales.append(scale)
                if grid["rotation_deg"] == 90:
                    x, y = y, x
                boxes.append((min(x), min(y), max(x), max(y)))
            # Общую плиту над несколькими сетками обрабатываем ровно один раз.
            layers = extract(
                pdf, page, win, exclude, boxes, scales, kind, params, profile
            )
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
        profiles[str(view["roi"])] = {
            "source": layers.source,
            "profile": asdict(profile),
            "raster": getattr(layers, "raster_stats", {}),
        }
        if layers.notes:
            raise ValueError("incomplete_layers:" + ",".join(layers.notes))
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
            lines = _lines_of(page)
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
                proof = getattr(layers, "evidence", {}).get(f"{key}-{index}")
                if proof:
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
    if not items:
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
            **({"cache_reads": cache_reads(page)} if cache_reads else {}),
            "region_candidates": views,
            "rotation": page.rotation,
            "page_size_pt": [round(page.rect.width, 2), round(page.rect.height, 2)],
        },
        "sources": sorted(sources),
    }
    return result, candidate, anchors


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
    for name in ("pdf", "generators", "params", "masks", "axes", "exclusions", "out"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--legacy-pages", type=int, nargs="*", default=[])
    parser.add_argument("--profile", type=Path)
    args = parser.parse_args()
    sys.path[:0] = [
        str(Path(__file__).resolve().parent),
        str(args.generators / "cad_monolith"),
    ]
    import monolith_axis_scale as engine
    import monolith_axis_series as series
    import pymupdf
    from cad_monolith import line_plans
    from cad_monolith.params import load_params
    from cad_monolith.profile import apply_profile
    from monolith_levels import check_sections
    from shapely.errors import ShapelyError

    params, profile = apply_profile(load_params(args.params), args.profile)
    axes = json.loads(args.axes.read_bytes())
    masks = json.loads(args.masks.read_bytes())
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
    candidates: dict[int, SectionCandidate] = {}
    anchors: dict[str, dict[int, list[int]]] = {}
    with pymupdf.open(args.pdf) as pdf:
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
                continue
            sheet = record["sheet"]
            original = pages[n]
            fallback = None
            if (
                not sheet["kind"]
                and original["status"] == "sheet_kind_unknown"
                and not original["elements"]
            ):
                fallback = slab_title(page.get_text())
                if fallback:
                    sheet = {**sheet, "kind": fallback[0], "title": fallback[1]}
            try:
                updated, candidate, known = process(
                    pdf,
                    page,
                    params,
                    diag["region_candidates"],
                    exclusions[str(n)],
                    sheet["kind"],
                    empty_sheet=fallback is not None
                    or (
                        not original["elements"]
                        and original["status"] in ("no_plan", "scale_unconfirmed")
                    ),
                    title=str(sheet.get("title") or ""),
                    legacy=n in args.legacy_pages,
                )
            except (ArithmeticError, ValueError, ShapelyError, RuntimeError) as error:
                reason = str(error)[:100]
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
                    and not original["elements"]
                    and composite_marks(page.get_text())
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
        sections: dict[str, dict[str, object]] = {}
        for n, proof in check_sections(
            pdf, set(pages), anchors, candidates, _lines_of, grids, sections
        ).items():
            c = candidates[n]
            ev = pages[n]["diagnostics"]["plan_evidence"]
            ev["tops_mm"][str(c.floor)] = c.top
            ev.update(source="section", section=proof)
    masks["sections"] = sections
    masks["pages"] = list(pages.values())
    args.out.write_text(
        json.dumps(masks, ensure_ascii=False, allow_nan=False, separators=(",", ":")),
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
