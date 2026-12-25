"""Локальные пробы отдельных отметок и совмещения фрагментов, вне поэтажной сцены."""

from __future__ import annotations

import math
import re
from collections import defaultdict
from contextlib import suppress
from itertools import combinations

from pydantic import BaseModel, ConfigDict, Field

from app.contracts.cad_monolith import MonolithPageFile, MonolithPagesFile
from app.services import cad_mask_site, cad_site_auto, cad_site_passport

_LINE_CLASSES = {"slab", "stairs", "depth_label", "shaft_review", "slab_hole", "vertical"}


class _Tag(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False, extra="forbid")
    mm: int = Field(strict=True, ge=10, le=9999)
    tops: tuple[str]
    zone: None
    lines: list[tuple[tuple[float, float], tuple[float, float]]]


def _label(page: MonolithPageFile, plan: cad_site_passport.Plan) -> tuple[str, int, int | None]:
    """Единственная основная марка. Выносная остаётся отдельной, без контура площадки."""
    slab = next(e for e in page.elements if e.element_class == "slab")
    labels = [e for e in page.elements if e.element_class == "depth_label"]
    raw = slab.details.get("tags")
    if not isinstance(raw, list) or not 1 <= len(raw) == len(labels) <= 2:
        raise ValueError("ambiguous_labels")
    tags = [_Tag.model_validate(item) for item in raw]
    for tag in tags:
        if (
            not cad_site_auto._LEVEL.fullmatch(tag.tops[0])
            or sum(
                e.details.get("mm") == tag.mm
                and e.details.get("tops") == list(tag.tops)
                and e.details.get("state") == "inside"
                for e in labels
            )
            != 1
        ):
            raise ValueError("label_mismatch")
    (main,) = [t for t in tags if not t.lines]
    if cad_site_passport._marks(main.tops[0]) != plan.marks_mm:
        raise ValueError("different_title")
    if len(tags) == 1 and not plan.floors and plan.special in (["technical"], ["roof"]):
        name = "Покрытие" if plan.special == ["roof"] else "Технический уровень"
        return name, main.mm, None
    if len(tags) != 2 or len(plan.floors) != 1 or plan.floors[0] <= 0 or plan.special:
        raise ValueError("not_an_isolated_detail")
    (local,) = [t for t in tags if t.lines]
    (segment,) = local.lines
    (other,) = cad_site_passport._marks(local.tops[0])
    label = next(e for e in labels if e.details.get("tops") == list(local.tops))
    (polygon,) = label.polygons_pt
    (ring,) = polygon
    x, y = zip(*ring, strict=True)
    if not any(
        min(x) - 12 <= u <= max(x) + 12 and min(y) - 12 <= v <= max(y) + 12 for u, v in segment
    ):
        raise ValueError("unbound_leader")
    if (
        other == plan.marks_mm[0]
        or local.mm != main.mm
        or math.dist(*segment) < 1
        or not any(e.element_class == "stairs" for e in page.elements)
    ):
        raise ValueError("ambiguous_detail")
    return f"Этаж {plan.floors[0]}", main.mm, other


