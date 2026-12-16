"""Подбор томов и диагностические объёмы базовых плит одной публикации КР."""

from __future__ import annotations

import asyncio
import hashlib
import itertools
import math
import re
from collections import Counter
from uuid import UUID

from pydantic import TypeAdapter
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_monolith import MonolithElementFile, MonolithPageFile, MonolithPagesFile
from app.contracts.cad_slab_preview import (
    CadBaseSlabRead,
    CadMonolithVolumeRead,
    CadSlabEstimateRead,
)
from app.domain import JobStatus, JobType
from app.errors import DomainError, ErrorCode
from app.models import CadMonolithSheet, Document, DocumentRevision, Job, Project
from app.services import (
    cad,
    cad_floor_joints,
    cad_mask_import,
    cad_mask_site,
    cad_monolith,
    cad_slab_preview,
    sheet_passports,
)
from app.storage.base import ObjectNotFoundError, ObjectStorage, StorageUnavailableError

_KR = re.compile(r"(?<![а-яa-z])(?:кр|kr|кж|kzh)(?:\d+)?(?![а-яa-z])|конструктивные решения", re.I)
_TEXT_VOLUME = re.compile(
    r"(?<![а-яёa-z])(?:р?пз|рр)(?![а-яёa-z])|пояснительн\w*[\s_]+записк|узлы[\s_]+и[\s_]+детали",
    re.I,
)
_PARTS = TypeAdapter(list[cad_slab_preview.Part])


def _suggested(discipline: str | None, name: str, filename: str) -> bool:
    title = f"{name} {filename}"
    return bool(_KR.search((discipline or "").strip() or title) and not _TEXT_VOLUME.search(title))


async def volumes(session: AsyncSession, project: Project) -> list[CadMonolithVolumeRead]:
    revisions = await sheet_passports.latest_pdf_revisions(session, project_id=project.id)
    if not revisions:
        return []
    documents = {
        d.id: d
        for d in await session.scalars(select(Document).where(Document.project_id == project.id))
    }
    counts = dict(
        (
            await session.execute(
                select(CadMonolithSheet.revision_id, func.count())
                .where(
                    CadMonolithSheet.workspace_id == project.workspace_id,
                    CadMonolithSheet.project_id == project.id,
                )
                .group_by(CadMonolithSheet.revision_id)
            )
        )
        .tuples()
        .all()
    )
    revision_key = Job.payload["revision_id"].astext
    jobs = await session.scalars(
        select(Job)
        .where(
            Job.workspace_id == project.workspace_id,
            Job.project_id == project.id,
            Job.job_type == JobType.CAD_MONOLITH,
        )
        .distinct(revision_key)
        .order_by(revision_key, Job.created_at.desc(), Job.id.desc())
    )
    latest = {job.payload.get("revision_id"): job for job in jobs}
    result = []
    for rev in revisions:
        if not cad.is_pdf(rev):
            continue
        doc = documents[rev.document_id]
        job = latest.get(str(rev.id))
        published = await cad_monolith.published_masks(session, job)
        count = counts.get(rev.id, 0)
        active = job and job.status in (JobStatus.QUEUED, JobStatus.RUNNING)
        result.append(
            CadMonolithVolumeRead(
                revision_id=rev.id,
                filename=rev.source_filename,
                source_sha256=rev.source_sha256,
                suggested=_suggested(doc.discipline, doc.display_name, rev.source_filename),
                can_start=not active and not count and not published,
                status=job.status.value if job else None,
                published_job_id=published.id if published else None,
                sheet_count=count,
            )
        )
    return result


def _view_scale(page: MonolithPageFile) -> float | None:
    diag = page.diagnostics
    scale = diag.view_scales.get(str(diag.directed_roi))
    if (
        diag.directed_roi
        and scale
        and scale.confirmed
        and scale.source == "dimension_chains"
        and scale.mm_per_pt
        and 0 < scale.mm_per_pt <= 100000
    ):
        return scale.mm_per_pt
    return None


