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

from app.contracts.cad_monolith import (
    MonolithElementFile,
    MonolithPageFile,
    MonolithPagesFile,
    MonolithPlanEvidence,
)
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
    cad_sheet_volumes,
    cad_slab_preview,
    sheet_passports,
)
from app.services.document_sections import is_text_volume
from app.storage.base import ObjectNotFoundError, ObjectStorage, StorageUnavailableError

_KR = re.compile(r"(?<![а-яa-z])(?:кр|kr|кж|kzh)(?:\d+)?(?![а-яa-z])|конструктивные решения", re.I)
_PARTS = TypeAdapter(list[cad_slab_preview.Part])


def _suggested(discipline: str | None, name: str, filename: str) -> bool:
    title = f"{name} {filename}"
    return bool(_KR.search((discipline or "").strip() or title) and not is_text_volume(title))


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
                suggested=doc.include_in_calc_override is not False
                and _suggested(doc.discipline, doc.display_name, rev.source_filename),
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
        and not e.engine_part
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


def _line_levels(ev: MonolithPlanEvidence, title: str, values: list[int]) -> bool:
    """Проверяем строки после загрузки артефакта, включая середину сокращённого диапазона."""
    from app.services.cad_site_passport import floors

    marks = [
        int(sign.replace("−", "-") + whole + fraction)
        for sign, whole, fraction in re.findall(r"([+−-])(\d{1,3})[.,](\d{3})(?!\d)", title)
    ]
    abbreviated = len(values) > 2 and re.search(r"\.\.\.|…", title)
    # «Схема … 14 этажа» отметки не называет: у одной плиты её подтверждает марка на плане.
    unnamed = len(values) == 1 and not marks and "отм" not in title.casefold()
    if (
        ev.source != ("table" if len(values) > 1 else "plan")
        or ev.floors != floors(title)
        or not (unnamed or marks == ([values[0], values[-1]] if abbreviated else values))
        or len(ev.labels_pt) != 1
        or [row.top_mm for row in ev.line_rows] != values
    ):
        return False
    x, previous, right, bottom = ev.labels_pt[0]
    height = bottom - previous
    if x >= right or height <= 0:
        return False
    for floor, row in zip(ev.floors, ev.line_rows, strict=True):
        left, top, end, base = row.bounds_pt
        if (
            left >= end
            or base <= top
            or not x <= (left + end) / 2 <= right
            or not 0.6 * height <= previous - top <= 1.8 * height
        ):
            return False
        if row.labels or len(values) > 1:
            if len(row.labels) != 1:
                return False
            number, (a, y, b, v) = row.labels[0]
            if (
                number != floor
                or a >= b
                or y >= v
                or not 0 <= left - b <= 2 * height
                or abs(y - top) >= 0.4 * height
            ):
                return False
        previous = top
    return True


def _line_holes(page: MonolithPageFile, slab: MonolithElementFile) -> bool:
    """Один вырез на внутреннее кольцо. Начало и направление обхода могут различаться."""
    rings = slab.polygons_pt[0]
    reported = [p for e in page.elements if e.element_class == "slab_hole" for p in e.polygons_pt]
    if not rings or len(rings) != len(reported) + 1 or any(len(p) != 1 for p in reported):
        return False

    def edges(ring: list[list[float]]) -> tuple[tuple[tuple[float, ...], ...], ...]:
        return tuple(
            sorted(tuple(sorted((tuple(a), tuple(b)))) for a, b in itertools.pairwise(ring))
        )

    if any(
        len(r) < 4 or r[0] != r[-1] or any(len(pt) != 2 for pt in r)
        for r in [*rings, *(p[0] for p in reported)]
    ):
        return False
    holes = {edges(r) for r in rings[1:]}
    return len(holes) == len(reported) and holes == {edges(p[0]) for p in reported}


def _part_interior(x: float, y: float, rings: list[list[list[float]]]) -> bool | None:
    """Внутри части без вырезов; на кромке любого кольца или при дефекте — неопределённо."""
    if not rings:
        return None
    for index, ring in enumerate(rings):
        if len(ring) < 4 or ring[0] != ring[-1] or any(len(pt) != 2 for pt in ring):
            return None
        inside = False
        for (u, v), (s, t) in itertools.pairwise(ring):
            cross = (s - u) * (y - v) - (t - v) * (x - u)
            if cross == 0 and min(u, s) <= x <= max(u, s) and min(v, t) <= y <= max(v, t):
                return None
            if (v > y) != (t > y) and (cross > 0) == (t > v):
                inside = not inside
        if inside != (index == 0):
            return False
    return True


