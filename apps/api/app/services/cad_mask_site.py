"""Обзор по общим осям. Задание высот из разрезов служит только для визуализации."""

from __future__ import annotations

import asyncio
import hashlib
import statistics
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.contracts.cad_monolith import MonolithPageFile, MonolithPagesFile
from app.contracts.cad_slab_preview import CadMaskSiteRead, CadSiteLevelRead, CadSiteViewRead
from app.models import DocumentRevision, Job, Project
from app.services import cad, cad_monolith, cad_slab_preview
from app.storage.base import ObjectNotFoundError, ObjectStorage

VERTICAL_CLASSES = frozenset({"column", "pillar", "wall", "core_candidate", "vertical"})
_SLABS = frozenset({"slab", "foundation"})
_MAX_RESIDUAL_MM = 25.0
_Axes = tuple[dict[tuple[str, str], float], dict[tuple[str, str], float]]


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


def _anchors(page: MonolithPageFile, roi: int, scale: float) -> _Axes:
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
    page: MonolithPageFile, key: str, reference: _Axes | None
) -> tuple[CadSiteViewRead, _Axes]:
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
            chains_ok = (
                local.source == "dimension_chains"
                and local.engine_status == "dimension_checks_passed"
            )
            if not local.confirmed or not (local.source == "axis_grid" or chains_ok):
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
    dx, dy, residual = _align(axes, reference or axes)
    view = CadSiteViewRead(slabs_m=[], verticals_m=[], residual_mm=residual)
    for element in elements:
        target = view.slabs_m if element.element_class in _SLABS else view.verticals_m
        for poly in element.polygons_pt:
            if not poly:
                raise ValueError("Нет внешнего кольца")
            part = []
            for ring in poly:
                if len(ring) < 4 or ring[0] != ring[-1]:
                    raise ValueError("Разомкнутая маска")
                points = []
                for x, y in ring:
                    u, v = visual(x, y, width, height, diag.rotation)
                    if not (0 <= u <= width and 0 <= v <= height):
                        raise ValueError("Маска за листом")
                    points.append(((u * scale + dx) / 1000, (dy - v * scale) / 1000))
                part.append(points)
            target.append(part)
    return view, axes


def assemble(
    layout: SiteLayout, document: MonolithPagesFile, revision_id: UUID, job_id: UUID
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
        view, axes = _view(page, key, reference)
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
            raise ValueError("Нет вертикалей")
        if row.vertical_top_mm is not None and (
            not row.vertical_view or row.vertical_top_mm <= row.top_mm
        ):
            raise ValueError("Неверная высота вертикалей")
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
        name = cad_monolith.MONOLITH_PAGES_JSON
        artifact = cad.find_artifact(job, name)
        key = cad.artifact_storage_key(revision.id, job.id, job.attempt, name)
        if (
            job.payload.get("stage_mode") != "auto_masks"
            or not artifact
            or artifact.get("key") != key
            or artifact.get("sha256") != digest
        ):
            raise ValueError("Нет масок задания")
        snapshot = await cad_monolith._read_storage_bytes(storage, key)

    def build(data: bytes) -> CadMaskSiteRead:
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError("Повреждён комплект масок")
        if job.payload.get("stage_mode") == "mask_snapshot":
            from app.services.cad_mask_import import MaskSet

            document = MaskSet.model_validate_json(data).document
        else:
            document = MonolithPagesFile.model_validate_json(data)
        return assemble(layout, document, revision.id, job.id)

    return await asyncio.to_thread(build, snapshot)