def _single(page: MonolithPageFile) -> CadBaseSlabRead | str:
    """Один план, одна плита, одна однозначная пара. Никаких повторов по этажам."""
    diag = page.diagnostics
    roi = diag.directed_roi
    marks = diag.slab_frames
    slabs = [e for e in page.elements if e.element_class == "slab"]
    if not slabs:
        return "Нет контура плиты перекрытия или покрытия"
    if page.status != "ok" or page.sheet.kind != "horizontal" or diag.view_fallback:
        return "Проверьте тип плана и границы вида"
    if not marks or not marks.frames:
        return "Нет парной марки верха и толщины"
    if len(slabs) != 1 or len(slabs[0].polygons_pt) != 1:
        return "Несколько частей плиты: проверьте стыки и зоны"
    if any(
        e.element_class != "slab"
        and not (e.element_class == "review" and e.details.get("reason") == "small_ring")
        for e in page.elements
    ):
        return "Проверьте соседние заливки, вырезы и границы зон"
    slab = slabs[0]
    view = f"{page.page}.{roi}"
    if not roi or slab.details.get("roi") != roi or slab.details.get("view") != view:
        return "Нет однозначной привязки плиты к виду"
    scale = _view_scale(page)
    if scale is None:
        return "Нет проверенного масштаба вида"
    if marks.unmatched or len(marks.frames) != 1 or marks.frames[0].element_id != slab.id:
        return "Проверьте привязку всех марок и зоны толщины"
    frame = marks.frames[0]
    if marks.title_levels_mm != [frame.top_mm]:
        return "Отметка марки не подтверждена заголовком"
    if "фрагмент" in (page.sheet.title or "").casefold():
        return "Требуется проверка стыков фрагментов"
    return _measured(page, slab, view, scale, frame.top_mm, frame.thickness_mm)


def _measured(
    page: MonolithPageFile,
    slab: MonolithElementFile,
    view: str,
    scale: float,
    top: int,
    thickness: int,
) -> CadBaseSlabRead | str:
    try:
        (rings,) = _PARTS.validate_python(slab.polygons_pt)
        areas = [cad_slab_preview._area(ring) for ring in rings]
        net = (areas[0] - math.fsum(areas[1:])) * scale**2 / 1e6
    except ValueError:
        return "Проверьте кольца плиты"
    if not math.isfinite(net) or net <= 0:
        return "Проверьте площадь плиты"
    return CadBaseSlabRead(
        page=page.page,
        view=view,
        mask_id=slab.id,
        grid=None,
        floor=None,
        top_mm=top,
        thickness_mm=thickness,
        holes=len(rings) - 1,
        area_m2=net,
        volume_m3=net * thickness / 1000,
    )


