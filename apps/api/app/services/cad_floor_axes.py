"""Проверка спорных марок и проба пропущенного этажа в памяти, без публикации."""

import hashlib
import json
import math
from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_floor_check import CadFloorCheckRead, CadFloorGapRead
from app.contracts.cad_monolith import MonolithPageFile
from app.contracts.cad_slab_preview import CadMaskVerticalRead, CadSlabFloorRead, CadSlabPreviewRead
from app.models import DocumentRevision
from app.services import (
    cad_floor_check,
    cad_floor_openings,
    cad_floor_text,
    cad_mask_site,
    cad_slab_preview,
)
from app.services.cad_mask_site import PlanCheck, Projection

type _Point = Annotated[float, Field(ge=0, le=1e8, allow_inf_nan=False)]
type Centers = dict[str, Annotated[list[tuple[_Point, _Point, _Point]], Field(max_length=256)]]


class AxisChoice(BaseModel):
    name: str
    centers_norm: list[tuple[float, float]]
    selected: int
    # Невязки по каждому опорному виду для всех вхождений в порядке centers_norm.
    errors_mm: dict[str, list[float]]


def _reference(plan: PlanCheck, frame: Projection) -> cad_mask_site._Axes:
    if not plan.axes or plan.warnings:
        raise ValueError("Нет бесспорной сетки соседа")
    dx, dy = frame.offset_mm
    return (
        {k: v + dx for k, v in plan.axes[0].items()},
        {k: v + dy for k, v in plan.axes[1].items()},
    )


def resolve(
    page: MonolithPageFile,
    roi: int,
    frame: Projection,
    centers: Centers,
    references: dict[str, cad_mask_site._Axes],
) -> list[AxisChoice]:
    """Выбранная по соседям марка должна лежать на подтверждённой линии в ряду вида."""
    (region,) = (r for r in page.diagnostics.region_candidates if r.roi == roi)
    ((grid, axes),) = region.building_axes.items()
    held = {s.partition(":")[0] for s in region.marker_warnings}
    if not held or not references or not held.issubset(region.line_confirmed_marks):
        raise ValueError("Нет проверяемого повтора марки")
    w, h = frame.size_pt
    scale = frame.mm_per_pt
    x0, y0, x1, y1 = region.bounds_norm
    local = cad_mask_site._anchors(page, roi, scale)
    limit = cad_mask_site._MAX_RESIDUAL_MM
    shifts = {k: cad_mask_site._align(local, ref) for k, ref in references.items()}
    if any(
        abs(local[i][key] + frame.offset_mm[i] - ref[i][key]) > limit
        for ref in references.values()
        for i in (0, 1)
        for key in local[i].keys() & ref[i].keys()
    ):
        raise ValueError("Соседи дают разные положения вида")

    def inside(x: float, y: float, radius: float) -> bool:
        return (
            radius > 0
            and x0 * w <= x - radius < x + radius <= x1 * w
            and y0 * h <= y - radius < y + radius <= y1 * h
        )

    choices = []
    for name in sorted(held):
        rings = centers.get(name, [])
        if (
            len(rings) < 2
            or any(not (0 <= x <= w and 0 <= y <= h and radius > 0) for x, y, radius in rings)
            or (name in axes.x_pt) == (name in axes.y_pt)
        ):
            raise ValueError(f"{name}: нет однозначного направления или дублей")
        dim = 0 if name in axes.x_pt else 1
        sign = 1 if dim == 0 else -1
        key = grid, name
        if any(key not in ref[dim] for ref in references.values()):
            raise ValueError(f"{name}: ось отсутствует у соседа")
        errors = {
            view: [abs(sign * b[dim] * scale + shifts[view][dim] - ref[dim][key]) for b in rings]
            for view, ref in references.items()
        }
        # Каждый сосед должен выбрать ровно один и тот же центр, без голосования.
        matches = [[i for i, err in enumerate(row) if err <= limit] for row in errors.values()]
        if len(matches[0]) != 1 or any(m != matches[0] for m in matches):
            raise ValueError(f"{name}: нет единственного совпадения с соседями")
        idx = matches[0][0]
        selected = rings[idx]
        if any(
            abs(sign * selected[dim] * scale + frame.offset_mm[dim] - ref[dim][key]) > limit
            for ref in references.values()
        ):
            raise ValueError(f"{name}: расхождение в общей системе корпуса")
        line = axes.y_pt[name] if dim else axes.x_pt[name]
        if dim == 0 and axes.rotation_deg == 90:
            line = w - line
        if not inside(*selected) or abs(selected[dim] - line) * scale > limit:
            raise ValueError(f"{name}: центр вне вида или не на подтверждённой линии")
        if not any(
            inside(*other)
            and abs(sign * other[dim] * scale - position) <= limit
            and abs(other[1 - dim] - selected[1 - dim]) * scale <= limit
            for (_, label), position in local[dim].items()
            for other in centers.get(label, [])
        ):
            raise ValueError(f"{name}: нет опорной марки в том же ряду")
        choices.append(
            AxisChoice(
                name=name,
                selected=idx,
                centers_norm=[(x / w, y / h) for x, y, _ in rings],
                errors_mm=errors,
            )
        )
    return choices