def _label_in_slab(
    page: MonolithPageFile, slab: MonolithElementFile, ev: MonolithPlanEvidence
) -> bool:
    """Центр в PDF должен быть строго в плите и строго вне остальных масок марки."""
    a, b, c, d = ev.labels_pt[0]
    x, y = (a + c) / 2, (b + d) / 2
    if page.diagnostics.rotation == 90:
        x, y = y, page.diagnostics.page_size_pt[0] - x
    if _part_interior(x, y, slab.polygons_pt[0]) is not True:
        return False
    # Как в monolith_line_views.bind: проверяем и старые публикации без depth_groups.
    return all(
        _part_interior(x, y, part) is False
        for element in page.elements
        if element.element_class in {"slab_hole", "stairs", "review", "zone", "unresolved_zone"}
        and not element.engine_part
        for part in element.polygons_pt
    )


def _level_table(ev: MonolithPlanEvidence, title: str, values: list[int]) -> bool:
    """«Ведомость отметок»: строка на каждый этаж заголовка, верх минус низ — толщина марки."""
    from app.services.cad_site_passport import floors

    rows = ev.level_table
    if (
        ev.source != ("table" if len(values) > 1 else "plan")
        or "отм" in title.casefold()
        or not ev.floors
        or ev.floors != floors(title)
        or [row.floor for row in rows] != ev.floors
        or [row.top_mm for row in rows] != values
        or any([row.top_mm - row.bottom_mm] != ev.thickness_mm for row in rows)
    ):
        return False
    for row in rows:
        number, top, low = row.floor_pt, row.top_pt, row.bottom_pt
        height = top[3] - top[1]
        if (
            any(a >= c or b >= d for a, b, c, d in (number, top, low))
            or not number[2] < top[0] < top[2] < low[0]
            or max(abs(number[1] - top[1]), abs(low[1] - top[1])) >= 0.4 * height
        ):
            return False
    return all(a.top_pt[3] <= b.top_pt[1] + 1 for a, b in itertools.pairwise(rows))


