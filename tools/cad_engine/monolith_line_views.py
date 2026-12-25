"""Привязка готовой линейной маски к её сетке и таблице над маркой плиты."""

from __future__ import annotations

import hashlib
import json
import re
from itertools import pairwise
from pathlib import Path
from typing import TypedDict

import pymupdf
from cad_monolith import line_plans
from cad_monolith.params import Params
from cad_monolith.plan_evidence import LEVEL, Line
from monolith_level_table import plain_title, stamped_title, table_rows, tag_name, title_floors
from monolith_opening_reviews import openings
from monolith_stairs import StairPair
from monolith_view_masks import Grid, View, window
from shapely import Point, Polygon
from shapely.errors import ShapelyError

_DEPTH = re.compile(r"[tт]\s*=\s*(\d{2,4})\s*(?:мм)?", re.IGNORECASE)
_ROW = re.compile(r"(\d{1,3})\s*эт(?:\.|аж)?", re.IGNORECASE)
_PLAN = re.compile(
    rf"(?:{line_plans.TITLE.pattern})\s+(\d{{1,3}})(?:\s*(и|[-–—]|по)\s*(\d{{1,3}}))?"
    r"\s*этаж(?:а|ей|и)?\s+на\s+отм\.\s*(.+)",
    re.IGNORECASE,
)


def _title(lines: list[Line], original: str) -> str | None:
    """Усечённый штамп не подменяет заголовок; сверяем и его продолжение."""
    starts = [s for s in lines if line_plans.TITLE.match(s.text)]
    candidates = {s.text for s in starts if "отм." in s.text.casefold()}
    if len(candidates) != 1:
        return None
    title = candidates.pop()

    def norm(text: str) -> str:
        text = re.sub(r"(?<=\d),(?=\d{3}\b)", ".", text.casefold().replace("−", "-"))
        return re.sub(r"[\s,]", "", text.replace("…", "..."))

    if not original or not norm(title).startswith(norm(original)):
        return None
    for s in starts:
        if s.text == title:
            continue
        x, y, u, v = s.bounds
        below = [
            t.text
            for t in lines
            if x < (t.bounds[0] + t.bounds[2]) / 2 < u
            and 0.8 * (v - y) <= t.bounds[1] - y <= 1.8 * (v - y)
        ]
        if len(below) != 1 or norm(s.text + below[0]) != norm(title):
            return None
    return title


def _levels(
    title: str,
    lines: list[Line],
    tag: Line,
    rows: list[dict[str, object]],
    used_labels: set[tuple[float, ...]] | None = None,
) -> dict[str, int]:
    """Ровно одна строка на этаж. Не сортируем значения вместо чтения их подписей."""
    match = _PLAN.fullmatch(title)
    if not match:
        return {}
    lo, join, hi, tail = match.groups()
    a, b = int(lo), int(hi or lo)
    if a < 1 or b - a >= 64 or (join and b <= a):
        return {}
    floors = [a, b] if join and join.casefold() == "и" else list(range(a, b + 1))
    marks = [Line(m[0], tag.bounds).z_mm for m in LEVEL.finditer(tail)]
    if not marks or re.sub(r"[\s,и.…]", "", LEVEL.sub("", tail)):
        return {}
    x, y, u, v = tag.bounds
    h = v - y
    if h <= 0:
        return {}
    column = sorted(
        (
            s
            for s in lines
            if s.z_mm is not None
            and x <= (s.bounds[0] + s.bounds[2]) / 2 <= u
            and s.bounds[1] < y
        ),
        key=lambda s: -s.bounds[1],
    )
    result: dict[str, int] = {}
    shared = False
    prev = y
    for s in column:
        left, top, _, _ = s.bounds
        if prev - top > 1.8 * h:
            break
        if prev - top < 0.6 * h or len(result) >= len(floors) or s.z_mm is None:
            return {}
        number = floors[len(result)]
        labels = [
            (int(m[1]), row.bounds)
            for row in lines
            if (m := _ROW.fullmatch(row.text))
            and 0 <= left - row.bounds[2] <= 2 * h
            and abs(row.bounds[1] - top) < 0.4 * h
        ]
        rows.append({"top_mm": s.z_mm, "bounds_pt": s.bounds, "labels": labels})
        if used_labels is not None:
            for _, bounds in labels:
                if bounds in used_labels:
                    shared = True
                used_labels.add(bounds)
        if [n for n, _ in labels] != [number] and (labels or len(floors) > 1):
            return {}
        result[str(number)] = s.z_mm
        prev = top
    values = list(result.values())
    if shared or len(values) != len(floors) or any(l >= r for l, r in pairwise(values)):
        return {}
    abbreviated = "..." in tail or "…" in tail
    if abbreviated and len(values) < 3:
        return {}
    return (
        result if marks == ([values[0], values[-1]] if abbreviated else values) else {}
    )