@dataclass(frozen=True)
class Trial:
    choices: list[AxisChoice]
    checks: list[CadFloorCheckRead]
    openings: cad_floor_openings.Result
    part: cad_slab_preview.Part
    items: list[CadMaskVerticalRead]


async def trial(
    session: AsyncSession,
    revision: DocumentRevision,
    data: CadSlabPreviewRead,
    frames: dict[str, Projection],
    plans: dict[str, PlanCheck],
    page: MonolithPageFile,
    gap: CadFloorGapRead,
    grid: str,
    centers: Centers,
    slabs: cad_slab_preview.SlabInputs | None,
    openings: cad_floor_openings.Evidence,
) -> Trial:
    from app.services.cad_monolith_estimates import _grid_plan

    (key,) = (k for k, p in plans.items() if k.startswith(f"{page.page}.") and p.grid == grid)
    if (
        revision.id != data.revision_id
        or revision.source_sha256 != data.source_sha256
        or gap.plan_page != page.page
        or key in data.shapes_m
        or gap.plan_top_mm is None
        or len(gap.thickness_mm) != 1
        or not plans[key].axes
        or plans[key].tops != {gap.floor: gap.plan_top_mm}
        or plans[key].thickness_mm != gap.thickness_mm
    ):
        raise ValueError("Нет однозначной привязки исключённой плиты")
    neighbors = [r for r in data.floors if r.grid == grid and abs(r.floor - gap.floor) == 1]
    if (
        not neighbors
        or len({r.view for r in neighbors}) != len(neighbors)
        or any(r.view not in plans or r.view not in frames for r in neighbors)
    ):
        raise ValueError("Нет независимых соседних видов")
    refs = {r.view: _reference(plans[r.view], frames[r.view]) for r in neighbors}
    section = frames[neighbors[0].view].section
    if (
        not section
        or any(frames[r.view].section != section for r in neighbors)
        or len(section.labels.get(gap.plan_top_mm, [])) != 2
        or (len(refs) == 2 and gap.section_top_mm != gap.plan_top_mm)
    ):
        raise ValueError("Нет парного подтверждения отметки разрезом")
    level_source = None
    if slabs:
        source = slabs.views[key]
        if (
            source.axes_ok
            or len(source.reasons()) != 1
            or len(source.floors) != 1
            or source.section != section.page
        ):
            raise ValueError("Есть другие замечания к срезу")
        control = source.control_m2
    else:
        _, review, _ = _grid_plan(page)
        if len(review) != 1 or review[0].view != key:
            raise ValueError("Плита не прошла проверку плана")
        control = review[0].area_m2
        level_source = review[0].level_source
    # _view исключает все спорные марки до расчёта переноса. Соседи уже
    # приведены к системе корпуса; публиковавшиеся этажи не сдвигаются.
    projections = frames.copy()
    view, _, items = cad_mask_site._view(page, key, next(iter(refs.values())), projections, section)
    frame = projections[key]
    choices = resolve(page, int(key.split(".")[1]), frame, centers, refs)
    (part,) = view.slabs_m
    area = cad_slab_preview._area(part[0]) - math.fsum(cad_slab_preview._area(h) for h in part[1:])
    if area <= 0 or abs(area - control) > 1e-5 or not items:
        raise ValueError("Не подтверждено положение плиты или нет стен и колонн")
    row = CadSlabFloorRead(
        grid=grid,
        floor=gap.floor,
        view=key,
        section_page=section.page if slabs else None,
        level_source=level_source,
        top_mm=gap.plan_top_mm,
        thickness_mm=gap.thickness_mm[0],
        area_m2=area,
        volume_m3=area * gap.thickness_mm[0] / 1000,
        holes=len(part) - 1,
        vertical_top_mm=None,
    )
    evidence = await cad_floor_text.read(session, data.revision_id, row, None)
    if any(e.status == "conflict" for e in evidence) or not {"title", "slab_note"} <= {
        e.kind for e in evidence if e.status == "match"
    }:
        raise ValueError("Штамп и записка не подтверждают план")
    candidate = cad_slab_preview.floor_preview(
        revision,
        data.snapshot_sha256,
        data.inputs_sha256,
        [r.model_copy() for r in data.floors] + [row],
        {**data.shapes_m, key: view.slabs_m},
        {**data.verticals_m, key: items},
        {k: v for k, v in data.excluded.items() if k not in (str(page.page), key)},
    )
    checks = []
    for r in neighbors:
        direction: Literal[-1, 1] = -1 if r.floor < gap.floor else 1
        check = await cad_floor_check.check(
            session, candidate, projections, grid, gap.floor, direction
        )
        if not check.section or check.section.status not in ("paired", "source"):
            raise ValueError("Разрез не подтвердил пробный этаж")
        alignment = next((a for a in gap.axes if a.view == r.view), None)
        if not alignment:
            raise ValueError("Не все смежные виды сопоставлены")
        check.common_axes = alignment.common_axes
        check.residual_mm = alignment.residual_mm
        check.evidence = evidence
        checks.append(check)
    result, corrected = await cad_floor_openings.refine(
        session, candidate, projections, checks, openings, page.diagnostics.rotation
    )
    return Trial(choices, checks, result, corrected, items)


