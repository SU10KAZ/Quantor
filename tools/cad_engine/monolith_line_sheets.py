"""Лист линейных схем с несколькими планами: масштаб, маски и подписи — у каждого вида свои.

Сетки рамок выдал проход по областям (`cad_monolith.line_views`). Здесь план читается заново и
сверяется с ними, масштаб каждого вида подтверждается его размерами. Отказ любого вида по сетке
или масштабу оставляет лист без масок: портал требует масштаб у каждой сетки листа.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Sequence
from itertools import combinations
from typing import Any

import monolith_axis_scale as engine
import pymupdf
from cad_monolith import line_plans, line_views
from cad_monolith.elements import El
from cad_monolith.geom import poly_rings
from cad_monolith.hatch_family import HatchStyle
from cad_monolith.params import Params
from cad_monolith.plan_evidence import LEVEL, Line
from cad_monolith.scale import ScaleInfo
from monolith_line_views import _DEPTH
from monolith_view_masks import window
from shapely import box, union_all
from shapely.errors import ShapelyError
from shapely.geometry import Point

Bounds = tuple[float, float, float, float]

_HEAD = re.compile(r"\bсхема\s+расположения\b|\bплан\s+несущих\s+конструкций\b", re.IGNORECASE)
_FLOOR = re.compile(r"конструкций\s+([-−]?\d{1,3})\s+этажа\s+на\s+отм\.", re.IGNORECASE)
_SOLID = ("slab", "vertical")


class Refusal(ValueError):
    def __init__(self, reason: str, evidence: dict[str, object]) -> None:
        super().__init__(reason)
        self.evidence = evidence


def _visual(page: pymupdf.Page, bounds: Sequence[float]) -> Bounds:
    w, h = page.rect.width, page.rect.height
    return bounds[0] * w, bounds[1] * h, bounds[2] * w, bounds[3] * h


def view_title(lines: Sequence[Line], area: Bounds) -> str | None:
    """Единственный заголовок внутри рамки вида. Продолжение стоит строкой ниже.

    Штамп и заголовок соседнего вида лежат за рамкой. Два разных заголовка — это не ответ.
    """
    local = [
        s
        for s in lines
        if area[0] <= (s.bounds[0] + s.bounds[2]) / 2 <= area[2]
        and area[1] <= (s.bounds[1] + s.bounds[3]) / 2 <= area[3]
    ]
    titles = set()
    for head in (s for s in local if _HEAD.search(s.text)):
        x, y, u, v = head.bounds
        text = head.text
        if not LEVEL.search(text):
            below = [
                s.text
                for s in local
                if x <= (s.bounds[0] + s.bounds[2]) / 2 <= u
                and 0.8 * (v - y) <= s.bounds[1] - y <= 1.8 * (v - y)
                and abs((s.bounds[3] - s.bounds[1]) - (v - y)) <= 0.1 * (v - y)
            ]
            if len(below) == 1:
                text = f"{text} {below[0]}"
        titles.add(" ".join(text.split()))
    return titles.pop() if len(titles) == 1 else None


def title_levels(title: str | None) -> tuple[str | None, list[int]]:
    """Этаж и отметки собственного заголовка вида, мм. Минусовые этажи — тоже этажи."""
    if not title:
        return None, []
    marks = [Line(m[0], (0, 0, 0, 0)).z_mm for m in LEVEL.finditer(title)]
    floor = _FLOOR.search(title)
    return (
        floor[1].replace("−", "-") if floor else None,
        [z for z in dict.fromkeys(marks) if z is not None],
    )


def depth_labels(lines: Sequence[Line]) -> list[tuple[Line, int, int | None]]:
    """Подписи «t=…» листа с отметкой своей рамки. Две возможные отметки — отметки нет."""
    result: list[tuple[Line, int, int | None]] = []
    for line in lines:
        if not (match := _DEPTH.fullmatch(line.text)):
            continue
        x, y, u, v = line.bounds
        above = [
            s.z_mm
            for s in lines
            if s.z_mm is not None
            and x <= (s.bounds[0] + s.bounds[2]) / 2 <= u
            and 0.5 * (v - y) <= y - s.bounds[1] <= 2.2 * (v - y)
        ]
        result.append((line, int(match[1]), above[0] if len(above) == 1 else None))
    return result


def slab_labels(
    page: pymupdf.Page, lines: Sequence[Line], slabs: Sequence[El]
) -> list[dict[str, Any]]:
    """Подписи «отметка / t=…» внутри плит вида. Подпись вне плиты к виду не относится."""
    result: list[dict[str, Any]] = []
    for line, depth, top in depth_labels(lines):
        x, y, u, v = line.bounds
        center = pymupdf.Point((x + u) / 2, (y + v) / 2) * page.derotation_matrix
        own = [s.id for s in slabs if s.geom.contains(Point(center.x, center.y))]
        if len(own) != 1:
            continue
        result.append(
            {
                "slab": own[0],
                "thickness_mm": depth,
                "top_mm": top,
                "bounds_pt": list(line.bounds),
            }
        )
    return result


def _scales(
    page: pymupdf.Page, params: Params, plans: dict[int, line_plans.Plan]
) -> dict[int, dict[str, Any]]:
    """Масштаб каждого вида. Один размер не доказывает масштаб двух видов."""
    proofs: dict[int, dict[str, Any]] = {}
    claimed: set[str] = set()
    for roi, plan in plans.items():
        view = f"{page.number + 1}.{roi}"
        proof = engine.plan_scale(page, params, plan.axes, plan.clip, view, linear=True)
        proofs[roi] = proof
        evidence: dict[str, object] = {str(i): p for i, p in proofs.items()}
        if not proof["confirmed"]:
            raise Refusal(str(proof.get("reason") or "unconfirmed_scale"), evidence)
        used = {
            row["text_id"]
            for part in (proof, proof["tick_check"])
            for row in part["observations"]
            if row["inlier"]
        }
        if used & claimed:
            raise Refusal("shared_grid_dimensions", evidence)
        claimed |= used
    return proofs


def _read_again(
    page: pymupdf.Page, params: Params, views: Sequence[dict[str, Any]]
) -> dict[int, line_plans.Plan]:
    """Планы листа с неокруглёнными осями; каждый обязан совпасть с сеткой своей рамки."""
    found = line_plans.locate_views(page, params, unread=[])
    plans: dict[int, line_plans.Plan] = {}
    for view in views:
        if view["axes"] is None:
            continue
        same = [
            plan
            for plan in found
            if line_views.frame_record(plan) == view["line_frame"]
            and line_views.axes_record(plan.axes) == view["axes"]
            and view["building_axes"] == {plan.axes.building_suffix: view["axes"]}
        ]
        if len(same) != 1:
            raise ValueError("different_line_frame")
        plans[view["roi"]] = same[0]
    if len(plans) != len(found):
        raise ValueError("different_line_frame")
    return plans


def _families(rows: Sequence[dict[str, Any]]) -> list[line_views.Family]:
    return [
        line_views.Family(
            row["building"],
            HatchStyle(row["pen"], row["angle"], tuple(row["color"])),
            tuple(row["pages"]),
        )
        for row in rows
    ]


def _build(
    page: pymupdf.Page,
    params: Params,
    base: Params,
    record: dict[str, Any],
    original: dict[str, Any],
    lines: Sequence[Line],
) -> dict[str, Any]:
    diag = record["diagnostics"]
    views = diag["region_candidates"]
    plans = _read_again(page, params, views)
    proofs = _scales(page, params, plans)
    known = _families(original["diagnostics"].get("line_hatch", []))
    items: list[dict[str, object]] = []
    scales: dict[str, object] = {}
    profiles: dict[str, dict[str, object]] = {}
    skipped: dict[str, str] = {}
    solids: list[El] = []
    warnings: list[str] = []
    for view in views:
        roi = view["roi"]
        plan = plans.get(roi)
        reason = line_views.UNREAD
        found: list[El] = []
        if plan is not None:
            proof = proofs[roi]
            k = proof["mm_per_pdf_point_fitted"]
            scale = ScaleInfo("confirmed", k, "axis_grid", "dimension_checks_passed", None)
            scales[f"{roi}.{plan.axes.building_suffix}"] = {
                "axis_fit": {a: b for a, b in proof.items() if a != "tick_check"},
                "tick_check": proof["tick_check"],
                **scale.out(),
            }
            area = _visual(page, view["bounds_norm"])
            title = view_title(lines, area)
            others = [other.net for i, other in plans.items() if i != roi]
            found, log = line_views.view_masks(page, plan, k, params, base, known, others, title)
            for item in found:
                # В каждом виде нумерация своя, а на листе имена обязаны различаться.
                item.id = f"{roi}-{item.id}"
                item.details["roi"] = roi
            slabs = [e for e in found if e.cls == "slab"]
            labels = slab_labels(page, lines, slabs)
            floor, levels = title_levels(title)
            for slab in slabs:
                slab.details["thickness"] = sorted(
                    {
                        t["thickness_mm"]
                        for t in labels
                        if t["slab"] == slab.id and [t["top_mm"]] == levels
                    }
                )
                slab.details["tops"] = {floor: levels[0]} if floor and len(levels) == 1 else {}
            reason = str(log.get("line_warning") or "no_view_masks")
            profiles[str(roi)] = {
                "source": "vector",
                "title": title,
                "floor": floor,
                "levels_mm": levels,
                "labels": labels,
                "log": log,
                **({"mixed_hatch_step": True} if log.get("mixed_hatch_step") else {}),
            }
            if found and "line_warning" in log:
                warnings.append(str(log["line_warning"]))
        if not found:
            skipped[str(roi)] = reason
            details = {
                "index": 0,
                "roi": roi,
                "reason": "view_skipped",
                "origin": "view",
            }
            # Чуть внутри рамки: округление не должно вынести метку из своего вида.
            shape = box(*window(page, view["bounds_norm"])).buffer(-0.01)
            found = [El(f"{roi}-review-skipped", "review", shape, details)]
        solids.append(El(str(roi), "", union_all([e.geom for e in found if e.cls in _SOLID])))
        items += [
            {
                "id": e.id,
                "class": e.cls,
                "details": e.details,
                "area_pt2": e.area_pt2,
                "polygons_pt": [poly_rings(e.geom)],
            }
            for e in found
        ]
    if all(solid.geom.is_empty for solid in solids):
        raise ValueError("no_view_masks")
    if any(a.geom.intersection(b.geom).area > 0.001 for a, b in combinations(solids, 2)):
        raise ValueError("overlapping_masks")
    counts = Counter(str(item["class"]) for item in items)
    return {
        "page": record["page"],
        "status": "ok",
        "sheet": {**record["sheet"], "mode": "vector_hatch"},
        # Масштаб, сетка и отметки — у каждого вида свои, общих у листа нет.
        "scale": None,
        "axes": None,
        "elements": items,
        "totals": {name: {"n": n} for name, n in sorted(counts.items())},
        "assumptions": [],
        "diagnostics": {
            "rotation": diag["rotation"],
            "page_size_pt": diag["page_size_pt"],
            "region_candidates": views,
            "line_views": diag.get("line_views"),
            "line_hatch": original["diagnostics"].get("line_hatch", []),
            "view_scales": scales,
            "view_profiles": profiles,
            **({"view_skipped": skipped} if skipped else {}),
            **({"line_warning": warnings[0]} if warnings else {}),
        },
    }


def build(
    page: pymupdf.Page,
    params: Params,
    base: Params,
    record: dict[str, Any],
    original: dict[str, Any],
    lines: Sequence[Line],
) -> dict[str, Any]:
    """Запись листа по видам. Обычный лист и лист с отказом остаются как были, с причиной."""
    note = record["diagnostics"].get("line_views")
    if not note or original["status"] != "no_plan" or original["elements"]:
        return original
    evidence: dict[str, object] | None = None
    reason = note.get("refused")
    if reason is None:
        try:
            return _build(page, params, base, record, original, lines)
        except Refusal as error:
            reason, evidence = str(error), error.evidence
        except (
            ArithmeticError,
            LookupError,
            RuntimeError,
            ShapelyError,
            ValueError,
        ) as error:
            reason = str(error) or type(error).__name__
    return {
        **original,
        "diagnostics": {
            **original["diagnostics"],
            "line_views": note,
            "view_fallback": str(reason)[:100],
            **({"scale_rejection": evidence} if evidence else {}),
        },
    }
