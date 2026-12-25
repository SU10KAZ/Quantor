"""Офлайн-сверка серой заливки. Ни периметр, ни вырезы не принимаются в обмер."""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import TypedDict

import monolith_axis_scale as axis_scale
import numpy as np
import outline_sections
import pymupdf as pdf
import shapely as sh
from cad_monolith import geometry_source, line_plans, page_cache, plan_masks
from cad_monolith.axes import Window
from cad_monolith.dimension_ticks import controls
from cad_monolith.line_plans import Plan
from cad_monolith.params import DEFAULT_PARAMS_PATH, Params, load_params
from cad_monolith.scale import load_scale
from outline_even_odd import Vertex, touching_cycles
from shapely import Polygon, box
from shapely.errors import ShapelyError
from shapely.geometry.base import BaseGeometry

type Report = dict[str, object]
RATES = (2, 4)
MAX_ITEMS = 30_000
MAX_CONTOURS = 1024
MAX_XOR_WORK = 750_000


_Element = TypedDict(
    "_Element",
    {"class": str, "polygons_pt": list[list[list[Vertex]]], "details": dict[str, str]},
)


class _Row(TypedDict):
    page: int
    status: str
    sheet: dict[str, str]
    diagnostics: dict[str, object]
    axes: dict[str, object]
    scale: dict[str, object]
    elements: list[_Element]


class _Fit(TypedDict):
    confirmed: bool
    k_x: float
    k_y: float
    mm_per_pdf_point_fitted: float
    alternatives: dict[str, list[float]]
    observations: list[dict[str, object]]


class _Proof(_Fit):
    tick_check: _Fit
    line_frame: dict[str, object]
    pdf_sha256: str
    printed_scale_consistent: bool


class _Refused(ValueError):
    pass


def _check(ok: bool, reason: str) -> None:
    if not ok:
        raise _Refused(reason)


def _fit(fit: _Fit, k: float, n: int, source: str) -> None:
    _check(fit["confirmed"] is True, "unconfirmed_scale")
    for direction, value in (("X", fit["k_x"]), ("Y", fit["k_y"])):
        _check(
            fit["alternatives"][direction] == [value]
            and abs(value / k - 1) <= 0.005
            and abs(fit["mm_per_pdf_point_fitted"] / k - 1) <= 0.005,
            "ambiguous_scale",
        )
        controls = [
            obs
            for obs in fit["observations"]
            if obs["inlier"] is True and obs["direction"] == direction
        ]
        _check(
            bool(controls)
            and all(
                obs["view"] == str(n) and obs["source"] == source for obs in controls
            ),
            "missing_controls",
        )


def _frame(page: pdf.Page, row: _Row, proof: _Proof, params: Params) -> Plan:
    _check(line_plans.locate(page, params) is None, "already_located")
    plan = outline_sections.candidate(page, params)
    if plan is None or plan.peers:
        raise _Refused("not_isolated")
    frame = proof["line_frame"]
    axes = plan.axes
    expected = {
        "rotation_deg": axes.rotation_deg,
        "x_pt": {axes.x_labels[i]: round(v, 2) for i, v in axes.x_by_num.items()},
        "y_pt": {axes.y_labels[i]: round(v, 2) for i, v in axes.y_by_let.items()},
    }
    _check(
        frame["page"] == row["page"] == page.number + 1
        and frame["axes"] == row["axes"] == expected
        and frame["clip"] == list(plan.clip)
        and frame["window"] == row["diagnostics"]["window_pt"] == list(plan.window)
        and row["diagnostics"]["rotation"] == page.rotation
        and pdf.Rect(plan.clip) in (page.rect * page.derotation_matrix)
        and pdf.Rect(plan.window) in pdf.Rect(plan.clip)
        and pdf.Rect(plan.net) in pdf.Rect(plan.window)
        and not pdf.Rect(plan.net).is_empty,
        "frame_mismatch",
    )
    # Не доверяем даже согласованной паре JSON без повторной проверки размеров.
    xs, ys = list(axes.x_by_num.values()), list(axes.y_by_let.values())
    view, grid = str(row["page"]), axes.building_suffix or "primary"
    clip = pdf.Rect(plan.clip)
    labels = [v for v in axis_scale._extract_numeric_labels(page) if (v.x, v.y) in clip]
    fitted = axis_scale.fit_axis_grid_scale(
        digits_coords=xs,
        letters_coords=ys,
        numeric_labels=labels,
        rotation_deg=axes.rotation_deg,
        printed_denominators=axis_scale.local_printed(page, plan.clip, params),
        view=view,
        grid=grid,
    )
    _check(
        fitted["confirmed"] is True
        and all(proof.get(key) == value for key, value in fitted.items()),
        "axis_replay",
    )
    if axes.rotation_deg == 90:
        xs, ys = ys, xs
    ticks = [
        tick
        for tick in controls(page, plan.clip, bold_ticks=True)
        if axis_scale.local_control(tick, xs, ys, axes_only=True)
    ]
    _check(
        axis_scale.check_ticks(
            ticks, labels, view, grid, proof["mm_per_pdf_point_fitted"]
        )
        == proof["tick_check"],
        "tick_replay",
    )
    return plan


