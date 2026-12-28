"""Обзор по общим осям. Задание высот из разрезов служит только для визуализации."""

from __future__ import annotations

import asyncio
import hashlib
import math
import statistics
from contextlib import suppress
from dataclasses import dataclass
from itertools import pairwise
from typing import TYPE_CHECKING, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.contracts.cad_monolith import (
    MonolithPageFile,
    MonolithPagesFile,
    MonolithScaleMeta,
    MonolithSectionFile,
)
from app.contracts.cad_slab_preview import (
    CadBaseSlabRead,
    CadMaskSiteRead,
    CadMaskSourceRead,
    CadMaskVerticalRead,
    CadSiteLevelRead,
    CadSiteViewRead,
    CadSlabFloorRead,
    CadSlabPreviewRead,
)
from app.models import DocumentRevision, Job, Project
from app.services import cad, cad_monolith, cad_slab_preview
from app.storage.base import ObjectNotFoundError, ObjectStorage

if TYPE_CHECKING:
    from app.services.cad_volume_assembly import Volume

VERTICAL_CLASSES = frozenset({"column", "pillar", "wall", "core_candidate", "vertical"})
_SLABS = frozenset({"slab", "foundation"})
_MAX_RESIDUAL_MM = 25.0
_Axes = tuple[dict[tuple[str, str], float], dict[tuple[str, str], float]]


@dataclass(frozen=True)
class Projection:
    """Переход из визуальных пунктов PDF в общие мм, до центрирования сцены."""

    size_pt: tuple[float, float]
    mm_per_pt: float
    offset_mm: tuple[float, float]
    common_axes: tuple[int, int] | None = None
    residual_mm: float | None = None
    section: MonolithSectionFile | None = None
    pdf_turn: int = 0  # Из базиса сетки обратно в видимую рамку PDF.


@dataclass(frozen=True)
class PlanCheck:
    """Диагностика, в том числе для исключённых видов. Не даёт привязки масок."""

    grid: str
    axes: _Axes | None
    warnings: list[str]
    thickness_mm: list[int]
    tops: dict[int, int]


def _confirmed(local: MonolithScaleMeta) -> bool:
    return local.confirmed and (
        local.source == "axis_grid"
        or (local.source == "dimension_chains" and local.engine_status == "dimension_checks_passed")
    )


def collect_plans(
    document: MonolithPagesFile,
    plans: dict[str, PlanCheck],
    slabs: cad_slab_preview.SlabInputs | None = None,
) -> None:
    for page in document.pages:
        diag = page.diagnostics
        for region in diag.region_candidates:
            if len(region.building_axes) != 1:
                continue
            grid = next(iter(region.building_axes))
            key = f"{page.page}.{region.roi}"
            scale = None
            thickness: list[int] = []
            tops: dict[int, int] = {}
            if slabs:
                view = slabs.views.get(key)
                if not view or view.grid != grid or view.grid_count != 1:
                    continue
                scale = view.mm_per_pt if view.scale_ok else None
                thickness = view.thickness_mm
                tops = {
                    r.floor: r.top_mm for r in view.floors if r.checked and r.top_mm is not None
                }
            else:
                local = diag.view_scales.get(f"{region.roi}.{grid}")
                if local and _confirmed(local):
                    scale = local.mm_per_pt
                proof = diag.plan_evidence
                if proof and proof.roi == region.roi:
                    thickness = proof.thickness_mm
                    if not proof.conflict and proof.source in ("plan", "table"):
                        tops = {int(k): v for k, v in proof.tops_mm.items()}
            axes = None
            if (
                scale
                and 0 < scale <= 100000
                and not diag.view_fallback
                and len(diag.page_size_pt) == 2
            ):
                # Неудачная привязка не мешает показать причину исключения.
                with suppress(ValueError):
                    axes = _anchors(page, region.roi, scale)
            plans[key] = PlanCheck(grid, axes, region.marker_warnings, sorted(set(thickness)), tops)


def compare_plan_axes(plan: PlanCheck, neighbor: PlanCheck) -> tuple[tuple[int, int], float] | None:
    a, b = plan.axes, neighbor.axes
    if plan.grid != neighbor.grid or not a or not b:
        return None
    try:
        _, _, residual = _align(a, b)
    except ValueError:
        return None
    return (len(a[0].keys() & b[0]), len(a[1].keys() & b[1])), residual


