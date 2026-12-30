"""Черновая 3D-модель тома по маскам КР: виды на общих марках осей, плиты и вертикали по этажам.

Координаты, отметки, толщины и высоты берутся только из подтверждённого движком. Виды садятся на
сетку здания из выпуска базы, а без неё — на опорный вид тома; чего нет — в `excluded` с причиной.
"""

from __future__ import annotations

import asyncio
import math
import os
from collections import defaultdict
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_monolith import MonolithPageFile, MonolithPagesFile
from app.contracts.cad_project_context import CadProjectCoordinationContext
from app.contracts.cad_slab_preview import (
    CadSheetBuildingRead,
    CadSheetBuildingSplitRead,
    CadSheetFloorRead,
    CadSheetVerticalRead,
    CadSheetViewRead,
    SheetFrame,
)
from app.core.logging import get_logger
from app.errors import DomainError, ErrorCode, not_found
from app.models import DocumentRevision, Job, Project
from app.services import (
    cad,
    cad_beam_model,
    cad_geometry_cache,
    cad_mask_site,
    cad_monolith,
    cad_monolith_estimates,
    cad_sheet_axes,
    cad_sheet_bodies,
    cad_sheet_grid,
    cad_sheet_volumes,
)
from app.services.cad_sheet_axes import AmbiguousError, Seat, SheetView, SkipError
from app.services.cad_sheet_bodies import Parts
from app.services.cad_sheet_state import merged_state
from app.storage.base import ObjectNotFoundError, ObjectStorage, StorageUnavailableError

log = get_logger(__name__)

_CACHE_NAMESPACE = "krbuilding"

_NOTE = (
    "Черновик: построено по контурам КР, человеком не проверено. "
    "Балки строятся по маскам и разрезам. "
    "Участки другой толщины, капители и лестницы в модель не входят."
)


def _disputed_note(page: MonolithPageFile, roi: str | None) -> str | None:
    """Плита с неподтверждённым краем в тела не идёт, но вид называется — и без посадки."""
    found = [
        e
        for e in page.elements
        if cad_sheet_bodies.disputed(e) and (roi is None or cad_sheet_axes.view_of(page, e) == roi)
    ]
    if not found:
        return None
    note = f"Край плиты не подтверждён, в модель не вошла: {len(found)} шт."
    scale = cad_sheet_volumes._scale(page, int(roi) if roi and roi.isdigit() else None)
    if scale is None:
        return note
    try:
        area = math.fsum(a for e in found for a in cad_sheet_bodies.areas(e)) * scale**2 / 1e6
    except ValueError:
        return note
    return f"{note}, {area:.1f} м²"


def _without_views(page: MonolithPageFile, planned: bool, excluded: dict[str, list[str]]) -> int:
    """Схемы и рамки листа, по которым движок масок не построил. Возвращает их число."""
    name = str(page.page)
    plan = page.diagnostics.plan_views
    titles = plan.without_masks if plan else []
    # Причина есть только у листа целиком; по отдельной схеме движок её не пишет.
    why = cad_sheet_volumes._SHEET_STATUS.get(page.status)
    if why is None and not page.elements:
        why = cad_sheet_volumes._why_empty(page, planned)
    for title in titles:
        excluded[name].append(f"Схема «{title}» без контуров. {why or 'Причина не записана'}")
    read = {str(v.roi) for v in plan.views} | plan.unscaled.keys() if plan else set()
    skipped = {k: v for k, v in page.diagnostics.view_skipped.items() if k not in read}
    for roi, code in skipped.items():
        reason = (
            "плита на виде не найдена"
            if code == "missing_slab"
            else cad_sheet_volumes._skipped(code)
        )
        excluded[f"{name}.{roi}"].append(f"Вид {roi} листа {name} не построен: {reason}")
    if not titles and not skipped and not page.elements and why:
        excluded[name].append(why)
        return 1
    return len(titles) + len(skipped)