def _budget(page: pdf.Page, win: Window) -> None:
    """До probe, XOR и первого рендера ограничить оба прохода целиком."""
    clip = pdf.Rect(win)
    sizes = [(clip.width * r + 2) * (clip.height * r + 2) for r in RATES]
    _check(max(sizes) <= 40_000_000 and sum(sizes) <= 48_000_000, "raster_budget")
    drawings = page_cache.drawings(page, extended=True)
    _check(len(drawings) <= 20_000, "drawing_budget")
    count = contours = work = xor_ops = 0
    for path in drawings:
        items = path.get("items", [])
        count += len(items)
        _check(
            count <= MAX_ITEMS and len(items) <= 4096 and path["level"] <= 16,
            "primitive_budget",
        )
        if path["type"] != "clip" and not path.get("fill"):
            continue
        start = end = None
        loops = 0
        for item in items:
            if item[0] != "l":
                loops += 1
                start = end = None
                continue
            a, b = tuple(item[1]), tuple(item[2])
            if a != end or start == end:
                loops += 1
                start = a
            end = b
        contours += loops
        # Штатный и локальный проходы. Для прямоугольника — четыре ребра.
        xor_ops += 2 * loops + int(path.get("even_odd") is True) * loops
        work += 2 * loops * sum(4 if i[0] == "re" else 1 for i in items)
        _check(contours <= MAX_CONTOURS, "contour_budget")
        _check(work <= MAX_XOR_WORK and xor_ops <= 2800, "xor_budget")


def _path(items: list[tuple[object, ...]], even_odd: bool) -> BaseGeometry | None:
    """Не разрывать непрерывную линию в стартовой вершине до проверки касания."""
    if len(items) > 4096:
        return None
    if even_odd is not True:
        return geometry_source._clip(items, False)
    rings: list[list[Vertex]] = []
    line: list[Vertex] = []
    for item in items:
        a = item[1]
        if item[0] == "re" and isinstance(a, pdf.Rect) and not a.is_empty:
            line = []
            rings.append([(a.x0, a.y0), (a.x1, a.y0), (a.x1, a.y1), (a.x0, a.y1)])
        elif (
            item[0] == "l"
            and isinstance(a, pdf.Point)
            and isinstance(item[2], pdf.Point)
        ):
            start = (a.x, a.y)
            if not line or line[-1] != start:
                line = [start]
                rings.append(line)
            line.append((item[2].x, item[2].y))
        else:
            return None
    # Штатный _clip может разбить восьмёрку на два корректных кольца,
    # хотя их границы пересекаются ещё раз. Проверяем ДО его успешного ответа.
    if len(rings) > MAX_CONTOURS or len(rings) * sum(map(len, rings)) > MAX_XOR_WORK:
        return None
    result: BaseGeometry = Polygon()
    shared: dict[Vertex, Polygon] = {}
    for ring in rings:
        if len(ring) < 3:
            return None
        polygon = Polygon(ring)
        if polygon.is_valid:
            # MuPDF может свернуть одну из петель в отдельный re.
            for point in set(ring):
                other = shared.get(point)
                if other is not None and not polygon.boundary.intersection(
                    other.boundary
                ).equals(sh.Point(point)):
                    return None
                shared[point] = polygon
            result = result.symmetric_difference(polygon)
            continue
        cycles = touching_cycles(ring, even_odd=even_odd)
        if cycles is None:
            return None
        result = result.symmetric_difference(cycles)
    return result if result.is_valid else None


