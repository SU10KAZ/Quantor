"""Задание `cad_mask_ifc`: черновая модель одного тома КР по маскам в IFC.

Модель собирает тот же сервис, что и маршрут просмотра (`cad_sheet_building.read`). Человек её не
принимал, поэтому задание, маршруты и ключ файла отделены от выгрузки принятой модели.
"""

from __future__ import annotations

import asyncio
import uuid
from functools import partial
from typing import Final

from pydantic import TypeAdapter, ValidationError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_mask_ifc import CadMaskIfcFileRead, CadMaskIfcRead, CadMaskIfcReport
from app.contracts.cad_model_ifc import CadModelIfcSkippedRead
from app.contracts.cad_slab_preview import SheetFrame
from app.core.config import Settings
from app.core.logging import get_logger
from app.domain import JobStatus, JobType
from app.errors import DomainError, ErrorCode
from app.models import Job, Project
from app.services import cad_mask_ifc, cad_model_ifc_job, cad_sheet_building
from app.services import jobs as jobs_service
from app.services import projects as projects_service
from app.storage.base import ObjectStorage
from app.storage.keys import cad_mask_ifc_key

log = get_logger(__name__)

FILE_NAME: Final = "model-preliminary.ifc"
EMPTY_MESSAGES: Final[dict[SheetFrame, str]] = {
    "building": "Выгружать нечего: на сетке здания по контурам не построено ни одной плиты и "
    "вертикали с отметкой",
    "volume": "Выгружать нечего: в своих осях тома по контурам не построено ни одной плиты и "
    "вертикали с отметкой",
}
_ACTIVE: Final = (JobStatus.QUEUED, JobStatus.RUNNING)
_REPORT: Final = "report"
_FRAME: Final[TypeAdapter[SheetFrame]] = TypeAdapter(SheetFrame)


async def schedule(
    session: AsyncSession,
    *,
    project: Project,
    revision_id: uuid.UUID,
    frame: SheetFrame,
    view_definition: str = cad_model_ifc_job.VIEW_COORDINATION,
) -> Job:
    """Ставит выгрузку тома; активная в той же системе координат и того же профиля возвращается.

    Проект под блокировкой: два запроса подряд не поставят два задания.
    """
    if view_definition not in (
        cad_model_ifc_job.VIEW_COORDINATION,
        cad_model_ifc_job.VIEW_REFERENCE_12,
    ):
        raise ValueError("unsupported_view_definition")
    await session.execute(select(Project.id).where(Project.id == project.id).with_for_update())
    active = await session.scalar(
        select(Job)
        .where(
            Job.job_type == JobType.CAD_MASK_IFC,
            Job.project_id == project.id,
            Job.payload["revision_id"].astext == str(revision_id),
            Job.payload["frame"].astext == frame,
            # Задания, поставленные до появления профиля, ключа не содержат.
            func.coalesce(
                Job.payload["view_definition"].astext, cad_model_ifc_job.VIEW_COORDINATION
            )
            == view_definition,
            Job.status.in_(_ACTIVE),
        )
        .order_by(Job.created_at.desc())
        .limit(1)
    )
    if active is not None:
        return active
    return await jobs_service.enqueue(
        session,
        job_type=JobType.CAD_MASK_IFC,
        workspace_id=project.workspace_id,
        project_id=project.id,
        payload={
            "project_id": str(project.id),
            "revision_id": str(revision_id),
            "frame": frame,
            "view_definition": view_definition,
        },
    )


async def latest(
    session: AsyncSession,
    project: Project,
    revision_id: uuid.UUID,
    frame: SheetFrame,
    *,
    status: JobStatus | None = None,
    view_definition: str | None = None,
) -> Job | None:
    """Последняя выгрузка тома в системе координат; без профиля - среди файлов всех профилей."""
    query = select(Job).where(
        Job.workspace_id == project.workspace_id,
        Job.project_id == project.id,
        Job.job_type == JobType.CAD_MASK_IFC,
        Job.payload["revision_id"].astext == str(revision_id),
        Job.payload["frame"].astext == frame,
    )
    if status is not None:
        query = query.where(Job.status == status)
    if view_definition is not None:
        # Как в `schedule`: задание без ключа профиля - CoordinationView.
        query = query.where(
            func.coalesce(
                Job.payload["view_definition"].astext, cad_model_ifc_job.VIEW_COORDINATION
            )
            == view_definition
        )
    job: Job | None = await session.scalar(
        query.order_by(Job.created_at.desc(), Job.id.desc()).limit(1)
    )
    return job


async def find(session: AsyncSession, project: Project, job_id: uuid.UUID) -> Job | None:
    job: Job | None = await session.scalar(
        select(Job).where(
            Job.id == job_id,
            Job.workspace_id == project.workspace_id,
            Job.project_id == project.id,
            Job.job_type == JobType.CAD_MASK_IFC,
        )
    )
    return job


def report_of(job: Job) -> CadMaskIfcReport | None:
    if job.status is not JobStatus.SUCCEEDED:
        return None
    try:
        return CadMaskIfcReport.model_validate(job.payload.get(_REPORT))
    except ValidationError:
        return None


async def _file_of(
    session: AsyncSession, project: Project, job: Job | None, *, include_verification: bool
) -> CadMaskIfcFileRead | None:
    report = None if job is None else report_of(job)
    if job is None or report is None:
        return None
    verification = None
    if include_verification:
        verification = await cad_model_ifc_job.find_verification(session, project, job)
    return CadMaskIfcFileRead(
        job_id=job.id,
        created_at=job.created_at,
        report=report,
        verification=(
            None if verification is None else cad_model_ifc_job._verification_of(verification)
        ),
    )