def _sheet_views(
    document: MonolithPagesFile,
    masked: set[int],
    planned: Collection[int],
    excluded: dict[str, list[str]],
) -> tuple[list[SheetView], int]:
    """Виды с масками, осями и масштабом; остальные — в `excluded`. Второе — сколько всего схем."""
    views: list[SheetView] = []
    total = 0
    for page in sorted(document.pages, key=lambda p: p.page):
        name = str(page.page)
        plan = page.diagnostics.plan_views
        total += _without_views(page, page.page in planned, excluded)
        total += len(plan.views) + len(plan.unscaled) if plan else 0
        if not page.elements:
            continue
        if page.page not in masked:
            excluded[name].append("Контуры листа не сохранены: постройте контуры тома заново")
            continue
        if plan is None or plan.failed:
            # Сколько на листе видов, без сведений движка не узнать: считается сам лист.
            total += 1
            old = cad_sheet_volumes._OLD_ENGINE if plan is None else cad_sheet_volumes._FAILED
            excluded[name].append(old)
            if note := _disputed_note(page, None):
                excluded[name].append(note)
            continue
        for roi, title in plan.unscaled.items():
            excluded[f"{name}.{roi}"].append(f"Масштаб вида неоднозначен. {title}".strip())
            if note := _disputed_note(page, roi.partition(".")[0]):
                excluded[f"{name}.{roi}"].append(note)
        for item in plan.views:
            key = name if item.roi is None else f"{name}.{item.roi}"
            if note := _disputed_note(page, None if item.roi is None else str(item.roi)):
                excluded[key].append(note)
            try:
                views.append(cad_sheet_axes.sheet_view(page, item, key))
            except SkipError as exc:
                excluded[key].append(str(exc))
        rois = {str(v.roi) for v in plan.views} | {k.partition(".")[0] for k in plan.unscaled}
        lost = [
            e
            for e in page.elements
            if "None" not in rois and cad_sheet_axes.view_of(page, e) not in rois
        ]
        if lost:
            excluded[name].append(
                f"Не определено, к какому виду относятся элементы: {len(lost)} шт."
            )
    return views, total


def _seat(
    views: list[SheetView], grid: cad_sheet_axes.Lines | None
) -> tuple[dict[str, tuple[Seat, SheetFrame, str | None]], dict[str, str], str | None]:
    """Место каждого вида, причины отказа и опорный вид системы `volume`."""
    seats: dict[str, tuple[Seat, SheetFrame, str | None]] = {}
    why: dict[str, str] = {}
    left = views
    if grid is not None:
        found, refused = cad_sheet_axes.settle(views, grid)
        seats = {key: (seat, "building", _seat_note(seat)) for key, seat in found.items()}
        why = {key: f"Сетка здания: {exc}" for key, exc in refused.items()}
        held = {key for key, exc in refused.items() if isinstance(exc, AmbiguousError)}
        left = [view for view in views if view.key in refused.keys() - held]
    if not left:
        return seats, why, None
    anchor = max(left, key=lambda v: len(v.marks))
    own = cad_sheet_axes.anchor_seat(anchor)
    found, refused = cad_sheet_axes.settle(
        [view for view in left if view is not anchor], cad_sheet_axes.anchor_lines(anchor, own)
    )
    for key, seat in {anchor.key: own, **found}.items():
        notes = [why.pop(key, None), _seat_note(seat)]
        seats[key] = seat, "volume", ". ".join(n for n in notes if n) or None
    for key, exc in refused.items():
        why[key] = ". ".join(n for n in (why.get(key), f"Опорный вид {anchor.key}: {exc}") if n)
    return seats, why, anchor.key


def _order(key: str) -> list[int]:
    """Порядок листов и видов по номерам: «9.2» раньше «10»."""
    return [int(part) if part.isdigit() else 0 for part in key.split(".")]


def _seat_note(seat: Seat) -> str | None:
    notes = []
    if seat.via:
        notes.append(f"Посажен через марки видов {', '.join(seat.via)}")
    if seat.tear:
        length = math.hypot(*seat.tear.by)
        ends = f"{seat.tear.labels[0]}…{seat.tear.labels[-1]}"
        notes.append(f"Лист с разрывом: часть у осей {ends} сдвинута на {length:.0f} мм")
    if seat.dropped:
        notes.append(f"Марки осей стоят иначе и не учтены: {', '.join(seat.dropped)}")
    return ". ".join(notes) or None