def _line_columns(
    page: MonolithPageFile, slab: MonolithElementFile, ev: MonolithPlanEvidence, values: list[int]
) -> bool:
    title = page.sheet.title or ""
    if not ev.depth_groups:
        return _line_levels(ev, title, values) and _label_in_slab(page, slab, ev)
    if (
        [g.bounds_pt for g in ev.depth_groups] != ev.labels_pt
        or len(set(ev.labels_pt)) != len(ev.labels_pt)
        or ev.line_rows != (ev.depth_groups[0].rows if len(ev.depth_groups) == 1 else [])
    ):
        return False
    if ev.level_table:
        return _level_table(ev, title, values) and all(
            group.owners == [slab.id]
            and [group.thickness_mm] == ev.thickness_mm
            and not group.nearby
            and not group.rows
            and _label_in_slab(page, slab, ev.model_copy(update={"labels_pt": [group.bounds_pt]}))
            for group in ev.depth_groups
        )
    used: set[tuple[float, ...]] = set()
    used_labels: set[tuple[float, ...]] = set()
    for group in ev.depth_groups:
        column = ev.model_copy(update={"labels_pt": [group.bounds_pt], "line_rows": group.rows})
        if (
            group.owners != [slab.id]
            or [group.thickness_mm] != ev.thickness_mm
            or len(group.nearby) != 1
            or not group.rows
            or group.nearby[0].bounds_pt != group.rows[0].bounds_pt
            or group.nearby[0].top_mm != group.rows[0].top_mm
            or not _line_levels(column, title, values)
            or not _label_in_slab(page, slab, column)
        ):
            return False
        for row in group.rows:
            if row.bounds_pt in used:
                return False
            used.add(row.bounds_pt)
            for _, bounds in row.labels:
                if bounds in used_labels:
                    return False
                used_labels.add(bounds)
    return True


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
    if page.sheet.mode == "vector_hatch":
        axes = page.axes
        if (
            diag.line_warning
            or page.sheet.kind != "combined"
            or diag.rotation not in (0, 90)
            or len(diag.page_size_pt) != 2
            or not axes
            or axes != cand.axes
            or axes != cand.building_axes[grid]
            or axes.rotation_deg not in (0, 90)
            or min(len(set(axes.x_pt.values())), len(set(axes.y_pt.values()))) < 3
            or set(cand.line_confirmed_marks) != axes.x_pt.keys() | axes.y_pt.keys()
            or not page.scale
            or page.scale.engine_status != "dimension_checks_passed"
            or page.scale.source != "axis_grid"
            or not any(e.element_class in cad_mask_site.VERTICAL_CLASSES for e in page.elements)
            or any(
                e.details.get("view") != view
                or e.details.get("roi") != cand.roi
                or not e.polygons_pt
                or e.details.get("outside")
                or e.details.get("vertical_overlap")
                or e.details.get("dimension_conflict")
                or diag.vertical_classes.get(e.id, {}).get("kind") == "perimeter_review"
                or e.element_class
                not in cad_mask_site.VERTICAL_CLASSES | {"slab", "slab_hole", "stairs"}
                for e in page.elements
                if not e.engine_part
            )
        ):
            return [], [], "Проверьте сетку и полноту линейного плана"
    if len(slabs) != 1 or len(slabs[0].polygons_pt) != 1:
        return [], [], "Несколько частей плиты: проверьте стыки и зоны"
    slab = slabs[0]
    if page.sheet.mode == "vector_hatch" and not _line_holes(page, slab):
        return [], [], "Вырезы не совпадают с внутренними кольцами линейной плиты"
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
    if page.sheet.mode == "vector_hatch" and not _line_columns(page, slab, ev, level_values):
        return [], [], "Не подтверждены строки этажей и отметок линейного плана"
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
        elif page.sheet.mode == "vector_hatch" and not page.diagnostics.region_candidates:
            excluded[str(page.page)] = (
                "Нет проверенного периметра линейного плана"
                if page.diagnostics.line_warning
                else "Нет единственной проверенной сетки линейного плана"
            )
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
    sheet_volumes = None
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
            raise DomainError(
                ErrorCode.CAD_RESULT_NOT_READY,
                "Проверьте контуры КР: обновите страницу или повторите расчёт тома",
            ) from exc
        except StorageUnavailableError as exc:
            raise DomainError(ErrorCode.STORAGE_UNAVAILABLE) from exc
    if auto:
        try:
            raw = await cad_mask_site.auto_artifact(storage, job, revision.id, sha)
            models = {s.page_index for s in sheets.sheets if s.has_mask_3d and s.has_masks}
            document = await asyncio.to_thread(_document, raw, sha, pages)
            rows, excluded, review_plans = await asyncio.to_thread(plan_rows, document, models)
            from app.services import cad_beam_model, cad_sheet_building, cad_sheet_grid

            masked = {s.page_index for s in sheets.sheets if s.has_masks}
            planned = {s.page_index for s in sheets.sheets if s.has_plan_region}
            model = None
            async with cad_beam_model.source(storage, revision, document) as pdf_path:
                if pdf_path:
                    grid, grid_note = await cad_sheet_grid.active(session, storage, project)
                    model = await asyncio.to_thread(
                        cad_sheet_building.assemble,
                        document,
                        masked,
                        revision=revision,
                        job_id=job.id,
                        masks_sha256=sha,
                        planned=planned,
                        grid=grid,
                        grid_note=grid_note,
                        pdf_path=pdf_path,
                    )
            sheet_volumes = await asyncio.to_thread(
                cad_sheet_volumes.calculate, document, sha, masked, planned, model=model
            )
            if any(row.floor and row.level_source for row in rows):
                projected = await asyncio.to_thread(
                    cad_mask_site.project_floors, document, revision, sha, rows, excluded
                )
                if projected:
                    joints = await cad_floor_joints.automatic_prisms(session, projected)
        except (ValueError, ObjectNotFoundError) as exc:
            raise DomainError(
                ErrorCode.CAD_RESULT_NOT_READY,
                "Проверьте контуры КР: обновите страницу или повторите расчёт тома",
            ) from exc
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
                    "Оценка по контуру вне суммы: проверьте край плиты, шахты и лестничные проёмы"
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
        sheet_volumes=sheet_volumes,
    )
