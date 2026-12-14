"""Подбор томов и диагностические объёмы базовых плит одной публикации КР."""

from __future__ import annotations

import asyncio
import hashlib
import math
import re
from collections import Counter
from uuid import UUID

from pydantic import TypeAdapter
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_monolith import MonolithPageFile, MonolithPagesFile
from app.contracts.cad_slab_preview import (
    CadBaseSlabRead,
    CadMonolithVolumeRead,
    CadSlabEstimateRead,
)
from app.domain import JobStatus, JobType
from app.errors import DomainError, ErrorCode
from app.models import CadMonolithSheet, Document, DocumentRevision, Job, Project
from app.services import cad, cad_monolith, cad_slab_preview, sheet_passports
from app.storage.base import ObjectNotFoundError, ObjectStorage, StorageUnavailableError

_KR = re.compile(r"(?<![а-яa-z])(?:кр|kr|кж|kzh)(?:\d+)?(?![а-яa-z])|конструктивные решения", re.I)
_PARTS = TypeAdapter(list[cad_slab_preview.Part])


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
                suggested=bool(
                    _KR.search(doc.discipline or "")
                    if doc.discipline
                    else _KR.search(f"{doc.display_name} {rev.source_filename}")
                ),
                can_start=not active and not count and not published,
                status=job.status.value if job else None,
                published_job_id=published.id if published else None,
                sheet_count=count,
            )
        )
    return result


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
    scale = diag.view_scales.get(str(roi))
    if (
        not scale
        or not scale.confirmed
        or scale.source != "dimension_chains"
        or not scale.mm_per_pt
        or not 0 < scale.mm_per_pt <= 100000
    ):
        return "Нет проверенного масштаба вида"
    if marks.unmatched or len(marks.frames) != 1 or marks.frames[0].element_id != slab.id:
        return "Проверьте привязку всех марок и зоны толщины"
    frame = marks.frames[0]
    if marks.title_levels_mm != [frame.top_mm]:
        return "Отметка марки не подтверждена заголовком"
    if "фрагмент" in (page.sheet.title or "").casefold():
        return "Требуется проверка стыков фрагментов"
    try:
        (rings,) = _PARTS.validate_python(slab.polygons_pt)
        areas = [cad_slab_preview._area(ring) for ring in rings]
        net = (areas[0] - math.fsum(areas[1:])) * scale.mm_per_pt**2 / 1e6
    except ValueError:
        return "Проверьте кольца плиты"
    if not math.isfinite(net) or net <= 0:
        return "Проверьте площадь плиты"
    return CadBaseSlabRead(
        page=page.page,
        view=view,
        grid=None,
        floor=None,
        top_mm=frame.top_mm,
        thickness_mm=frame.thickness_mm,
        holes=len(rings) - 1,
        area_m2=net,
        volume_m3=net * frame.thickness_mm / 1000,
    )


def _plans(
    raw: bytes, sha: str, pages: list[int], models: set[int]
) -> tuple[list[CadBaseSlabRead], dict[str, str]]:
    if hashlib.sha256(raw).hexdigest() != sha:
        raise ValueError("Повреждён комплект масок")
    data = MonolithPagesFile.model_validate_json(raw)
    if sorted(p.page for p in data.pages) != pages:
        raise ValueError("Изменился состав листов")
    rows = []
    excluded = {}
    for page in data.pages:
        row = _single(page) if page.page in models else "Нет модели листа"
        if isinstance(row, str):
            excluded[str(page.page)] = row
        else:
            rows.append(row)
    # Совпадение отметки и площади — повод проверить повтор, а не выбрать один лист.
    keys = [(r.top_mm, round(r.area_m2, 4)) for r in rows]
    counts = Counter(keys)
    for r, key in zip(rows, keys, strict=True):
        if counts[key] > 1:
            excluded[str(r.page)] = "Возможный повтор плиты на той же отметке"
    return [r for r in rows if str(r.page) not in excluded], excluded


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
    excluded: dict[str, str] = {}
    if auto:
        name = cad_monolith.MONOLITH_PAGES_JSON
        artifact = cad.find_artifact(job, name)
        key = cad.artifact_storage_key(revision.id, job.id, job.attempt, name)
        if not artifact or artifact.get("key") != key or artifact.get("sha256") != sha:
            raise DomainError(ErrorCode.CAD_RESULT_NOT_READY)
        try:
            raw = await cad_monolith._read_storage_bytes(storage, key)
            models = {s.page_index for s in sheets.sheets if s.has_mask_3d and s.has_masks}
            rows, excluded = await asyncio.to_thread(_plans, raw, sha, pages, models)
        except (ValueError, ObjectNotFoundError) as exc:
            raise DomainError(ErrorCode.CAD_RESULT_NOT_READY, "Проверьте комплект масок") from exc
        except StorageUnavailableError as exc:
            raise DomainError(ErrorCode.STORAGE_UNAVAILABLE) from exc
    elif result.get("slabs_sha256"):
        digest = result["slabs_sha256"]
        if not isinstance(digest, str) or not re.fullmatch("[a-f0-9]{64}", digest):
            raise DomainError(ErrorCode.CAD_RESULT_NOT_READY)
        preview = await cad_slab_preview.read(storage, project, revision, digest)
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
        covered = {r.page for r in rows} | {int(v.split(".")[0]) for v in excluded}
        if not covered.issubset(pages):
            raise DomainError(ErrorCode.CAD_RESULT_NOT_READY)
        for page in pages:
            if page not in covered:
                excluded[str(page)] = "Нет плиты в поэтажном расчёте"
    else:
        excluded = {str(n): "Нет проверенных толщин и отметок для сборки" for n in pages}
    return CadSlabEstimateRead(
        revision_id=revision.id,
        job_id=job_id,
        source_sha256=revision.source_sha256,
        inputs_sha256=sha,
        mode="single_plan" if auto else "floor_assembly",
        accepted=False,
        rows=rows,
        excluded=excluded,
        subtotal_m3=math.fsum(r.volume_m3 for r in rows) if rows else None,
    )