def _split(
    views: list[CadSheetViewRead], floors: list[CadSheetFloorRead], uprights: dict[str, float]
) -> CadSheetBuildingSplitRead:
    """Объёмы тел по приёмке листа вида: одно тело — в одной части."""
    accepted = {view.view for view in views if view.sheet_accepted}

    def total(rows: list[tuple[str, float]], done: bool) -> float | None:
        return math.fsum(v for view, v in rows if (view in accepted) is done and v) or None

    slabs = [(floor.view, slab.volume_m3) for floor in floors for slab in floor.slabs]
    beams = [(floor.view, b.volume_m3) for floor in floors for b in floor.beams]
    verticals = list(uprights.items())
    return CadSheetBuildingSplitRead(
        beams_accepted_m3=total(beams, True),
        beams_review_m3=total(beams, False),
        slabs_accepted_m3=total(slabs, True),
        slabs_review_m3=total(slabs, False),
        verticals_accepted_m3=total(verticals, True),
        verticals_review_m3=total(verticals, False),
    )


def assemble(
    document: MonolithPagesFile,
    masked: set[int],
    *,
    revision: DocumentRevision,
    job_id: UUID,
    masks_sha256: str,
    planned: Collection[int] = (),
    approved: Collection[int] = (),
    grid: CadProjectCoordinationContext | None = None,
    grid_note: str = cad_sheet_grid.NO_RELEASE,
    pdf_path: Path | None = None,
) -> CadSheetBuildingRead:
    """Модель тома. `masked` — листы с масками, `planned` — с планом по распознаванию,
    `approved` — принятые человеком.

    `grid` — сетка здания; без неё все виды стоят на опорном виде, причина — `grid_note`.
    """
    excluded: dict[str, list[str]] = defaultdict(list)
    views, total = _sheet_views(document, masked, planned, excluded)
    lines: cad_sheet_axes.Lines | None = None
    if grid is not None and grid.coordination is not None:
        lines, strangers = cad_sheet_grid.lines(grid.coordination)
        grid_note = f"Сетка здания — выпуск базы №{grid.release_number}."
        if strangers:
            grid_note += f" Не согласованы с остальными и не учтены группы: {'; '.join(strangers)}."
    seats, refused, anchor = _seat(views, lines)
    seated: list[CadSheetViewRead] = []
    floors: list[CadSheetFloorRead] = []
    shapes: dict[str, Parts] = {}
    verticals: dict[str, list[CadSheetVerticalRead]] = {}
    upright_volumes: dict[str, float] = {}
    for view in views:
        if not view.plan.tops_mm:
            why = cad_sheet_volumes._why(view.plan.reason or "no_level")
            excluded[view.key].append(f"Вид без отметки. {why}")
            continue
        if view.key not in seats:
            excluded[view.key].append(refused[view.key])
            continue
        seat, frame, note = seats[view.key]
        try:
            built = cad_sheet_bodies.build(view, seat, frame)
        except ValueError:
            # Одна испорченная маска — не повод выдать неполный вид за построенный.
            excluded[view.key].append("Проверьте границы контуров вида")
            continue
        seated.append(
            CadSheetViewRead(
                view=view.key,
                title=view.plan.title,
                common_axes=seat.common,
                residual_mm=round(seat.residual, 1),
                frame=frame,
                frame_note=note,
                sheet_accepted=int(view.key.partition(".")[0]) in approved,
            )
        )
        floors += built.floors
        shapes |= built.shapes
        verticals |= built.verticals
        upright_volumes[view.key] = built.verticals_m3
        excluded[view.key] += [f"{why}: {n} шт." for why, n in built.skipped.items()]
    if pdf_path:
        cad_beam_model.attach(
            document, pdf_path, revision.source_sha256, views, seats, floors, verticals, shapes
        )
    gaps = (gap.volume_gap_m3 for floor in floors for gap in floor.vertical_gaps)
    return CadSheetBuildingRead(
        revision_id=revision.id,
        job_id=job_id,
        document_id=revision.document_id,
        filename=revision.source_filename,
        source_sha256=revision.source_sha256,
        masks_sha256=masks_sha256,
        generator_version=document.generator_version,
        note=f"{_NOTE} {grid_note}",
        grid_release_id=grid.release_id if grid and lines is not None else None,
        views_total=total,
        views_seated=len(seated),
        reference=anchor,
        residual_mm=max((v.residual_mm for v in seated), default=None),
        views=seated,
        floors=sorted(floors, key=lambda f: f.top_mm),
        shapes_m=shapes,
        verticals_m=verticals,
        excluded={key: excluded[key] for key in sorted(excluded, key=_order) if excluded[key]},
        beams_m3=math.fsum(b.volume_m3 for f in floors for b in f.beams),
        slabs_m3=math.fsum(s.volume_m3 for f in floors for s in f.slabs),
        verticals_m3=math.fsum(upright_volumes.values()),
        split=_split(seated, floors, upright_volumes),
        volume_gap_m3=math.fsum(gap for gap in gaps if gap is not None),
        **cad_sheet_bodies.omitted(
            document, masks_sha256, masked, planned, floors if pdf_path else None
        ),
    )