def combine(
    revision: DocumentRevision, data: CadSlabPreviewRead, trials: list[Trial]
) -> CadSlabPreviewRead:
    """Каждый пропуск проверен относительно исходных опор, не другой пробы."""
    levels = [r.model_copy() for r in data.floors]
    shapes, verticals, excluded = (
        data.shapes_m.copy(),
        data.verticals_m.copy(),
        data.excluded.copy(),
    )
    digest = hashlib.sha256(f"gap-preview.v2:{data.inputs_sha256}".encode())
    added: set[tuple[str, int]] = set()
    for trial_result in sorted(trials, key=lambda t: t.checks[0].current.view):
        check = trial_result.checks[0]
        row = check.current.model_copy()
        if (
            check.inputs_sha256 != data.inputs_sha256
            or check.revision_id != data.revision_id
            or row.view in shapes
            or any((row.grid, row.floor + step) in added for step in (-1, 0, 1))
        ):
            raise ValueError("Повтор, соседние пробы или разные публикации")
        added.add((row.grid, row.floor))
        row.area_m2 += trial_result.openings.delta_m2
        row.volume_m3 = row.area_m2 * row.thickness_mm / 1000
        levels.append(row)
        shapes[row.view] = [trial_result.part]
        verticals[row.view] = trial_result.items
        excluded.pop(row.view, None)
        excluded.pop(row.view.split(".")[0], None)
        for comparison in trial_result.checks:
            digest.update(comparison.model_dump_json(exclude={"layers"}).encode())
        for choice in trial_result.choices:
            digest.update(choice.model_dump_json().encode())
        digest.update(json.dumps(trial_result.part, allow_nan=False).encode())
        digest.update(trial_result.openings.model_dump_json().encode())
    return cad_slab_preview.floor_preview(
        revision, data.snapshot_sha256, digest.hexdigest(), levels, shapes, verticals, excluded
    )