def _fills(page: pdf.Page, win: Window) -> list[Polygon]:
    region = box(*win)
    clips: list[tuple[int, BaseGeometry | None]] = []
    parts: list[Polygon] = []
    paints = 0
    for path in page_cache.drawings(page, extended=True):
        level = path["level"]
        while clips and clips[-1][0] >= level:
            clips.pop()
        if path["type"] == "clip":
            clips.append((level, _path(path["items"], path.get("even_odd", False))))
            continue
        color = path.get("fill")
        if not color or max(color) - min(color) > 0.01 or not 0.2 < color[0] < 0.99:
            continue
        if not pdf.Rect(path["rect"]).intersects(pdf.Rect(win)):
            continue
        shape = _path(path["items"], path.get("even_odd", False))
        if shape is None:
            raise _Refused("unsupported_fill")
        for _, clip in clips:
            if clip is None:
                raise _Refused("unsupported_clip")
            shape = shape.intersection(clip)
        shape = shape.intersection(region)
        paints += int(shape.area >= 20)
        if 222 <= round(color[0] * 255) <= 226:
            _check(path.get("fill_opacity") == 1, "transparent_fill")
            parts.extend(plan_masks._parts(shape))
    _check(paints >= 2, "insufficient_vector")
    return parts


def _obstacles(page: pdf.Page) -> sh.STRtree:
    """Даже субпиксельный материал и кривые запрещают трактовку пустоты.

    Bbox — только запрет. Серая заливка проверяется фактическими фрагментами,
    поскольку рамка составного пути накрывает в том числе все его отверстия.
    """
    obstacles = []
    for path in page_cache.drawings(page, extended=True):
        if path["type"] not in {"f", "s", "fs"}:
            continue
        color = path.get("fill")
        if (
            path["type"] == "f"
            and color
            and min(color) >= 222 / 255
            and max(color) <= 226 / 255
        ):
            continue
        rect = pdf.Rect(path["rect"])
        width = max(0.01, float(path.get("width") or 0) / 2)
        obstacles.append(
            box(rect.x0 - width, rect.y0 - width, rect.x1 + width, rect.y1 + width)
        )
    obstacles.extend(
        box(*rect)
        for kind, rect in page.get_bboxlog()
        if kind in {"fill-text", "stroke-text", "fill-shade"}
    )
    _check(len(obstacles) <= 30_000, "overlay_budget")
    return sh.STRtree(obstacles)