@dataclass(frozen=True, slots=True)
class _Inputs:
    """Проверенный срез тома: всё, от чего зависит модель, кроме сетки здания."""

    revision: DocumentRevision
    job: Job
    masks_sha256: str
    pages: list[int]
    masked: set[int]
    planned: set[int]
    approved: set[int]


def _cache_key(
    project: Project, inputs: _Inputs, grid: CadProjectCoordinationContext | None, grid_note: str
) -> str:
    """Ключ готовой модели. Маски и PDF входят хешами, сетка — целиком.

    Непрочитанная сетка и отсутствие генератора балок дают свои ключи: упрощённая модель не
    подменит полную, когда сетка или генератор вернутся.
    """
    revision, job = inputs.revision, inputs.job
    return cad_geometry_cache.fingerprint(
        (
            str(project.workspace_id),
            str(project.id),
            str(revision.id),
            str(revision.document_id),
            revision.source_filename,
            revision.source_sha256,
            str(job.id),
            job.attempt,
            inputs.masks_sha256,
            inputs.pages,
            sorted(inputs.masked),
            sorted(inputs.planned),
            sorted(inputs.approved),
            grid.model_dump(mode="json") if grid is not None else None,
            grid_note,
            os.environ.get("CAD_BEAMS_SOCKET") or None,
        )
    )


async def _cached(key: str) -> CadSheetBuildingRead | None:
    """Готовая модель из кеша. Любой сбой кеша — промах, а не отказ тома."""
    try:
        data = await cad_geometry_cache.read(_CACHE_NAMESPACE, key)
        if data is None:
            return None
        return await asyncio.to_thread(CadSheetBuildingRead.model_validate_json, data)
    except Exception as exc:
        log.warning("cad_sheet_cache_read_failed", kind=type(exc).__name__)
        return None


async def _store(key: str, model: CadSheetBuildingRead) -> None:
    try:
        data = await asyncio.to_thread(lambda: model.model_dump_json().encode())
        await cad_geometry_cache.write(_CACHE_NAMESPACE, key, data)
    except Exception as exc:
        log.warning("cad_sheet_cache_write_failed", kind=type(exc).__name__)


async def _document(storage: ObjectStorage, inputs: _Inputs) -> MonolithPagesFile:
    sha = inputs.masks_sha256
    raw = await cad_mask_site.auto_artifact(storage, inputs.job, inputs.revision.id, sha)
    return await asyncio.to_thread(cad_monolith_estimates._document, raw, sha, inputs.pages)


