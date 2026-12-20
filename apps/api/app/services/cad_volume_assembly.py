"""Проба нескольких публикаций КР. У каждого вида остаётся собственная ревизия."""

from collections import defaultdict
from dataclasses import dataclass
from itertools import pairwise
from uuid import UUID

from app.contracts.cad_monolith import MonolithPageFile
from app.contracts.cad_slab_preview import (
    CadSlabFloorRead,
    CadSlabPreviewRead,
    CadVolumeAssemblyRead,
    CadVolumeViewRead,
)
from app.services import cad_mask_site, cad_site_auto, cad_site_axes, cad_site_passport


@dataclass(frozen=True)
class Volume:
    job: UUID
    preview: CadSlabPreviewRead | None
    pages: dict[int, MonolithPageFile]
    draft: cad_site_auto.Draft


def _assemble(
    grid: str, items: list[tuple[Volume, CadSlabFloorRead]], volumes: list[Volume]
) -> CadVolumeAssemblyRead:
    items.sort(key=lambda t: t[1].floor)
    if len(items) > 500:
        raise ValueError("Слишком много уровней для проверки")
    views: dict[str, CadVolumeViewRead] = {}
    levels: list[CadSlabFloorRead] = []
    axes: dict[str, cad_mask_site._Axes] = {}
    frames: dict[str, cad_mask_site.Projection] = {}
    reference = None
    for source, row in items:
        preview = source.preview
        scene = source.draft.scenes.get(grid)
        if not preview or not scene or row.level_source not in ("plan", "table"):
            raise ValueError("Нет независимого плана этажа")
        n, roi = map(int, row.view.split("."))
        passport = source.draft.passport
        plan = passport.plans.get(n)
        info = passport.grids.get(grid)
        if (
            passport.pdf_revision != preview.revision_id
            or passport.masks_sha256 != preview.inputs_sha256
            or preview.snapshot_sha256 != preview.inputs_sha256
            or not plan
            or plan.issues
            or plan.excluded is not None
            or n in source.draft.excluded
            or row.view in preview.excluded
            or row.floor not in plan.floors
            or plan.thickness_mm != [row.thickness_mm]
            or plan.special
            or plan.grids != [grid]
            or scene.job_id != source.job
            or scene.revision_id != preview.revision_id
            or scene.masks_sha256 != preview.inputs_sha256
            or not info
            or info.issues
            or n not in info.plans.get(row.floor, [])
            or cad_site_passport.ambiguous_grid(plan.title, grid)
            or "захватк" in plan.title.casefold()
            or info.built.get(row.floor) != row.view
            or info.tops_mm.get(row.floor) != row.top_mm
            or info.thickness_mm.get(row.floor) != row.thickness_mm
        ):
            raise ValueError("Проекции этажа или паспорт не согласованы")
        page = source.pages.get(n)
        if not page or page.page != n:
            raise ValueError("Нет исходного листа проекции этажа")
        evidence = page.diagnostics.plan_evidence
        if (
            not evidence
            or evidence.source != row.level_source
            or evidence.roi != roi
            or evidence.floors != plan.floors
            or evidence.tops_mm.get(str(row.floor)) != row.top_mm
            or evidence.thickness_mm != plan.thickness_mm
        ):
            raise ValueError("Марка этажа не согласована с исходным видом")
        # У типовых этажей вид общий, но отметка в сцене корпуса однозначна.
        matches = [level for level in scene.levels if level.top_mm == row.top_mm]
        projected = scene.views.get(row.view)
        if len(matches) != 1 or not projected:
            raise ValueError("Нет однозначной проекции этажа в сцене корпуса")
        level = matches[0]
        if (
            level.grid != grid
            or level.slab_view != row.view
            or level.vertical_view != (row.view if projected.verticals_m else None)
            or level.thickness_mm != row.thickness_mm
            or level.vertical_top_mm != row.vertical_top_mm
        ):
            raise ValueError("Проекции этажа или паспорт не согласованы")
        key = f"{source.job}:{row.view}"
        if key not in views:
            if len(views) >= 64:
                raise ValueError("Превышен размер сети осей")
            if projected.slabs_m != preview.shapes_m.get(row.view) or projected.verticals_m != [
                p for v in preview.verticals_m.get(row.view, []) for p in v.polygons_m
            ]:
                raise ValueError("Не совпадают контуры двух проекций")
            if source.draft.view_sources.get(row.view) != cad_site_auto.page_digest(page):
                raise ValueError("Исходный лист не совпадает с проекцией этажа")
            # В заголовке типового вида могут быть только крайние отметки.
            # Промежуточные проверяем по строкам таблицы для каждого этажа.
            title = " ".join((page.sheet.title or "").split())
            if (
                plan.title != title
                or plan.marks_mm != cad_site_passport._marks(title)
                or not set(plan.marks_mm).issubset(evidence.tops_mm.values())
            ):
                raise ValueError("Заголовок или отметки паспорта не совпадают с планом")
            (region,) = page.diagnostics.region_candidates
            marks = region.building_axes.get(grid)
            if (
                not marks
                or region.roi != roi
                or region.marker_warnings
                or set(region.line_confirmed_marks) != marks.x_pt.keys() | marks.y_pt.keys()
                or not cad_site_passport.qualified_axes(marks, grid)
                or region.axes != marks
                or min(len(marks.x_pt), len(marks.y_pt)) < 4
            ):
                raise ValueError("Нет полной сетки с контрольными осями")
            view, basis, verticals = cad_mask_site._view(page, row.view, reference, frames)
            frame = frames.pop(row.view)
            if reference and any(
                a.keys() != b.keys() for a, b in zip(basis, reference, strict=True)
            ):
                raise ValueError("Разный состав осей в томах")
            reference = reference or basis
            axes[key] = basis
            view.verticals_m = [part for item in verticals for part in item.polygons_m]
            views[key] = CadVolumeViewRead(
                revision_id=preview.revision_id,
                job_id=source.job,
                masks_sha256=preview.inputs_sha256,
                pdf_sha256=preview.source_sha256,
                view=row.view,
                geometry=view,
                offset_mm=frame.offset_mm,
                mm_per_pt=frame.mm_per_pt,
                pdf_turn=frame.pdf_turn,
                size_pt=frame.size_pt,
            )
        levels.append(row.model_copy(update={"view": key}))
    network = cad_site_axes.audit(grid, axes, {k: v.offset_mm for k, v in views.items()})
    if not network.complete(len(views)):
        raise ValueError("Не согласованы пролёты или цикл сдвигов")
    owners = {r.floor: (views[r.view].job_id, views[r.view].view.split(".")[0]) for r in levels}
    declared = set()
    for volume in volumes:
        info = volume.draft.passport.grids.get(grid)
        if info:
            declared.update(info.declared)
            if info.issues or len(declared) > 1 or (declared and max(owners) > min(declared)):
                raise ValueError("Противоречивая этажность корпуса")
        for n, plan in volume.draft.passport.plans.items():
            if (
                not plan.grids
                and {"technical", "mezzanine", "roof"}.intersection(plan.special)
                and any(levels[0].top_mm < z < levels[-1].top_mm for z in plan.marks_mm)
            ):
                raise ValueError("Промежуточная отметка без подтверждённого корпуса")
            if grid not in plan.grids:
                continue
            if plan.issues or (
                plan.kind in ("horizontal", "combined")
                and any(f in owners and owners[f] != (volume.job, str(n)) for f in plan.floors)
            ):
                raise ValueError("Противоречивый паспорт или повтор этажа в другом томе")
    joined = False
    for lo, hi in pairwise(levels):
        if lo.floor >= hi.floor or lo.top_mm >= hi.top_mm - hi.thickness_mm:
            raise ValueError("Повтор этажа или конфликт отметок")
        bottom, top = views[lo.view], views[hi.view]
        if lo.contact_hold or any(
            v.draft.passport.intermediate(grid, lo.top_mm, hi.top_mm) for v in volumes
        ):
            lo.vertical_top_mm = None
            continue
        if bottom.job_id == top.job_id:
            continue
        lo.vertical_top_mm = None
        if hi.floor == lo.floor + 1 and bottom.geometry.verticals_m:
            lo.vertical_top_mm = hi.top_mm - hi.thickness_mm
            joined = True
    if not joined:
        raise ValueError("Нет проверенной пары соседних этажей из разных томов")
    return CadVolumeAssemblyRead(grid=grid, reference=network.reference, views=views, levels=levels)