def _pixels(
    page: pdf.Page, win: Window, material: Polygon, rate: int, visible: list[bool]
) -> dict[str, int]:
    clip = pdf.Rect(win) * page.rotation_matrix
    _check(
        (clip.width * rate + 2) * (clip.height * rate + 2) <= 40_000_000,
        "raster_budget",
    )
    pix = page.get_pixmap(
        matrix=pdf.Matrix(rate, rate), clip=clip, annots=False, alpha=False
    )
    image = np.frombuffer(pix.samples_mv, dtype=np.uint8).reshape(
        pix.height, pix.width, 3
    )
    i, j = (-pix.y + rate // 2) % rate, (-pix.x + rate // 2) % rate
    image = image[i::rate, j::rate, :]
    ys, xs = np.ogrid[: image.shape[0], : image.shape[1]]
    x = xs + (j + pix.x + 0.5) / rate
    y = ys + (i + pix.y + 0.5) / rate
    t = page.derotation_matrix
    u, v = t.a * x + t.c * y + t.e, t.b * x + t.d * y + t.f
    inside = sh.contains_xy(material, u, v)
    low = image.min(2)
    gray = (low >= 222) & (image.max(2) <= 226)
    for index, ring in enumerate(material.interiors):
        bounds = pdf.Rect(ring.bounds) * page.rotation_matrix
        cells = (
            slice(*np.searchsorted(y[:, 0], [bounds.y0, bounds.y1])),
            slice(*np.searchsorted(x[0], [bounds.x0, bounds.x1])),
        )
        gap = sh.contains_xy(Polygon(ring), u[cells], v[cells])
        if not gap.any() or (gap & (low[cells] < 253)).any():
            visible[index] = False
    return {
        "gray": int(gray.sum()),
        "outside_gray": int((gray & ~inside).sum()),
        "inside": int(inside.sum()),
        "inside_white": int((inside & (low >= 253)).sum()),
    }


def _verticals(row: _Row, region: Polygon) -> tuple[BaseGeometry, BaseGeometry]:
    _check(
        len(row["elements"]) <= 4096
        and sum(
            len(ring)
            for element in row["elements"]
            for part in element["polygons_pt"]
            for ring in part
        )
        <= 150_000,
        "vertical_budget",
    )
    parts: list[Polygon] = []
    uncertain: list[Polygon] = []
    for element in row["elements"]:
        # Неразобранные фрагменты тоже блокируют вырез, но не доказывают вертикаль.
        _check(
            (
                element["class"] == "vertical"
                or (
                    element["class"] == "review"
                    and element["details"]["reason"]
                    in {
                        "small_component",
                        "outside_grid",
                        "opening_mark",
                        "unhatched_gap",
                        "unhatched_strip",
                        "sparse_hatch",
                        "crossed_by_leader",
                        "edge_cut",
                        "opening_unconfirmed",
                        "pit_or_opening",
                        "underlay_edge",
                        "slab_unconfirmed",
                        "slab_edge_gap",
                        "key_plan",
                    }
                )
            )
            and bool(element["polygons_pt"]),
            "not_vertical",
        )
        for shell, *holes in element["polygons_pt"]:
            part = Polygon(shell, holes)
            _check(
                part.is_valid and part.area > 0 and region.contains_properly(part),
                "bad_vertical",
            )
            (parts if element["class"] == "vertical" else uncertain).append(part)
    _check(any(e["class"] == "vertical" for e in row["elements"]), "missing_verticals")
    return sh.union_all(parts), sh.union_all(uncertain)


def _review(
    page: pdf.Page,
    plan: Plan,
    vertical: BaseGeometry,
    uncertain: BaseGeometry,
    k: float,
    profile: plan_masks.MaskProfile,
    *,
    verified_result: bool = False,
) -> Report:
    win = plan.clip
    _budget(page, win)
    region, grid = box(*win), box(*plan.net)
    _check(
        not any(
            pdf.Rect(info["bbox"]).intersects(pdf.Rect(win))
            for info in page_cache.images(page)
        ),
        "mixed_graphics",
    )
    probe = geometry_source.probe(page, win)
    before = plan_masks.Layers(probe.source)
    if probe.source != "vector" or probe.unsupported:
        before.notes.append("unsupported_graphics")
    else:
        parts = [
            part
            for paint in probe.paints
            if profile.gray_min <= paint.gray <= profile.gray_max
            for part in plan_masks._parts(paint.shape)
        ]
        plan_masks.separate(before, parts, [], region, grid, k, profile)
    after = plan_masks.Layers("vector")
    plan_masks.separate(after, _fills(page, win), [], region, grid, k, profile)
    _check(not after.notes and len(after.slab) == 1, "ambiguous_fill")
    fill = after.slab[0]
    _check(
        not before.slab or (len(before.slab) == 1 and before.slab[0].equals(fill)),
        "baseline_loss",
    )
    _check(
        fill.is_valid
        and region.contains_properly(fill)
        and fill.intersection(grid).area >= 0.45 * grid.area,
        "insufficient_grid",
    )
    _check(
        len(fill.interiors) <= MAX_CONTOURS
        and sh.get_num_coordinates(fill) <= 40_000
        and sum(box(*r.bounds).area for r in fill.interiors) <= 4_000_000,
        "ring_budget",
    )
    obstacles = _obstacles(page)
    fragments = sh.STRtree([f.shape for f in [*before.review, *after.review]])
    visible = [True] * len(fill.interiors)
    samples = [_pixels(page, win, fill, r, visible) for r in RATES]
    for sample in samples:
        gray = sample["gray"]
        outside = sample["outside_gray"]
        _check(
            sample["inside"] > 0
            and sample["inside_white"] == 0
            and gray - outside >= 0.90 * sample["inside"]
            and outside <= 0.01 * gray,
            "visibility_mismatch",
        )
    cuts = []
    boundaries = sh.STRtree([fill.exterior, *fill.interiors])
    for index, (ring, clear) in enumerate(zip(fill.interiors, visible, strict=True), 1):
        gap = Polygon(ring)
        touching = len(boundaries.query(ring, predicate="intersects")) != 1
        contact = gap.intersects(vertical)
        small = gap.area * k * k < profile.small_ring_m2 * 1e6
        unresolved = gap.intersects(uncertain)
        fragment = bool(len(fragments.query(gap, predicate="intersects")))
        narrow = gap.buffer(-0.5).is_empty
        conflict = bool(len(obstacles.query(gap, predicate="intersects")))
        white_only = clear
        clear = clear and not (narrow or fragment or conflict)
        cuts.append(
            {
                "ring": index,
                "boundary_contact": touching,
                "vertical_contact": contact,
                "review_contact": unresolved,
                "fragment_contact": fragment,
                "primitive_conflict": conflict,
                "undersampled": narrow,
                "white_samples_only": white_only,
                "small": small,
                "visible": clear,
                "review_candidate": verified_result
                and clear
                and not (contact or unresolved or small or touching),
            }
        )
    return {
        "before": before.notes,
        "verified_result": verified_result,
        "old": len(before.slab),
        "new": 1,
        "geometry": fill.__geo_interface__,
        "rings": len(cuts),
        "cuts": cuts,
        "samples": samples,
    }


def review_document(
    source: Path,
    result: Path,
    params: Params,
    *,
    manifest: Path,
    expected_result_sha256: str | None = None,
) -> list[Report]:
    """Доверенный SHA полного результата передаётся извне, не из проверяемой папки."""
    payload = result.read_bytes()
    result_sha = hashlib.sha256(payload).hexdigest()
    if expected_result_sha256 is not None:
        _check(result_sha == expected_result_sha256, "result_sha256")
    data = json.loads(payload)
    inputs = json.loads(manifest.read_bytes())
    with source.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    _check(digest == data["source"]["pdf_sha256"] == inputs["sha"], "pdf_sha256")
    canonical = load_params(DEFAULT_PARAMS_PATH)
    _check(
        data["params"]["sha256"] == params.sha256 == canonical.sha256
        and params.copy_entries() == canonical.copy_entries()
        and plan_masks.MaskProfile.from_params(params)
        == plan_masks.MaskProfile.from_params(canonical),
        "params_sha256",
    )
    params = canonical
    _check(
        isinstance(inputs["exclude"], dict) and isinstance(inputs["regions"], dict),
        "unknown_exclusions",
    )
    _check(
        all(
            key.isascii() and key.isdecimal() and not key.startswith("0")
            for name in ("exclude", "regions")
            for key in inputs[name]
        ),
        "invalid_page_key",
    )
    rows: list[_Row] = data["pages"]
    numbers = [r["page"] for r in rows]
    _check(
        len(set(numbers)) == len(numbers) and numbers == data["source"]["pages"],
        "page_binding",
    )
    reports = []
    profile = plan_masks.MaskProfile.from_params(params)
    with pdf.open(source) as doc:
        for row in rows:
            n = row["page"]
            report: Report = {"page": n, "accepted": False, "review_only": True}
            reports.append(report)
            try:
                _check(
                    type(n) is int
                    and 1 <= n <= len(doc)
                    and row["status"] == "ok"
                    and row["sheet"]["kind"] == "combined"
                    and row["diagnostics"].get("line_warning") == "unstable_perimeter",
                    "not_target",
                )
                _check(
                    (inputs["pages"] is None or n in inputs["pages"])
                    and all(
                        inputs[key].get(str(n), []) == []
                        for key in ("exclude", "regions")
                    ),
                    "exclusions_or_regions",
                )
                path = result.parent / f"scales/p{n:04d}_scale.json"
                raw = path.read_bytes()
                scale = load_scale(path, params)
                _check(
                    hashlib.sha256(raw).hexdigest()
                    == scale.file_sha256
                    == row["scale"]["file_sha256"],
                    "scale_sha256",
                )
                proof: _Proof = json.loads(raw)
                k = scale.mm_per_pt
                if k is None or not math.isfinite(k) or k <= 0:
                    raise _Refused("invalid_scale")
                _check(
                    proof["pdf_sha256"] == digest
                    and proof["printed_scale_consistent"] is True
                    and scale.confirmed
                    and row["scale"]["status"] == "confirmed"
                    and scale.source == row["scale"]["source"] == "axis_grid"
                    and scale.engine_status
                    == row["scale"]["engine_status"]
                    == "dimension_checks_passed"
                    and k == row["scale"]["mm_per_pt"],
                    "scale_binding",
                )
                _fit(proof, k, n, "axis_grid")
                _fit(proof["tick_check"], k, n, "dimension_chains")
                page = doc[n - 1]
                plan = _frame(page, row, proof, params)
                report.update(
                    _review(
                        page,
                        plan,
                        *_verticals(row, box(*plan.clip)),
                        k,
                        profile,
                        verified_result=expected_result_sha256 is not None,
                    )
                )
                report.update(
                    pdf_sha256=digest,
                    result_sha256=result_sha,
                    scale_sha256=scale.file_sha256,
                    params_sha256=params.sha256,
                    clip_pt=plan.clip,
                    line_warning="unstable_perimeter",
                )
            except _Refused as exc:
                report["refusal"] = str(exc)
            except (
                OSError,
                ValueError,
                TypeError,
                KeyError,
                IndexError,
                ShapelyError,
                RuntimeError,
                AttributeError,
                ArithmeticError,
            ):
                report["refusal"] = "invalid_evidence"
    return reports