async def read(
    session: AsyncSession,
    project: Project,
    job: Job,
    revision_id: uuid.UUID,
    frame: SheetFrame,
    *,
    include_verification: bool = False,
) -> CadMaskIfcRead:
    """Состояние выгрузки тома и последний готовый файл её профиля: отказ повтора его не прячет."""
    ready = await latest(
        session,
        project,
        revision_id,
        frame,
        status=JobStatus.SUCCEEDED,
        view_definition=str(
            job.payload.get("view_definition") or cad_model_ifc_job.VIEW_COORDINATION
        ),
    )
    return CadMaskIfcRead(
        job_id=job.id,
        status=job.status,
        created_at=job.created_at,
        error_message=job.error_message,
        file=await _file_of(session, project, ready, include_verification=include_verification),
    )


async def _export(
    session: AsyncSession, job: Job, storage: ObjectStorage, settings: Settings
) -> CadMaskIfcReport:
    project = None
    if job.workspace_id is not None and job.project_id is not None:
        project = await projects_service.get_project(
            session, workspace_id=job.workspace_id, project_id=job.project_id
        )
    if project is None:
        raise DomainError(ErrorCode.NOT_FOUND, "Проект удалён или не найден")
    if not await cad_model_ifc_job.enabled(session, settings, project.workspace_id):
        raise DomainError(ErrorCode.CAD_MODEL_IFC_FAILED, "Выгрузка IFC выключена")
    revision_id = uuid.UUID(str(job.payload.get("revision_id")))
    frame = _FRAME.validate_python(job.payload.get("frame"))
    model = await cad_sheet_building.read(session, storage, project, revision_id)
    plan = await asyncio.to_thread(cad_mask_ifc.plan_masks, model, frame)
    if not plan.buildings:
        raise DomainError(ErrorCode.CAD_MODEL_IFC_EMPTY, EMPTY_MESSAGES[frame])
    view_definition = str(job.payload.get("view_definition") or cad_model_ifc_job.VIEW_COORDINATION)
    result, stored = await cad_model_ifc_job.write_ifc(
        storage,
        job,
        plan.buildings,
        project=project,
        key=cad_mask_ifc_key(project.id, job.id, job.attempt),
        filename=FILE_NAME,
        view_definition=view_definition,
        description=f"{cad_mask_ifc.PRELIMINARY}. Система координат: {plan.coordinates}",
        empty_message=EMPTY_MESSAGES[frame],
    )
    skipped = [
        CadModelIfcSkippedRead(building="", floor=item.where, reason=item.reason, count=item.count)
        for item in plan.skipped
    ]
    skipped.extend(
        CadModelIfcSkippedRead(building="", floor=name, reason=reason)
        for name, reason in result.skipped
    )
    return CadMaskIfcReport(
        revision_id=model.revision_id,
        masks_job_id=model.job_id,
        filename=model.filename,
        generator_version=model.generator_version,
        frame=plan.frame,
        grid_release_id=model.grid_release_id,
        views_total=plan.views_total,
        views_exported=plan.views_exported,
        storeys=plan.storeys,
        elements=dict(result.written),
        skipped=skipped,
        unmapped_kinds=list(result.unmapped_kinds),
        notes=list(plan.notes),
        slabs_m3=model.slabs_m3,
        verticals_m3=model.verticals_m3,
        beams_m3=model.beams_m3,
        size=stored.size,
        sha256=stored.sha256,
        view_definition=view_definition,
    )


async def _enqueue_verification(session: AsyncSession, job: Job, settings: Settings) -> None:
    """Ставит проверку файла этой попытки; уже поставленная не дублируется."""
    if job.project_id is None or job.workspace_id is None:
        return
    if not await cad_model_ifc_job.verify_enabled(session, settings, job.workspace_id):
        return
    report = report_of(job)
    if report is None:
        return
    active = await session.scalar(
        cad_model_ifc_job._verifications(job).where(Job.status.in_(_ACTIVE)).limit(1)
    )
    if active is not None:
        return
    await jobs_service.enqueue(
        session,
        job_type=JobType.CAD_IFC_VERIFY,
        workspace_id=job.workspace_id,
        project_id=job.project_id,
        idempotency_key=f"cad_ifc_verify:{job.id}:{job.attempt}",
        payload={
            "project_id": str(job.project_id),
            "export_job_id": str(job.id),
            "export_attempt": job.attempt,
            "ifc_key": cad_mask_ifc_key(job.project_id, job.id, job.attempt),
            "ifc_sha256": report.sha256,
            "view_definition": report.view_definition,
        },
    )


async def execute_cad_mask_ifc(
    session: AsyncSession, job: Job, storage: ObjectStorage, settings: Settings
) -> Job:
    """Тело задания. Неготовый том - отказ с текстом сборки модели, прежние файлы остаются."""
    finished = await cad_model_ifc_job.run_export(
        session,
        job,
        partial(_export, session, job, storage, settings),
        stage="mask_ifc",
        event="cad_mask_ifc_failed",
    )
    if finished.status is JobStatus.SUCCEEDED:
        # Выгрузка уже зафиксирована. Сбой очереди проверки не отменяет выдачу файла.
        job_id = finished.id
        try:
            await _enqueue_verification(session, finished, settings)
            await session.commit()
        except Exception as error:
            log.warning(
                "cad_ifc_verify_enqueue_failed", job_id=str(job_id), error_type=type(error).__name__
            )
            await session.rollback()
            await session.refresh(finished)
    return finished