def _line_candidate(page: MonolithPageFile, snapshot: str) -> CadBaseSlabRead | str:
    """Линейный срез: оценка одной маски только в исключениях, без суммы."""
    if page.sheet.kind != "combined" or page.status != "ready" or page.diagnostics.view_fallback:
        return "Нет проверенных толщин и отметок для сборки"
    slabs = [e for e in page.elements if e.element_class == "slab"]
    labels = [e for e in page.elements if e.element_class == "depth_label"]
    if len(slabs) != 1 or len(labels) != 1 or len(slabs[0].polygons_pt) != 1:
        return "Проверьте контуры и зоны толщины"
    slab, label = slabs[0], labels[0]
    data = label.details
    title = page.sheet.title or ""
    view = f"{page.page}.1"
    if any(
        e.details.get("source") != "linework"
        or e.details.get("view") != view
        or e.details.get("snapshot") != snapshot
        for e in (slab, label)
    ):
        return "Нет однозначной связи марки и вида"
    if (
        slab.details.get("experimental") is not False
        or set(page.totals)
        - {"slab", "slab_hole", "stairs", "shaft_review", "depth_label", "vertical"}
        or "фрагмент" in title.casefold()
    ):
        return "Проверьте границы и вырезы плиты"
    scale = page.scale
    grids = page.diagnostics.region_candidates
    if (
        not scale
        or not scale.confirmed
        or scale.source != "axis_grid"
        or not scale.mm_per_pt
        or not 0 < scale.mm_per_pt <= 100000
        or len(grids) != 1
        or len(grids[0].building_axes) != 1
        or grids[0].marker_warnings
    ):
        return "Проверьте масштаб и сетку вида"
    mm, tops = data.get("mm"), data.get("tops")
    if not isinstance(tops, list) or len(tops) != 1:
        return "Сверьте таблицу отметок и порядок типовых этажей"
    if (
        data.get("state") != "inside"
        or not isinstance(mm, int)
        or not 10 <= mm <= 9999
        or slab.details.get("tags") != [{"lines": [], "mm": mm, "tops": tops, "zone": None}]
    ):
        return "Проверьте привязку марки к контуру"
    levels = re.findall(r"[+−-]\d{1,3}[.,]\d{3}(?!\d)", title)
    if levels != tops:
        return "Отметка марки не подтверждена заголовком"
    top = int(levels[0].translate(str.maketrans("−", "-", ".,")))
    return _measured(page, slab, view, scale.mm_per_pt, top, mm)


def _marked_zones(page: MonolithPageFile) -> list[CadBaseSlabRead]:
    """Соседние тона: показываем только контуры с маркой своей отметки, без сложения."""
    diag = page.diagnostics
    marks = diag.slab_frames
    scale = _view_scale(page)
    if (
        page.status != "ok"
        or page.sheet.kind != "horizontal"
        or diag.view_fallback
        or scale is None
        or not marks
        or marks.unmatched
        or not marks.title_levels_mm
        or "фрагмент" in (page.sheet.title or "").casefold()
        or not any(e.details.get("reason") == "adjacent_fill" for e in page.elements)
    ):
        return []
    view = f"{page.page}.{diag.directed_roi}"
    shapes = {e.id: e for e in page.elements}
    if len(shapes) != len(page.elements):
        return []
    selected: dict[str, CadBaseSlabRead] = {}
    for frame in marks.frames:
        if frame.top_mm not in marks.title_levels_mm:
            continue
        target = shapes.get(frame.element_id or "")
        if (
            not target
            or target.details.get("roi") != diag.directed_roi
            or target.details.get("view") != view
            or not (
                target.element_class == "slab"
                or (
                    target.element_class == "review"
                    and target.details.get("origin") == "slab"
                    and target.details.get("reason") == "adjacent_fill"
                )
            )
        ):
            return []
        if any(
            f.element_id == target.id
            and (f.top_mm, f.thickness_mm) != (frame.top_mm, frame.thickness_mm)
            for f in marks.frames
        ):
            return []
        if target.id not in selected:
            row = _measured(page, target, view, scale, frame.top_mm, frame.thickness_mm)
            if isinstance(row, str):
                return []
            selected[target.id] = row
    if {r.top_mm for r in selected.values()} != set(marks.title_levels_mm):
        return []
    return list(selected.values())


def _isolated_slabs(bundle: cad_mask_import.MaskSet) -> list[CadBaseSlabRead]:
    """Перенос не меняет площадь: при замечаниях к осям доступна оценка без сборки."""
    if not bundle.slabs:
        return []
    rows = []
    for page in bundle.document.pages:
        for el in page.elements:
            if el.element_class != "slab":
                continue
            key = str(el.details.get("view"))
            view = bundle.slabs.views[key]
            if (
                view.axes_ok
                or view.grid_count != 1
                or not view.scale_ok
                or not view.section
                or len(view.thickness_mm) != 1
                or len(view.floors) != 1
            ):
                continue
            level = view.floors[0]
            if not level.checked or level.top_mm is None:
                continue
            row = _measured(page, el, key, view.mm_per_pt, level.top_mm, view.thickness_mm[0])
            if isinstance(row, str) or abs(row.area_m2 - view.control_m2) > 1e-5:
                continue
            row.grid = view.grid
            row.floor = level.floor
            rows.append(row)
    return rows