def _depth_groups(
    title: str,
    lines: list[Line],
    tags: dict[Line, int],
    shapes: dict[str, list[Polygon]],
    slab_id: str,
    inverse: pymupdf.Matrix,
) -> tuple[list[dict[str, object]], dict[str, int]]:
    """Каждая марка имеет собственную колонку Z и владельца, включая спорные."""
    groups: list[dict[str, object]] = []
    levels: list[dict[str, int]] = []
    used: set[tuple[float, ...]] = set()
    used_labels: set[tuple[float, ...]] = set()
    complete = len(set(tags.values())) == 1
    for tag, depth in tags.items():
        x, y, u, v = tag.bounds
        point = Point(pymupdf.Point((x + u) / 2, (y + v) / 2) * inverse)
        owners = sorted(
            name
            for name, parts in shapes.items()
            if any(
                p.contains(point) if name == slab_id else p.covers(point) for p in parts
            )
        )
        rows: list[dict[str, object]] = []
        tops = _levels(title, lines, tag, rows, used_labels)
        # При конфликте заголовка всё равно оставляем исходные соседние отметки.
        nearby = [
            {"top_mm": s.z_mm, "bounds_pt": s.bounds}
            for s in lines
            if s.z_mm is not None
            and x <= (s.bounds[0] + s.bounds[2]) / 2 <= u
            and 0.6 * (v - y) <= y - s.bounds[1] <= 1.8 * (v - y)
        ]
        groups.append(
            {
                "bounds_pt": tag.bounds,
                "thickness_mm": depth,
                "owners": owners,
                "rows": rows,
                "nearby": nearby,
            }
        )
        if owners != [slab_id] or len(nearby) != 1 or not tops:
            complete = False
        for row in rows:
            bounds = row["bounds_pt"]
            if not isinstance(bounds, tuple) or bounds in used:
                complete = False
            else:
                used.add(bounds)
        levels.append(tops)
    if not complete or not levels or any(z != levels[0] for z in levels):
        return groups, {}
    return groups, levels[0]


def _plain_groups(
    title: str,
    lines: list[Line],
    tags: dict[Line, int],
    groups: list[dict[str, object]],
    slab_id: str,
) -> tuple[dict[str, int], list[dict[str, object]]]:
    """Заголовок без отметок: одиночный этаж — марка на плане, пачка — «Ведомость отметок»."""
    floors = title_floors(title)
    if (
        not floors
        or len(set(tags.values())) != 1
        or any(g["owners"] != [slab_id] for g in groups)
    ):
        return {}, []
    names = {tag_name(lines, tag) for tag in tags}
    if None not in names and len(names) == 1:
        rows = table_rows(lines, floors, str(names.pop()), next(iter(tags.values())))
        return {str(r["floor"]): r["top_mm"] for r in rows}, rows
    found: set[int] = set()
    for group in groups:
        nearby = group["nearby"]
        if len(floors) != 1 or not isinstance(nearby, list) or len(nearby) != 1:
            return {}, []
        group["rows"] = [{**nearby[0], "labels": []}]
        found.add(nearby[0]["top_mm"])
    return ({str(floors[0]): found.pop()}, []) if len(found) == 1 else ({}, [])


def checked_axes(page: pymupdf.Page, params: Params, views: list[View]) -> list[View]:
    """Восстановить пропущенный список привязок обычной сетки, не переобводя лист."""
    import math

    from cad_monolith.axes import PlanNotFoundError, locate_region_axes, snap_axes

    checked: list[View] = []
    strokes = None
    for view in views:
        grid = view["axes"]
        if (
            not grid
            or view["building_axes"]
            or view.get("marker_warnings")
            or view.get("line_confirmed_marks")
        ):
            checked.append(view)
            continue
        left, top, right, bottom = view["bounds_norm"]
        try:
            ax, buildings = locate_region_axes(
                page, params, region_norm=(left, top, right, bottom)
            )
        except PlanNotFoundError:
            checked.append(view)
            continue
        if strokes is None:
            # snap_axes читает только прямые штрихи. Отсечение рамкой не удлинит
            # отрезок. Порядок PDF и расчёт самой засечки остаются у движка.
            maximum = params.num("axis_snap_pen_max")
            minimum = params.num("axis_snap_min_len_pt")
            strokes = []
            for path in page.get_cdrawings(extended=True):
                if path["type"] != "s" or path["width"] > maximum:
                    continue
                segments = [
                    ("l", pymupdf.Point(a), pymupdf.Point(b))
                    for item in path["items"]
                    if item[0] == "l"
                    for a, b in [(item[1], item[2])]
                    if math.hypot(b[0] - a[0], b[1] - a[1]) >= minimum
                ]
                if segments:
                    strokes.append(
                        {"type": "s", "width": path["width"], "items": segments}
                    )
        matched: set[str] = set()
        xs, ys = snap_axes(
            ax,
            strokes,
            params,
            clip_pt=window(page, view["bounds_norm"]),
            matched=matched,
        )
        if (
            buildings
            or not matched
            or grid["rotation_deg"] != ax.rotation_deg
            or grid["x_pt"] != {ax.digit_label(i): round(x, 3) for i, x in xs.items()}
            or grid["y_pt"] != {ax.letter_label(i): round(y, 3) for i, y in ys.items()}
        ):
            checked.append(view)
            continue
        checked.append({**view, "line_confirmed_marks": sorted(matched)})
    return checked if checked != views else []