def line_details(
    document: MonolithPagesFile, snapshot: str, draft: cad_site_auto.Draft
) -> dict[str, object]:
    """Отдельный просмотр без назначения номера техническому уровню и высоты вертикалям."""
    references: dict[str, cad_mask_site._Axes] = {}
    details: dict[str, list[dict[str, object]]] = defaultdict(list)
    for page in sorted(document.pages, key=lambda p: p.page):
        plan = draft.passport.plans[page.page]
        if not plan.excluded or plan.issues or len(plan.marks_mm) != 1:
            continue
        if any(e.element_class not in _LINE_CLASSES and not e.engine_part for e in page.elements):
            continue
        if re.search(r"фрагмент|секци|часть|над\s+\d", plan.title, re.I):
            continue
        try:
            local, grid, _ = cad_site_auto._line_basis(page, snapshot)
            name, thickness, extra = _label(page, plan)
            key = f"{page.page}.1"
            frames: dict[str, cad_mask_site.Projection] = {}
            view, axes, _ = cad_mask_site._view(local, key, references.get(grid), frames)
            if len(view.slabs_m) != 1:
                continue
        except ValueError:
            continue
        references.setdefault(grid, axes)
        details[grid].append(
            {
                "view": key,
                "label": name,
                "top_mm": plan.marks_mm[0],
                "thickness_mm": thickness,
                "held_mark_mm": extra,
                "geometry": view.model_dump(),
                "frame": {
                    "size_pt": frames[key].size_pt,
                    "offset_mm": frames[key].offset_mm,
                    "mm_per_pt": frames[key].mm_per_pt,
                    "rotation": local.diagnostics.rotation,
                },
            }
        )
    zones = []
    for page in document.pages:
        plan = draft.passport.plans[page.page]
        if (
            not plan.excluded
            or plan.issues
            or not plan.marks_mm
            or not any(
                e.element_class in {"zone", "unresolved_zone", "review", "foundation"}
                for e in page.elements
            )
        ):
            continue
        try:
            local, grid, k = cad_site_auto._line_frame(page, snapshot)
            cad_mask_site._anchors(local, 1, k)
        except ValueError:
            continue
        series: list[tuple[int, int]] = []
        labels = [e for e in page.elements if e.element_class == "depth_label"]
        if (
            len(labels) == 1
            and not plan.special
            and all(
                e.element_class in _LINE_CLASSES
                or e.engine_part
                or (e.element_class == "review" and e.details.get("reason") == "small_component")
                for e in page.elements
            )
        ):
            with suppress(ValueError):
                series = cad_site_auto._levels(plan.title, labels[0].details.get("tops"))
        zones.append(
            {
                "page": page.page,
                "grid": grid,
                "marks": plan.marks_mm,
                "series": series,
                "rotation": page.diagnostics.rotation,
                "size_pt": page.diagnostics.page_size_pt,
                "mm_per_pt": k,
            }
        )
    return {"accepted": False, "grids": details, "zone_candidates": zones}


def _span(coords: dict[str, float], first: str, last: str, k: float) -> dict[str, float]:
    """Брать только диапазон из заголовка, включая обе граничные оси."""
    if first not in coords or last not in coords:
        raise ValueError("missing_boundary")
    lo, hi = sorted((coords[first], coords[last]))
    selected = {name: x * k for name, x in coords.items() if lo <= x <= hi}
    if len(set(selected.values())) < 3 or len(selected) != len(set(selected.values())):
        raise ValueError("insufficient_axes")
    return selected


def _fragment(page: MonolithPageFile, plan: cad_site_passport.Plan) -> cad_mask_site._Axes:
    entry, axes, scale = plan.schedule, page.axes, page.scale
    if (
        not entry
        or plan.issues
        or " ".join(entry.quote.split()).casefold() != plan.title.casefold()
    ):
        raise ValueError("schedule_conflict")
    match = re.search(r"в осях ([А-Я])[-–—]([А-Я]) и (\d+)[-–—](\d+)\.", plan.title)
    if (
        not match
        or not axes
        or axes.rotation_deg
        or page.diagnostics.rotation
        or not scale
        or not scale.confirmed
        or scale.source != "axis_grid"
        or scale.engine_status != "dimension_checks_passed"
        or not scale.mm_per_pt
        or not 0 < scale.mm_per_pt <= 500
    ):
        raise ValueError("missing_grid")
    xs = _span(axes.x_pt, match[3], match[4], scale.mm_per_pt)
    ys = _span(axes.y_pt, match[1], match[2], -scale.mm_per_pt)
    return (
        {(entry.code, n): x for n, x in xs.items()},
        {(entry.code, n): y for n, y in ys.items()},
    )


def fragment_details(
    document: MonolithPagesFile, passport: cad_site_passport.Passport
) -> list[dict[str, object]]:
    pages = {p.page: p for p in document.pages}
    result = []
    for group in cad_site_auto.fragment_sets(document):
        row: dict[str, object] = {"pages": group, "accepted": False}
        result.append(row)
        try:
            axes = [_fragment(pages[n], passport.plans[n]) for n in group]
            for a, b in combinations(axes, 2):
                if a[0].keys() != b[0].keys() or a[1].keys() != b[1].keys():
                    raise ValueError("different_axes")
                cad_mask_site._align(a, b)
            offsets = [cad_mask_site._align(a, axes[0]) for a in axes]
        except ValueError as exc:
            row["held"] = str(exc)
            continue
        row["axis_counts"] = [len(direction) for direction in axes[0]]
        row["tops_mm"] = [passport.plans[n].marks_mm[0] for n in group]
        row["bounds_mm"] = [
            [min(direction.values()), max(direction.values())] for direction in axes[0]
        ]
        row["transforms"] = [
            {"page": n, "offset_mm": (dx, dy), "residual_mm": residual}
            for n, (dx, dy, residual) in zip(group, offsets, strict=True)
        ]
    return result