def _snapshot(
    raw: bytes, digest: str, revision: DocumentRevision, pages: list[int]
) -> cad_mask_import.MaskSet:
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError("Повреждён комплект масок")
    bundle = cad_mask_import.MaskSet.model_validate_json(raw)
    if sorted(cad_mask_import._validate(bundle, revision)) != pages:
        raise ValueError("Изменился состав листов")
    return bundle


def _grid_plan(
    page: MonolithPageFile,
) -> tuple[list[CadBaseSlabRead], list[CadBaseSlabRead], str | None]:
    """Сеточный одно-видовой план из `auto_masks`: проверка осей, масштаба, отметок и толщины."""
    slabs = [e for e in page.elements if e.element_class == "slab"]
    if not slabs:
        return [], [], "Нет контура плиты перекрытия или покрытия"
    diag = page.diagnostics
    if (
        page.status != "ok"
        or page.sheet.kind not in ("combined", "horizontal")
        or diag.view_fallback
    ):
        return [], [], "Проверьте тип плана и границы вида"
    if "фрагмент" in (page.sheet.title or "").casefold():
        return [], [], "Требуется проверка стыков фрагментов"
    views = diag.region_candidates
    active = [v for v in views if v.axes is not None]
    if len(active) != 1:
        return [], [], "Несколько видов на листе: проверьте границы и масштаб"
    (cand,) = active
    if len(cand.building_axes) == 0:
        return [], [], "Проверьте сетку осей вида"
    if len(cand.building_axes) > 1:
        return [], [], "Несколько сеток: проверьте масштаб и границы корпусов"
    grid = next(iter(cand.building_axes))
    view = f"{page.page}.{cand.roi}"
    if len(slabs) != 1 or len(slabs[0].polygons_pt) != 1:
        return [], [], "Несколько частей плиты: проверьте стыки и зоны"
    slab = slabs[0]
    if slab.details.get("roi") != cand.roi or slab.details.get("view") != view:
        return [], [], "Нет однозначной привязки плиты к виду"
    scale = diag.view_scales.get(f"{cand.roi}.{grid}")
    if (
        scale is None
        or not scale.confirmed
        or scale.source not in ("axis_grid", "dimension_chains")
        or (scale.source == "dimension_chains" and scale.engine_status != "dimension_checks_passed")
        or (page.scale is not None and page.scale != scale)
        or scale.mm_per_pt is None
        or not 0 < scale.mm_per_pt <= 100000
    ):
        return [], [], "Нет проверенного масштаба вида"
    ev = diag.plan_evidence
    if ev is None or ev.roi != cand.roi or not ev.thickness_mm:
        return [], [], "Нет парной марки верха и толщины"
    if len(ev.thickness_mm) > 1:
        return [], [], "Несколько толщин: проверьте границы зон"
    if ev.conflict:
        return [], [], "Противоречивые отметки на плане или в таблице"
    if any(e.details.get("reason") == "adjacent_fill" for e in page.elements):
        return [], [], "Проверьте границы соседней заливки"
    if not ev.floors:
        return [], [], "Нет этажей в заголовке плана"
    if sorted(ev.floors) != ev.floors or set(ev.tops_mm) != {str(fl) for fl in ev.floors}:
        return [], [], "Нет единой проверенной отметки"
    level_values = [ev.tops_mm[str(fl)] for fl in ev.floors]
    if ev.source == "section" or ev.section is not None:
        proof = ev.section
        if (
            ev.source != "section"
            or not proof
            or proof.grid != grid
            or proof.page == page.page
            or len(ev.floors) != 1
            or not proof.anchor_floors[0] < ev.floors[0] < proof.anchor_floors[1]
            or len(set(proof.pairs_pt)) < 2
            or proof.labels_pt[0][2] >= proof.labels_pt[1][0]
        ):
            return [], [], "Проверьте привязку контрольного разреза"
    if page.sheet.title_elevations:
        title_levels = {
            round(mark["value_m"] * 1000)
            for mark in page.sheet.title_elevations
            if isinstance(mark, dict) and type(mark.get("value_m")) in (float, int)
        }
        if title_levels != set(level_values):
            return [], [], "Отметка в заголовке не совпадает с планом"
    if len(level_values) > 1 and any(a >= b for a, b in itertools.pairwise(level_values)):
        return [], [], "Нет единой проверенной отметки"
    built: list[CadBaseSlabRead] = []
    for fl in ev.floors:
        row = _measured(page, slab, view, scale.mm_per_pt, ev.tops_mm[str(fl)], ev.thickness_mm[0])
        if isinstance(row, str):
            return [], [], row
        row.grid = grid
        row.floor = fl
        row.level_source = ev.source
        row.section_page = ev.section.page if ev.section else None
        built.append(row)
    if len(views) != 1:
        return [], built if len(built) == 1 else [], "Проверьте границы вида: есть план без осей"
    if cand.marker_warnings:
        if len(built) == 1:
            return [], built, "Замечания к осям"
        return [], [], "Замечания к осям"
    return built, [], None