class Frame(TypedDict):
    axes: Grid
    clip: list[float]
    window: list[float]
    page: int


def frame(plan: line_plans.Plan, number: int) -> Frame:
    ax = plan.axes
    return {
        "page": number,
        "clip": list(plan.clip),
        "window": list(plan.window),
        "axes": {
            "x_pt": {ax.digit_label(i): round(x, 3) for i, x in ax.x_by_num.items()},
            "y_pt": {ax.letter_label(i): round(y, 3) for i, y in ax.y_by_let.items()},
            "rotation_deg": ax.rotation_deg,
        },
    }


def cached_frame(directory: Path | None, row: dict, digest: str) -> Frame | None:
    """Только локальный файл текущей попытки, принятый тем же CLI."""
    if directory is None:
        return None
    path = directory / f"p{row['page']:04d}_scale.json"
    if not path.is_file():
        return None
    raw = path.read_bytes()
    scale = row["scale"]
    if hashlib.sha256(raw).hexdigest() != scale.get("file_sha256"):
        raise ValueError("different_scale_file")
    data = json.loads(raw)
    if (
        data["pdf_sha256"] != digest
        or data.get("confirmed") is not True
        or data.get("tick_check", {}).get("confirmed") is not True
        or data["source"] != "axis_grid"
        or data["status"] != "dimension_checks_passed"
        or data["mm_per_pdf_point_fitted"] != scale["mm_per_pt"]
    ):
        raise ValueError("different_scale")
    return data.get("line_frame")


def _added(element: dict) -> bool:
    """Балки и участки толщины движка дополняют контуры листа: в его привязке и в поиске
    хозяина марки толщины они не участвуют. Ручные зоны поля plate_mm не имеют."""
    return element["class"] == "beam" or "plate_mm" in element["details"]