async def _model(
    storage: ObjectStorage,
    inputs: _Inputs,
    document: MonolithPagesFile,
    grid: CadProjectCoordinationContext | None,
    grid_note: str,
) -> CadSheetBuildingRead:
    async with cad_beam_model.source(storage, inputs.revision, document) as pdf_path:
        return await asyncio.to_thread(
            assemble,
            document,
            inputs.masked,
            pdf_path=pdf_path,
            revision=inputs.revision,
            job_id=inputs.job.id,
            masks_sha256=inputs.masks_sha256,
            planned=inputs.planned,
            approved=inputs.approved,
            grid=grid,
            grid_note=grid_note,
        )


async def _through_cache(
    session: AsyncSession, storage: ObjectStorage, project: Project, inputs: _Inputs
) -> CadSheetBuildingRead:
    """Сетка читается всегда: от неё зависит ключ. Маски и PDF — только при промахе."""
    grid, grid_note = await cad_sheet_grid.active(session, storage, project)
    key = _cache_key(project, inputs, grid, grid_note)
    if (found := await _cached(key)) is not None:
        return found
    # Том с балками по разрезам может считаться дольше 5 с. Даём владельцу
    # записи время закончить в пределах бюджета предварительной сборки.
    async with cad_geometry_cache.claim(_CACHE_NAMESPACE, key, wait=90):
        if (found := await _cached(key)) is not None:
            return found
        document = await _document(storage, inputs)
        model = await _model(storage, inputs, document, grid, grid_note)
        await _store(key, model)
        return model


async def read(
    session: AsyncSession, storage: ObjectStorage, project: Project, revision_id: UUID
) -> CadSheetBuildingRead:
    """Модель по опубликованному авторазбору актуальной ревизии."""
    revision = await cad.revision_in_project(session, project=project, revision_id=revision_id)
    if revision is None:
        raise not_found("Файл")
    await cad_monolith._check_current_revision(session, revision)
    latest = await cad_monolith.latest_job(
        session, workspace_id=project.workspace_id, project_id=project.id, revision_id=revision.id
    )
    job = await cad_monolith.published_masks(session, latest)
    if job is None:
        raise DomainError(ErrorCode.CAD_RESULT_NOT_READY, "Контуры тома ещё не построены")
    if job.payload.get("stage_mode") != "auto_masks":
        raise DomainError(
            ErrorCode.CAD_RESULT_NOT_READY,
            "Постройте контуры тома заново: в сохранённых нет сведений об отметках",
        )
    result = cad.current_result(job)
    sheets = await cad_monolith.list_revision_sheets(
        session, workspace_id=project.workspace_id, project_id=project.id, revision_id=revision.id
    )
    pages = [sheet.page_index for sheet in sheets.sheets]
    sha = result.get("monolith_pages_sha256")
    if (
        sheets.published_job_id != job.id
        or not pages
        or pages != result.get("processed_pages")
        or result.get("input_sha256") != revision.source_sha256
        or not isinstance(sha, str)
    ):
        raise DomainError(ErrorCode.CAD_RESULT_NOT_READY)
    masked = {sheet.page_index for sheet in sheets.sheets if sheet.has_masks}
    planned = {sheet.page_index for sheet in sheets.sheets if sheet.has_plan_region}
    # Есть маски - состояние листа решают они, работа CAD на него не влияет.
    approved = {
        sheet.page_index
        for sheet in sheets.sheets
        if sheet.has_masks
        and merged_state(
            cad=None, mask_status=sheet.mask_status, has_masks=True, volume_running=False
        )
        == "done"
    }
    inputs = _Inputs(revision, job, sha, pages, masked, planned, approved)
    try:
        if cad_geometry_cache.enabled():
            return await _through_cache(session, storage, project, inputs)
        document = await _document(storage, inputs)
        grid, grid_note = await cad_sheet_grid.active(session, storage, project)
        return await _model(storage, inputs, document, grid, grid_note)
    except (ValueError, ObjectNotFoundError) as exc:
        raise DomainError(
            ErrorCode.CAD_RESULT_NOT_READY,
            "Проверьте контуры КР: обновите страницу или повторите расчёт тома",
        ) from exc
    except StorageUnavailableError as exc:
        raise DomainError(ErrorCode.STORAGE_UNAVAILABLE) from exc