def _plans(
    raw: bytes, sha: str, pages: list[int], models: set[int]
) -> tuple[list[CadBaseSlabRead], dict[str, str], list[CadBaseSlabRead]]:
    return plan_rows(_document(raw, sha, pages), models)


def _document(raw: bytes, sha: str, pages: list[int]) -> MonolithPagesFile:
    if hashlib.sha256(raw).hexdigest() != sha:
        raise ValueError("Повреждён комплект масок")
    data = MonolithPagesFile.model_validate_json(raw)
    if sorted(p.page for p in data.pages) != pages or len(set(pages)) != len(pages):
        raise ValueError("Изменился состав листов")
    return data


def plan_rows(
    data: MonolithPagesFile, models: set[int]
) -> tuple[list[CadBaseSlabRead], dict[str, str], list[CadBaseSlabRead]]:
    rows: list[CadBaseSlabRead] = []
    excluded: dict[str, str] = {}
    review: list[CadBaseSlabRead] = []
    for page in data.pages:
        if page.page not in models:
            excluded[str(page.page)] = "Нет модели листа"
        elif page.diagnostics.directed_roi is not None or not page.diagnostics.region_candidates:
            row = _single(page)
            if isinstance(row, str):
                excluded[str(page.page)] = row
                review.extend(_marked_zones(page))
            else:
                rows.append(row)
        else:
            inc, rev, reason = _grid_plan(page)
            rows.extend(inc)
            review.extend(rev)
            if reason is not None:
                excluded[str(page.page)] = reason
    # Совпадение отметки и площади — повод проверить повтор, а не выбрать один лист.
    ungridded_counts = Counter((r.top_mm, round(r.area_m2, 4)) for r in rows if r.grid is None)
    grid_floor_counts = Counter(
        (r.grid, r.floor) for r in rows if r.grid is not None and r.floor is not None
    )
    grid_level_pages: dict[tuple[str, int, float], set[int]] = {}
    for r in rows:
        if r.grid is not None:
            grid_level_pages.setdefault((r.grid, r.top_mm, round(r.area_m2, 4)), set()).add(r.page)
    for r in rows:
        if r.grid is None:
            if ungridded_counts[(r.top_mm, round(r.area_m2, 4))] > 1:
                excluded[str(r.page)] = "Возможный повтор плиты на той же отметке"
        else:
            if r.floor is not None and grid_floor_counts[(r.grid, r.floor)] > 1:
                excluded[str(r.page)] = "Повтор этажа в корпусе"
            elif len(grid_level_pages[(r.grid, r.top_mm, round(r.area_m2, 4))]) > 1:
                excluded[str(r.page)] = "Возможный повтор плиты на той же отметке"
    # При инверсии или пересечении по высоте нельзя выбирать из двух планов.
    # Исключаем обе страницы целиком, в том числе повторы типового этажа.
    ordered = sorted(
        (r for r in rows if r.floor is not None and r.grid and str(r.page) not in excluded),
        key=lambda r: (r.grid, r.floor),
    )
    for lower_row, upper_row in itertools.pairwise(ordered):
        if (
            lower_row.grid == upper_row.grid
            and lower_row.top_mm >= upper_row.top_mm - upper_row.thickness_mm
        ):
            for item in (lower_row, upper_row):
                excluded[str(item.page)] = "Конфликт высот соседних плит корпуса"
    # Опорный план мог не пройти проверку осей, повторов или полной модели.
    # Разрез не должен стать единственным основанием для назначения этажа.
    anchors = {
        (r.grid, r.floor): r.top_mm
        for r in rows
        if str(r.page) not in excluded and r.level_source in ("plan", "table")
    }
    for page in data.pages:
        ev = page.diagnostics.plan_evidence
        if not ev or not ev.section or str(page.page) in excluded:
            continue
        lo, hi = ev.section.anchor_floors
        lower = anchors.get((ev.section.grid, lo))
        upper = anchors.get((ev.section.grid, hi))
        if (
            lower is None
            or upper is None
            or not all(lower < z < upper for z in ev.tops_mm.values())
        ):
            excluded[str(page.page)] = "Нет двух опорных этажей для контрольного разреза"
    return [r for r in rows if str(r.page) not in excluded], excluded, review