def bind(
    page: pymupdf.Page,
    row: dict,
    params: Params,
    lines: list[Line],
    proof: Frame | None = None,
) -> None:
    """Переносим только перепроверенную единственную сетку. Геометрию не заменяем."""
    diag, sheet, scale = row["diagnostics"], row["sheet"], row.get("scale")
    if (
        row["status"] != "ok"
        or sheet.get("kind") != "combined"
        or sheet.get("mode") != "vector_hatch"
        or not row["elements"]
        or not scale
        or scale.get("status") != "confirmed"
        or scale.get("engine_status") != "dimension_checks_passed"
        or scale.get("source") != "axis_grid"
        or not scale.get("mm_per_pt")
        or diag.get("line_warning")
        or diag.get("view_fallback")
        or diag.get("region_candidates")
        or diag.get("view_scales")
        or page.rotation not in (0, 90)
        or diag.get("rotation") != page.rotation
        or diag.get("page_size_pt")
        != [round(page.rect.width, 2), round(page.rect.height, 2)]
        or not line_plans.is_line_plan(page)
    ):
        return
    if proof is None:
        plan = line_plans.locate(page, params)
        if not plan:
            return
        proof = frame(plan, page.number + 1)
    if proof["page"] != page.number + 1 or proof["window"] != diag.get("window_pt"):
        return
    axes = proof["axes"]
    labels = sorted(set(axes["x_pt"]) | set(axes["y_pt"]))
    prefixes = {re.split(r"[/.]", name)[0] for name in labels}
    if (
        axes != row["axes"]
        or len(prefixes) != 1
        or not all(
            re.fullmatch(r"\d{1,3}[/.](?:[А-ЯA-Z]|\d+)", name) for name in labels
        )
    ):
        return
    grid = prefixes.pop()
    raw = proof["clip"]
    clip = pymupdf.Rect(raw) * page.rotation_matrix
    if not clip.is_valid or clip.is_empty or clip not in page.rect:
        return
    w, h = page.rect.width, page.rect.height
    bounds = [clip.x0 / w, clip.y0 / h, clip.x1 / w, clip.y1 / h]
    contours = [e for e in row["elements"] if not _added(e)]
    for item in contours:
        if item["details"].get("roi", 1) != 1 or any(
            not (raw[0] <= x <= raw[2] and raw[1] <= y <= raw[3])
            for part in item["polygons_pt"]
            for ring in part
            for x, y in ring
        ):
            return
    # locate требует совпадения всех марок с линиями, включая крайние.
    diag["region_candidates"] = [
        {
            "roi": 1,
            "bounds_norm": bounds,
            "axes": axes,
            "building_axes": {grid: axes},
            "line_confirmed_marks": labels,
        }
    ]
    diag["view_scales"] = {f"1.{grid}": scale}
    for item in row["elements"]:
        item["details"]["roi"] = 1
    slabs = [e for e in row["elements"] if e["class"] == "slab"]
    if len(slabs) == 1 and len(slabs[0]["polygons_pt"]) == 1:
        try:
            stairs: list[StairPair] = []
            reviews = openings(
                page,
                slabs[0]["polygons_pt"][0],
                [
                    p
                    for e in row["elements"]
                    if e["class"] in {"vertical", "review"}
                    for p in e["polygons_pt"]
                ],
                [
                    p
                    for e in row["elements"]
                    if e["class"] == "stairs"
                    and not e["details"].get("vertical_overlap")
                    for p in e["polygons_pt"]
                ],
                scale["mm_per_pt"],
                stairs,
            )
            if reviews:
                diag["opening_reviews"] = reviews
            if stairs:
                diag["stair_pairs"] = stairs
        except (ValueError, RuntimeError, ShapelyError, ArithmeticError):
            diag["opening_review_failed"] = True
    title = _title(lines, sheet.get("title") or "")
    plain = None
    if not title:
        # Движок узнал схему, но не её название: на листе описка в заголовке.
        plain = plain_title(lines, sheet["title"]) if sheet.get("title") else stamped_title(lines)
    title = title or plain
    if not title:
        diag["line_warning"] = "ambiguous_plan_title"
        return
    diag["original_title"] = sheet["title"]
    sheet["title"] = title
    if len(slabs) != 1 or len(slabs[0]["polygons_pt"]) != 1:
        return
    rings = slabs[0]["polygons_pt"][0]
    slab = Polygon(rings[0], rings[1:])
    if not slab.is_valid or slab.is_empty:
        return
    tags: dict[Line, int] = {}
    win = pymupdf.Rect(proof["window"]) * page.rotation_matrix
    for line in lines:
        m = _DEPTH.fullmatch(line.text)
        if not m:
            continue
        x, y, r, b = line.bounds
        center = pymupdf.Point((x + r) / 2, (y + b) / 2)
        if center in win or slab.covers(Point(center * page.derotation_matrix)):
            tags[line] = int(m[1])
        elif not any(
            re.match(r"толщина\s+(?:фундаментной\s+)?плиты\b", s.text, re.IGNORECASE)
            and abs(s.bounds[1] - y) < 0.4 * (b - y)
            and 0 < s.bounds[0] - r < 5 * (b - y)
            for s in lines
        ):
            diag["line_warning"] = "unscoped_depth"
            return
    if not tags or len(tags) > 32 or min(tags.values()) < 10:
        return
    shapes = {
        e["id"]: [Polygon(p[0], p[1:]) for p in e["polygons_pt"]]
        for e in contours
        if e["class"]
        in {"slab", "slab_hole", "stairs", "review", "zone", "unresolved_zone"}
    }
    groups, tops = _depth_groups(
        title, lines, tags, shapes, slabs[0]["id"], page.derotation_matrix
    )
    table: list[dict[str, object]] = []
    if plain:
        tops, table = _plain_groups(plain, lines, tags, groups, slabs[0]["id"])
    if any(
        (
            e["class"] in ("review", "zone", "unresolved_zone")
            # Непроверенный знак проёма не меняет отметку и толщину плиты.
            and e["details"].get("reason") != "opening_unconfirmed"
        )
        or e["details"].get("outside")
        for e in contours
    ):
        tops, table = {}, []
    diag["plan_evidence"] = {
        "roi": 1,
        "floors": list(map(int, tops)),
        "tops_mm": tops,
        "source": ("table" if len(tops) > 1 else "plan") if tops else None,
        "thickness_mm": sorted(set(tags.values())),
        "conflict": not tops,
        "labels_pt": [t.bounds for t in tags],
        "line_rows": groups[0]["rows"] if len(groups) == 1 else [],
        "depth_groups": groups,
        **({"level_table": table} if table else {}),
    }