def contact_hold(assembly: CadVolumeAssemblyRead) -> str | None:
    """После проверки должно остаться хотя бы одно межтомовое примыкание."""
    reason = "Нет подтверждённого контакта между томами"
    for lo, hi in pairwise(assembly.levels):
        if assembly.views[lo.view].job_id == assembly.views[hi.view].job_id:
            continue
        if lo.vertical_top_mm is not None:
            return None
        if lo.contact_hold:
            reason = f"Этажи {lo.floor}–{hi.floor}. {lo.contact_hold}"
    return reason


def assemble(volumes: list[Volume]) -> tuple[list[CadVolumeAssemblyRead], dict[str, str]]:
    if len({v.job for v in volumes}) < 2:
        return [], {}
    groups: dict[str, list[tuple[Volume, CadSlabFloorRead]]] = defaultdict(list)
    for volume in volumes:
        for grid in volume.draft.passport.grids:
            groups.setdefault(grid, [])
        if volume.preview:
            for row in volume.preview.floors:
                groups[row.grid].append((volume, row))
    scenes = []
    holds = {}
    for grid, items in sorted(groups.items()):
        if not items:
            holds[grid] = "Нет этажей для совмещения. Проверьте сетку и отметки в паспортах томов"
            continue
        if len({v.job for v, _ in items}) == 1:
            holds[grid] = (
                "Этажи этой сетки есть только в одном томе. Проверьте корпус и оси в других томах"
            )
            continue
        try:
            scenes.append(_assemble(grid, items, volumes))
        except ValueError as exc:
            holds[grid] = str(exc)
    return scenes, holds