async def estimate(
    session: AsyncSession,
    storage: ObjectStorage,
    project: Project,
    revision: DocumentRevision,
    job_id: UUID,
) -> CadSlabEstimateRead:
    await cad_monolith._check_current_revision(session, revision)
    latest = await cad_monolith.latest_job(
        session, workspace_id=project.workspace_id, project_id=project.id, revision_id=revision.id
    )
    job = await cad_monolith.published_masks(session, latest)
    if not job or job.id != job_id:
        raise DomainError(ErrorCode.CAD_RESULT_NOT_READY, "Обновите список томов")
    result = cad.current_result(job)
    sheets = await cad_monolith.list_revision_sheets(
        session, workspace_id=project.workspace_id, project_id=project.id, revision_id=revision.id
    )
    pages = [sheet.page_index for sheet in sheets.sheets]
    if (
        sheets.published_job_id != job_id
        or not pages
        or pages != result.get("processed_pages")
        or result.get("input_sha256") != revision.source_sha256
    ):
        raise DomainError(ErrorCode.CAD_RESULT_NOT_READY)
    auto = job.payload.get("stage_mode") == "auto_masks"
    sha = result.get("monolith_pages_sha256" if auto else "mask_inputs_sha256")
    if not isinstance(sha, str) or not re.fullmatch("[a-f0-9]{64}", sha):
        raise DomainError(ErrorCode.CAD_RESULT_NOT_READY)
    rows: list[CadBaseSlabRead] = []
    review_plans: list[CadBaseSlabRead] = []
    joints = None
    excluded: dict[str, str] = {}
    bundle = None
    if not auto:
        key = (
            f"workspaces/{project.workspace_id}/projects/{project.id}/revisions/{revision.id}"
            f"/cad_monolith/{job.id}/inputs.json"
        )
        if result.get("mask_inputs_key") != key:
            raise DomainError(ErrorCode.CAD_RESULT_NOT_READY)
        try:
            raw = await cad_monolith._read_storage_bytes(storage, key)
            bundle = await asyncio.to_thread(_snapshot, raw, sha, revision, pages)
            digest = (
                hashlib.sha256(bundle.slabs.model_dump_json().encode()).hexdigest()
                if bundle.slabs
                else None
            )
            if digest != result.get("slabs_sha256"):
                raise ValueError("Изменился срез плит")
        except (ValueError, ObjectNotFoundError) as exc:
            raise DomainError(ErrorCode.CAD_RESULT_NOT_READY, "Проверьте срез масок") from exc
        except StorageUnavailableError as exc:
            raise DomainError(ErrorCode.STORAGE_UNAVAILABLE) from exc
    if auto:
        try:
            raw = await cad_mask_site.auto_artifact(storage, job, revision.id, sha)
            models = {s.page_index for s in sheets.sheets if s.has_mask_3d and s.has_masks}
            document = await asyncio.to_thread(_document, raw, sha, pages)
            rows, excluded, review_plans = await asyncio.to_thread(plan_rows, document, models)
            if any(row.floor and row.level_source for row in rows):
                projected = await asyncio.to_thread(
                    cad_mask_site.project_floors, document, revision, sha, rows, excluded
                )
                if projected:
                    joints = await cad_floor_joints.automatic_prisms(session, projected)
        except (ValueError, ObjectNotFoundError) as exc:
            raise DomainError(ErrorCode.CAD_RESULT_NOT_READY, "Проверьте комплект масок") from exc
        except StorageUnavailableError as exc:
            raise DomainError(ErrorCode.STORAGE_UNAVAILABLE) from exc
    elif bundle and bundle.slabs:
        digest = result["slabs_sha256"]
        if not isinstance(digest, str) or not re.fullmatch("[a-f0-9]{64}", digest):
            raise DomainError(ErrorCode.CAD_RESULT_NOT_READY)
        preview = await cad_slab_preview.read(storage, project, revision, digest)
        try:
            joints = await cad_floor_joints.calculate(session, bundle, preview)
        except ValueError as exc:
            raise DomainError(ErrorCode.CAD_RESULT_NOT_READY, "Проверьте примыкания плит") from exc
        rows = [
            CadBaseSlabRead(
                page=int(f.view.split(".")[0]),
                view=f.view,
                grid=f.grid,
                floor=f.floor,
                top_mm=f.top_mm,
                thickness_mm=f.thickness_mm,
                holes=f.holes,
                area_m2=f.area_m2,
                volume_m3=f.volume_m3,
            )
            for f in preview.floors
        ]
        excluded = {view: "; ".join(reasons) for view, reasons in preview.excluded.items()}
        review_plans = _isolated_slabs(bundle)
        covered = {r.page for r in rows} | {int(v.split(".")[0]) for v in excluded}
        if not covered.issubset(pages):
            raise DomainError(ErrorCode.CAD_RESULT_NOT_READY)
        for page in pages:
            if page not in covered:
                excluded[str(page)] = "Нет плиты в поэтажном расчёте"
    elif bundle:
        models = {
            s.page_index for s in sheets.sheets if s.has_mask_3d and s.has_masks and s.has_axes
        }
        for plan in bundle.document.pages:
            candidate = (
                _line_candidate(plan, bundle.snapshot)
                if plan.page in models
                else "Проверьте модель и оси"
            )
            if isinstance(candidate, str):
                excluded[str(plan.page)] = candidate
            else:
                review_plans.append(candidate)
                excluded[str(plan.page)] = (
                    "Оценка по маске вне суммы: проверьте край плиты, шахты и лестничные проёмы"
                )
    return CadSlabEstimateRead(
        revision_id=revision.id,
        job_id=job_id,
        source_sha256=revision.source_sha256,
        inputs_sha256=sha,
        mode="floor_assembly"
        if (bundle and bundle.slabs) or (rows and all(r.floor is not None for r in rows))
        else "single_plan",
        accepted=False,
        rows=rows,
        excluded=excluded,
        subtotal_m3=math.fsum(r.volume_m3 for r in rows) if rows else None,
        joints=joints,
        review_plans=review_plans,
    )