class SiteLayout(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    version: Literal["mask_site.v1"]
    pdf: cad_slab_preview.Digest
    masks: cad_slab_preview.Digest
    reference: cad_slab_preview.ViewKey
    levels: list[CadSiteLevelRead] = Field(min_length=1, max_length=500)


def visual(x: float, y: float, width: float, height: float, rotation: int) -> tuple[float, float]:
    if rotation == 90:
        return width - y, x
    if rotation == 180:
        return width - x, height - y
    if rotation == 270:
        return y, height - x
    return x, y


def projection_page(page: MonolithPageFile) -> MonolithPageFile:
    """Поворот осей линейного вида независим от /Rotate; меняем лишь базис проекции."""
    diag = page.diagnostics
    axes = page.axes
    if page.sheet.mode != "vector_hatch" or not axes or diag.rotation == axes.rotation_deg:
        return page
    if (
        len(diag.region_candidates) != 1
        or diag.region_candidates[0].axes != axes
        or list(diag.region_candidates[0].building_axes.values()) != [axes]
        or axes.rotation_deg not in (0, 90)
        or diag.rotation not in (0, 90)
        or len(diag.page_size_pt) != 2
    ):
        return page
    local = diag.model_copy(
        update={"rotation": axes.rotation_deg, "page_size_pt": diag.page_size_pt[::-1]}
    )
    return page.model_copy(update={"diagnostics": local})


def _anchors(page: MonolithPageFile, roi: int, scale: float) -> _Axes:
    page = projection_page(page)
    diag = page.diagnostics
    width, _ = diag.page_size_pt
    (region,) = (r for r in diag.region_candidates if r.roi == roi)
    held = {s.split(":")[0] for s in region.marker_warnings}
    confirmed = set(region.line_confirmed_marks) - held
    axes: _Axes = ({}, {})
    for grid, marks in region.building_axes.items():
        if marks.rotation_deg != diag.rotation or diag.rotation not in (0, 90):
            raise ValueError("Разные направления осей")
        # Центры осей уже в координатах вида; поворот полигонов к ним не применяется.
        for name, x in marks.x_pt.items():
            if name in confirmed:
                axes[0][grid, name] = (width - x if diag.rotation == 90 else x) * scale
        for name, y in marks.y_pt.items():
            if name in confirmed:
                axes[1][grid, name] = -y * scale
        if any(sum(k[0] == grid for k in group) < 3 for group in axes):
            raise ValueError("Недостаточно подтверждений сетки корпуса")
    return axes


def _align(local: _Axes, reference: _Axes) -> tuple[float, float, float]:
    offsets = []
    residual = 0.0
    for src, dst in zip(local, reference, strict=True):
        common = src.keys() & dst.keys()
        for grid in {k[0] for k in src}:
            keys = [k for k in common if k[0] == grid]
            if len({src[k] for k in keys}) < 3 or len({dst[k] for k in keys}) < 3:
                raise ValueError("Мало общих осей")
        if not common:
            raise ValueError("Нет общих осей")
        deltas = [dst[k] - src[k] for k in common]
        shift = statistics.median(deltas)
        residual = max(residual, max(abs(delta - shift) for delta in deltas))
        offsets.append(shift)
    if residual > _MAX_RESIDUAL_MM:
        raise ValueError("Не согласованы общие оси")
    return offsets[0], offsets[1], residual


def _view(
    page: MonolithPageFile,
    key: str,
    reference: _Axes | None,
    projections: dict[str, Projection] | None = None,
    section: MonolithSectionFile | None = None,
    *,
    observed: dict[str, _Axes] | None = None,
) -> tuple[CadSiteViewRead, _Axes, list[CadMaskVerticalRead]]:
    pdf_rotation = page.diagnostics.rotation
    page = projection_page(page)
    roi = int(key.split(".")[1])
    diag = page.diagnostics
    (region,) = (r for r in diag.region_candidates if r.roi == roi)
    width, height = diag.page_size_pt
    if not region.building_axes or min(width, height) <= 0 or diag.view_fallback:
        raise ValueError("Нет проверенной сетки вида")
    elements = [
        e
        for e in page.elements
        if e.element_class in VERTICAL_CLASSES | _SLABS
        and e.details.get("view", f"{page.page}.{e.details.get('roi')}") == key
    ]
    if not elements:
        raise ValueError("Нет элементов вида")
    scales = {}
    for grid in sorted(region.building_axes):
        local = diag.view_scales.get(f"{roi}.{grid}")
        if local is not None:
            if not _confirmed(local):
                raise ValueError("Масштаб сетки не подтверждён")
            value = local.mm_per_pt
        else:
            # В доверенном срезе масштабы хранятся на элементах, по каждой сетке.
            evidence = elements[0].details.get("scales")
            if not isinstance(evidence, dict) or any(
                e.details.get("scales") != evidence for e in elements
            ):
                raise ValueError("Разные масштабы элементов")
            value = evidence.get(grid)
        if (
            not isinstance(value, (int, float))
            or isinstance(value, bool)
            or not 0 < value <= 100000
        ):
            raise ValueError("Нет масштаба")
        scales[grid] = value
    scale = next(iter(scales.values()))
    if max(scales.values()) / min(scales.values()) > 1.001:
        raise ValueError("Масштабы корпусов не согласованы")
    axes = _anchors(page, roi, scale)
    if observed is not None:
        observed[key] = axes
    dx, dy, residual = _align(axes, reference or axes)
    if projections is not None:
        projections[key] = Projection(
            (width, height),
            scale,
            (dx, dy),
            (len(axes[0].keys() & reference[0]), len(axes[1].keys() & reference[1]))
            if reference
            else None,
            residual if reference else None,
            section,
            pdf_rotation - diag.rotation,
        )
    view = CadSiteViewRead(slabs_m=[], verticals_m=[], residual_mm=residual)
    verticals = []
    for element in elements:
        # Вне сетки корпус и этаж вида не подтверждены: в сборку не берём до решения человека.
        if element.element_class not in _SLABS and element.outside_grid:
            continue
        parts: list[cad_slab_preview.Part] = []
        for poly in element.polygons_pt:
            if not poly:
                raise ValueError("Нет внешнего кольца")
            part = []
            for ring in poly:
                if len(ring) < 4 or ring[0] != ring[-1]:
                    raise ValueError("Контур не замкнут")
                points = []
                for x, y in ring:
                    u, v = visual(x, y, width, height, diag.rotation)
                    if not (0 <= u <= width and 0 <= v <= height):
                        raise ValueError("Контур выходит за лист")
                    points.append(((u * scale + dx) / 1000, (dy - v * scale) / 1000))
                part.append(points)
            parts.append(part)
        if element.element_class in _SLABS:
            view.slabs_m.extend(parts)
        else:
            view.verticals_m.extend(parts)
            kind = element.element_class
            if kind == "vertical":
                suggested = diag.vertical_classes.get(element.id, {}).get("kind")
                if isinstance(suggested, str) and suggested in VERTICAL_CLASSES:
                    kind = suggested
                elif suggested == "perimeter_review":
                    continue
            verticals.append(CadMaskVerticalRead(id=element.id, kind=kind, polygons_m=parts))
    return view, axes, verticals


def assemble(
    layout: SiteLayout,
    document: MonolithPagesFile,
    revision_id: UUID,
    job_id: UUID,
    projections: dict[str, Projection] | None = None,
) -> CadMaskSiteRead:
    pages = {p.page: p for p in document.pages}
    if len(pages) != len(document.pages):
        raise ValueError("Повтор листа")
    views: dict[str, CadSiteViewRead] = {}
    seen: set[tuple[str, int]] = set()
    reference = None
    for key in [
        layout.reference,
        *(k for r in layout.levels for k in (r.slab_view, r.vertical_view) if k),
    ]:
        if key in views:
            continue
        page = pages.get(int(key.split(".")[0]))
        if not page:
            raise ValueError("Вид из другого тома")
        view, axes, _ = _view(page, key, reference, projections)
        if reference is None:
            reference = axes
        views[key] = view
    for row in layout.levels:
        for view_key in (row.slab_view, row.vertical_view):
            if view_key and row.grid:
                number, roi = map(int, view_key.split("."))
                regions = pages[number].diagnostics.region_candidates
                if not any(r.roi == roi and row.grid in r.building_axes for r in regions):
                    raise ValueError("Несовпадение корпуса")
        if not views[row.slab_view].slabs_m or (row.slab_view, row.top_mm) in seen:
            raise ValueError("Повтор или отсутствие плиты")
        seen.add((row.slab_view, row.top_mm))
        if row.vertical_view and not views[row.vertical_view].verticals_m:
            raise ValueError("Нет стен и колонн")
        if row.vertical_top_mm is not None and (
            not row.vertical_view or row.vertical_top_mm <= row.top_mm
        ):
            raise ValueError("Неверная высота стен и колонн")
        if row.zone == "tower" and not row.grid:
            raise ValueError("Нет корпуса")
    return CadMaskSiteRead(
        revision_id=revision_id,
        job_id=job_id,
        masks_sha256=layout.masks,
        reference=layout.reference,
        levels=layout.levels,
        views=views,
        accepted=False,
    )


def layout_key(project: Project, revision_id: UUID, job_id: UUID) -> str:
    prefix = f"workspaces/{project.workspace_id}/projects/{project.id}/cad_building3d/site"
    return f"{prefix}/{revision_id}/{job_id}.json"


def automatic_floors(
    raw: bytes,
    revision: DocumentRevision,
    source: CadMaskSourceRead,
    projections: dict[str, Projection] | None = None,
    plans: dict[str, PlanCheck] | None = None,
    volumes: list[Volume] | None = None,
) -> CadSlabPreviewRead | None:
    """Поэтажный просмотр одной публикации. У каждого корпуса своя опорная сетка."""
    from app.services.cad_monolith_estimates import plan_rows

    if source.revision_id != revision.id or hashlib.sha256(raw).hexdigest() != source.sha256:
        raise ValueError("Другой комплект масок")
    document = MonolithPagesFile.model_validate_json(raw)
    pages = {p.page: p for p in document.pages}
    if len(pages) != len(document.pages) or sorted(pages) != [s.page_index for s in source.sheets]:
        raise ValueError("Изменился состав листов")
    models = {s.page_index for s in source.sheets if s.has_mask_3d and s.has_masks}
    if plans is not None:
        collect_plans(document, plans)
    rows, skipped, _ = plan_rows(document, models)
    preview = project_floors(document, revision, source.sha256, rows, skipped, projections)
    if volumes is not None:
        from app.services import cad_site_auto
        from app.services.cad_volume_assembly import Volume

        with suppress(ValueError):
            draft = cad_site_auto.build(document, revision.id, source.job_id, source.sha256)
            volumes.append(Volume(source.job_id, preview, pages, draft))
    return preview


def project_floors(
    document: MonolithPagesFile,
    revision: DocumentRevision,
    digest: str,
    rows: list[CadBaseSlabRead],
    skipped: dict[str, str],
    projections: dict[str, Projection] | None = None,
) -> CadSlabPreviewRead | None:
    from app.services import cad_site_axes, cad_site_passport, cad_stairs

    pages = {p.page: p for p in document.pages}
    excluded = {key: [reason] for key, reason in skipped.items()}
    passport = cad_site_passport.collect(document, revision.id, digest, ())
    references: dict[str, _Axes] = {}
    frames = projections if projections is not None else {}
    grids: dict[str, dict[str, _Axes]] = {}
    shapes: dict[str, list[cad_slab_preview.Part]] = {}
    verticals: dict[str, list[CadMaskVerticalRead]] = {}
    floors: list[CadSlabFloorRead] = []
    for row in sorted(rows, key=lambda r: (r.grid or "", r.floor or 0)):
        if not row.grid or not row.floor or not row.level_source:
            excluded[row.view] = ["Нет привязки к этажу и корпусу"]
            continue
        if row.view in excluded:
            continue
        if issues := passport.plans[row.page].issues:
            excluded[row.view] = list(issues)
            continue
        if row.view not in shapes:
            page = pages[row.page]
            try:
                view, axes, items = _view(
                    page,
                    row.view,
                    references.get(row.grid),
                    frames,
                    document.sections.get(row.grid),
                )
                (part,) = view.slabs_m
                net = cad_slab_preview._area(part[0]) - math.fsum(
                    cad_slab_preview._area(ring) for ring in part[1:]
                )
                if abs(net - row.area_m2) > 1e-5 or len(part) - 1 != row.holes:
                    raise ValueError("Проверьте площадь проекции")
            except ValueError:
                excluded[row.view] = ["Не удалось совместить вид по осям и проверить проекцию"]
                continue
            references.setdefault(row.grid, axes)
            grids.setdefault(row.grid, {})[row.view] = axes
            shapes[row.view] = view.slabs_m
            verticals[row.view] = items
        floors.append(
            CadSlabFloorRead(
                grid=row.grid,
                floor=row.floor,
                view=row.view,
                section_page=row.section_page,
                level_source=row.level_source,
                top_mm=row.top_mm,
                thickness_mm=row.thickness_mm,
                area_m2=row.area_m2,
                volume_m3=row.volume_m3,
                holes=row.holes,
                vertical_top_mm=None,
            )
        )
    # После проекции один из опорных планов разреза мог выпасть.
    anchors = {(f.grid, f.floor) for f in floors if f.level_source in ("plan", "table")}
    for floor in floors:
        if floor.level_source != "section":
            continue
        ev = pages[int(floor.view.split(".")[0])].diagnostics.plan_evidence
        if (
            not ev
            or not ev.section
            or any((floor.grid, n) not in anchors for n in ev.section.anchor_floors)
        ):
            excluded[floor.view] = ["Утрачена опора разреза"]
            shapes.pop(floor.view, None)
            verticals.pop(floor.view, None)
    floors = [f for f in floors if f.view not in excluded]
    if not floors:
        return None
    preview = cad_slab_preview.floor_preview(
        revision, digest, digest, floors, shapes, verticals, excluded
    )
    for lo, hi in pairwise(preview.floors):
        if lo.vertical_top_mm is None:
            continue
        if not verticals[lo.view] or passport.intermediate(lo.grid, lo.top_mm, hi.top_mm):
            lo.vertical_top_mm = None
            continue
        if lo.view == hi.view:
            continue
        # Обе сетки могли по отдельности пройти относительно опоры, но не друг друга.
        grid_axes = grids[lo.grid]
        keys = (next(iter(grid_axes)), lo.view, hi.view)
        network = cad_site_axes.audit(
            lo.grid,
            {key: grid_axes[key] for key in keys},
            {key: frames[key].offset_mm for key in keys},
        )
        if not network.allows(lo.view, hi.view):
            lo.vertical_top_mm = None
    cad_stairs.project(preview, pages, frames)
    return preview


async def auto_artifact(storage: ObjectStorage, job: Job, revision_id: UUID, digest: str) -> bytes:
    name = cad_monolith.MONOLITH_PAGES_JSON
    artifact = cad.find_artifact(job, name)
    key = cad.artifact_storage_key(revision_id, job.id, job.attempt, name)
    if (
        job.payload.get("revision_id") != str(revision_id)
        or job.payload.get("stage_mode") != "auto_masks"
        or not artifact
        or artifact.get("key") != key
        or artifact.get("sha256") != digest
    ):
        raise ValueError("Нет масок задания")
    return await cad_monolith._read_storage_bytes(storage, key)


async def read_site(
    storage: ObjectStorage,
    project: Project,
    revision: DocumentRevision,
    job: Job,
    digest: str,
    snapshot: bytes | None,
) -> CadMaskSiteRead | None:
    try:
        raw = await cad_slab_preview._bytes(
            storage, layout_key(project, revision.id, job.id), 256 * 1024
        )
    except ObjectNotFoundError:
        return None
    layout = SiteLayout.model_validate_json(raw)
    if layout.pdf != revision.source_sha256 or layout.masks != digest:
        raise ValueError("Схема от другого задания")
    if snapshot is None:
        snapshot = await auto_artifact(storage, job, revision.id, digest)

    def build(data: bytes) -> CadMaskSiteRead:
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError("Повреждён комплект масок")
        if job.payload.get("stage_mode") == "mask_snapshot":
            from app.services.cad_mask_import import MaskSet

            document = MaskSet.model_validate_json(data).document
        else:
            document = MonolithPagesFile.model_validate_json(data)
        return assemble(layout, document, revision.id, job.id)

    from app.services import cad_site_trial

    site = await asyncio.to_thread(build, snapshot)
    with suppress(ValueError, ObjectNotFoundError):
        site.trial = await cad_site_trial.read(storage, project, site, layout)
    return site
