"""Задание `cad_model_ifc`: модель «Здания» в IFC (ADR-0071).

Основной исполнитель собирает «Здание» тем же сервисом, что и маршрут просмотра, берёт только виды с
действующим одобрением человека, пишет IFC текстом и кладёт файл в объектное хранилище. Модель при
этом не меняется: выгрузка только читает.
"""

from __future__ import annotations

import asyncio
import tempfile
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from datetime import UTC, datetime
from functools import partial
from typing import IO, Final

from pydantic import BaseModel, ValidationError
from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_building3d import CadBuilding3dRead
from app.contracts.cad_model_ifc import (
    CadModelIfcFileRead,
    CadModelIfcRead,
    CadModelIfcReport,
    CadModelIfcSkippedRead,
    CadModelIfcVerificationRead,
)
from app.core.config import Settings
from app.core.logging import get_logger
from app.domain import JobStatus, JobType
from app.errors import MESSAGES, DomainError, ErrorCode
from app.models import CadRemark, Job, Project
from app.services import cad as cad_service
from app.services import (
    cad_building3d_assembly,
    cad_facades_ifc,
    cad_mep,
    cad_model_ifc,
    cad_project_context,
    feature_flags,
    model_ifc,
)
from app.services import jobs as jobs_service
from app.services import projects as projects_service
from app.storage.base import ObjectStorage, StorageUnavailableError, StoredObject
from app.storage.keys import model_ifc_key

log = get_logger(__name__)

IFC_MEDIA_TYPE: Final = "application/x-step"
REPORT_MEDIA_TYPE: Final = "text/html; charset=utf-8"
FEATURE: Final = "cad.ifc_export"
FEATURE_REFERENCE_VIEW: Final = "cad.ifc_reference_view"
FEATURE_AR_ELEMENTS: Final = "cad.ifc_ar_elements"
FEATURE_VERIFY: Final = "cad.ifc_verify"
VIEW_COORDINATION: Final = "CoordinationView"
VIEW_REFERENCE_12: Final = "ReferenceView_V1.2"
_ACTIVE: Final = (JobStatus.QUEUED, JobStatus.RUNNING)
_REPORT: Final = "report"
_CHUNK: Final = 1024 * 1024
# До этого размера файл держится в памяти, дальше - на диске исполнителя.
_SPOOL: Final = 8 * 1024 * 1024
# Предупреждения «Здания», из-за которых в файле меньше, чем в документации.
_SCOPE_WARNINGS: Final = frozenset(
    {
        "floor_fragment_dropped",
        "floor_missing",
        "floor_previous_run",
        "walls_invalid",
        "walls_not_ready",
        "walls_truncated",
        "walls_unreadable",
    }
)
_SCOPE_NOTES_MAX: Final = 30


async def _walls_finished(
    session: AsyncSession, project_id: uuid.UUID, parents: set[uuid.UUID]
) -> dict[cad_model_ifc.SheetKey, datetime | None]:
    """Когда посчитаны конструкции листов: то же новейшее успешное задание, что берёт «Здание»."""
    result: dict[cad_model_ifc.SheetKey, datetime | None] = {}
    rows = await session.execute(
        select(Job.payload, Job.finished_at)
        .where(
            Job.project_id == project_id,
            Job.job_type == JobType.CAD_WALLS,
            Job.status == JobStatus.SUCCEEDED,
            Job.payload["parent_job_id"].astext.in_([str(item) for item in parents]),
        )
        .order_by(Job.created_at.desc(), Job.id)
    )
    for payload, finished_at in rows.tuples():
        page, view = payload.get("page_index"), payload.get("view")
        if type(page) is int and type(view) is int:
            result.setdefault((uuid.UUID(payload["parent_job_id"]), page, view), finished_at)
    return result


async def load_approvals(
    session: AsyncSession, building: CadBuilding3dRead, project_id: uuid.UUID
) -> dict[cad_model_ifc.SheetKey, cad_model_ifc.ViewApproval]:
    """Действующие одобрения видов «Здания» на текущем прогоне листа и что было после них."""
    ids = {floor.job_id for floor in building.floors}
    if not ids:
        return {}
    jobs = list(await session.scalars(select(Job).where(Job.id.in_(ids))))
    attempts = {job.id: cad_service.result_of(job).get("attempt") for job in jobs}
    state = await cad_mep.load_state(session, jobs)
    walls = await _walls_finished(session, project_id, ids)
    remarks = await session.execute(
        select(CadRemark.job_id, CadRemark.attempt, CadRemark.page_index, CadRemark.view)
        .where(CadRemark.job_id.in_(ids), CadRemark.status == "open")
        .distinct()
    )
    open_remarks = set(remarks.tuples())
    result: dict[cad_model_ifc.SheetKey, cad_model_ifc.ViewApproval] = {}
    for (job_id, attempt, page_index, view), row in state.approvals.items():
        # Одобрение прежней попытки к нынешним конструкциям не относится.
        if attempts.get(job_id) != attempt:
            continue
        decision = row[0]
        decided_at = state.carried_at.get(decision.id, decision.decided_at)
        finished_at = walls.get((job_id, page_index, view))
        result[(job_id, page_index, view)] = cad_model_ifc.ViewApproval(
            id=decision.id,
            walls_newer=finished_at is not None and finished_at > decided_at,
            open_remarks=(job_id, attempt, page_index, view) in open_remarks,
        )
    return result


async def _flags_enabled(
    session: AsyncSession, settings: Settings, workspace_id: uuid.UUID, *extra: str
) -> bool:
    flags = await feature_flags.evaluate_all(
        session, settings, feature_flags.EvaluationContext(workspace_id=workspace_id)
    )
    return all(flags[key].value for key in ("cad.export", FEATURE, *extra))


async def enabled(session: AsyncSession, settings: Settings, workspace_id: uuid.UUID) -> bool:
    return await _flags_enabled(session, settings, workspace_id)


async def export_flags(
    session: AsyncSession,
    settings: Settings,
    workspace_id: uuid.UUID,
    *,
    require_enabled: bool = False,
) -> tuple[str, bool]:
    """Доступ, профиль и проверка выгрузки по одному снимку флагов пространства."""
    flags = await feature_flags.evaluate_all(
        session, settings, feature_flags.EvaluationContext(workspace_id=workspace_id)
    )
    if not all(flags[key].value for key in ("cad.export", FEATURE)):
        if require_enabled:
            raise DomainError(ErrorCode.FEATURE_DISABLED)
        return VIEW_COORDINATION, False
    view = VIEW_REFERENCE_12 if flags[FEATURE_REFERENCE_VIEW].value else VIEW_COORDINATION
    return view, flags[FEATURE_VERIFY].value


async def reference_view_enabled(
    session: AsyncSession, settings: Settings, workspace_id: uuid.UUID
) -> bool:
    return await _flags_enabled(session, settings, workspace_id, FEATURE_REFERENCE_VIEW)


async def verify_enabled(
    session: AsyncSession, settings: Settings, workspace_id: uuid.UUID
) -> bool:
    return await _flags_enabled(session, settings, workspace_id, FEATURE_VERIFY)


async def schedule(
    session: AsyncSession, *, project: Project, view_definition: str = VIEW_COORDINATION
) -> Job:
    """Под блокировкой проекта повторно используем только задание того же профиля."""
    if view_definition not in (VIEW_COORDINATION, VIEW_REFERENCE_12):
        raise ValueError("unsupported_view_definition")
    await session.execute(select(Project.id).where(Project.id == project.id).with_for_update())
    active = await session.scalar(
        select(Job)
        .where(
            Job.job_type == JobType.CAD_MODEL_IFC,
            Job.project_id == project.id,
            func.coalesce(Job.payload["view_definition"].astext, VIEW_COORDINATION)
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
        job_type=JobType.CAD_MODEL_IFC,
        workspace_id=project.workspace_id,
        project_id=project.id,
        payload={"project_id": str(project.id), "view_definition": view_definition},
    )


async def latest(
    session: AsyncSession, project: Project, *, status: JobStatus | None = None
) -> Job | None:
    query = select(Job).where(
        Job.workspace_id == project.workspace_id,
        Job.project_id == project.id,
        Job.job_type == JobType.CAD_MODEL_IFC,
    )
    if status is not None:
        query = query.where(Job.status == status)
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
            Job.job_type == JobType.CAD_MODEL_IFC,
        )
    )
    return job


def report_of(job: Job) -> CadModelIfcReport | None:
    if job.status is not JobStatus.SUCCEEDED:
        return None
    try:
        return CadModelIfcReport.model_validate(job.payload.get(_REPORT))
    except ValidationError:
        return None


def _verifications(export_job: Job) -> Select[tuple[Job]]:
    return select(Job).where(
        Job.workspace_id == export_job.workspace_id,
        Job.project_id == export_job.project_id,
        Job.job_type == JobType.CAD_IFC_VERIFY,
        Job.payload.contains(
            {"export_job_id": str(export_job.id), "export_attempt": export_job.attempt}
        ),
    )


async def find_verification(session: AsyncSession, project: Project, export_job: Job) -> Job | None:
    if export_job.workspace_id != project.workspace_id or export_job.project_id != project.id:
        return None
    job: Job | None = await session.scalar(
        _verifications(export_job).order_by(Job.created_at.desc(), Job.id.desc()).limit(1)
    )
    return job


def _verification_of(job: Job) -> CadModelIfcVerificationRead:
    summary = job.payload if job.status is JobStatus.SUCCEEDED else {}
    return CadModelIfcVerificationRead.model_validate(
        {
            **summary,
            "job_id": job.id,
            "status": job.status,
            "created_at": job.created_at,
            "finished_at": job.finished_at,
            "error_message": job.error_message,
        }
    )


async def _file_of(
    session: AsyncSession, project: Project, job: Job | None
) -> CadModelIfcFileRead | None:
    report = None if job is None else report_of(job)
    if job is None or report is None:
        return None
    verification = await find_verification(session, project, job)
    return CadModelIfcFileRead(
        job_id=job.id,
        created_at=job.created_at,
        report=report,
        verification=None if verification is None else _verification_of(verification),
    )


async def read(session: AsyncSession, project: Project, job: Job) -> CadModelIfcRead:
    """Состояние последней выгрузки и последний готовый файл: отказ повтора его не прячет."""
    ready = await latest(session, project, status=JobStatus.SUCCEEDED)
    return CadModelIfcRead(
        job_id=job.id,
        status=job.status,
        created_at=job.created_at,
        error_message=job.error_message,
        file=await _file_of(session, project, ready),
    )


def _grid_notes(buildings: Sequence[str]) -> list[str]:
    return [f"Без сетки осей: {', '.join(buildings)}."] if buildings else []


def _scope_notes(building: CadBuilding3dRead) -> list[str]:
    """Чего нет в самом «Здании»: без этого «этажей N из N» обещало бы полный файл."""
    lost = [item.message for item in building.warnings if item.code in _SCOPE_WARNINGS]
    notes = lost[:_SCOPE_NOTES_MAX]
    if len(lost) > _SCOPE_NOTES_MAX:
        notes.append(f"И ещё предупреждений о составе здания: {len(lost) - _SCOPE_NOTES_MAX}.")
    if building.service_sheets:
        notes.append(f"Листов вне стопки этажей, в файл не идут: {len(building.service_sheets)}.")
    return notes


async def _chunks(source: IO[bytes]) -> AsyncIterator[bytes]:
    while chunk := await asyncio.to_thread(source.read, _CHUNK):
        yield chunk


async def _hold(session: AsyncSession, job: Job) -> None:
    """Задание ещё наше: иначе отмена или чужая попытка затёрлись бы нашим успехом."""
    owned = await session.scalar(
        select(Job.id)
        .where(
            Job.id == job.id,
            Job.status == JobStatus.RUNNING,
            Job.worker_id == job.worker_id,
            Job.attempt == job.attempt,
        )
        .with_for_update()
    )
    if owned is None:
        raise DomainError(ErrorCode.JOB_LEASE_LOST)


async def write_ifc(
    storage: ObjectStorage,
    job: Job,
    buildings: Sequence[model_ifc.ModelBuilding],
    *,
    project: Project,
    key: str,
    filename: str,
    view_definition: str = VIEW_COORDINATION,
    include_facades: bool = False,
    description: str = model_ifc.DEFAULT_DESCRIPTION,
    empty_message: str | None = None,
) -> tuple[model_ifc.ModelIfc, StoredObject]:
    """Пишет IFC и кладёт его в хранилище. Ни одного элемента - отказ `CAD_MODEL_IFC_EMPTY`."""
    with tempfile.SpooledTemporaryFile(max_size=_SPOOL) as target:
        result = await asyncio.to_thread(
            model_ifc.model_ifc,
            buildings,
            target,
            project_id=project.id,
            project_name=project.name,
            moment=datetime.now(UTC),
            description=description,
            file_name=filename,
            view_definition=view_definition,
            include_facades=include_facades,
        )
        if not result.written:
            raise DomainError(ErrorCode.CAD_MODEL_IFC_EMPTY, empty_message)
        await asyncio.to_thread(target.seek, 0)
        try:
            stored = await storage.put_stream(
                key,
                _chunks(target),
                content_type=IFC_MEDIA_TYPE,
                original_filename=filename,
                metadata={"project-id": str(project.id), "job-id": str(job.id)},
            )
        except StorageUnavailableError as error:
            raise DomainError(ErrorCode.STORAGE_UNAVAILABLE) from error
    return result, stored


async def _facade_panels(
    session: AsyncSession, storage: ObjectStorage, project: Project
) -> cad_facades_ifc.FacadePanels:
    # Автоматические привязки вычисляются при чтении ведомости и в БД не сохраняются.
    from app.api.v1.cad_vor_collect import accepted_facades

    data = await accepted_facades(session, storage, project)
    return cad_facades_ifc.FacadePanels.combine(
        *(
            cad_facades_ifc.build_facade_panels(
                item.view,
                item.binding,
                revision_id=item.revision_id,
                legend_items=item.legend_items,
            )
            for item in data
        )
    )


async def _export(
    session: AsyncSession, job: Job, storage: ObjectStorage, settings: Settings
) -> CadModelIfcReport:
    project = None
    if job.workspace_id is not None and job.project_id is not None:
        project = await projects_service.get_project(
            session, workspace_id=job.workspace_id, project_id=job.project_id
        )
    if project is None:
        raise DomainError(ErrorCode.NOT_FOUND, "Проект удалён или не найден")
    flags = await feature_flags.as_mapping(
        session, settings, feature_flags.EvaluationContext(workspace_id=project.workspace_id)
    )
    if not flags["cad.export"] or not flags[FEATURE]:
        raise DomainError(ErrorCode.CAD_MODEL_IFC_FAILED, "Выгрузка IFC выключена")
    building = await cad_building3d_assembly.build_building3d(
        session,
        storage,
        workspace_id=project.workspace_id,
        project_id=project.id,
        include_walls=True,
    )
    approvals = await load_approvals(session, building, project.id)
    if not approvals:
        raise DomainError(ErrorCode.CAD_MODEL_IFC_EMPTY)
    # Та же сетка, что в координационном файле базы: оси двух файлов обязаны совпадать.
    grid, _frames = await cad_project_context.live_coordination_and_frames(
        session,
        storage,
        workspace_id=project.workspace_id,
        project_id=project.id,
        building=building,
        build_grid=True,
    )
    coordination = None if grid is None else grid.coordination
    groups = [] if coordination is None else coordination.groups
    view_definition = job.payload.get("view_definition") or VIEW_COORDINATION
    include_facades = view_definition == VIEW_REFERENCE_12 and cad_model_ifc.facades_enabled(flags)
    plan = cad_model_ifc.plan_model(
        building,
        approvals,
        {group.group_key: group.axes for group in groups},
        include_ar_elements=flags[FEATURE_AR_ELEMENTS],
        include_facades=include_facades,
        facade_panels=await _facade_panels(session, storage, project) if include_facades else (),
    )
    if not plan.buildings:
        raise DomainError(ErrorCode.CAD_MODEL_IFC_EMPTY)
    result, stored = await write_ifc(
        storage,
        job,
        plan.buildings,
        project=project,
        key=model_ifc_key(project.id, job.id, job.attempt),
        filename=model_ifc.IFC_NAME,
        view_definition=view_definition,
        include_facades=include_facades,
    )
    skipped = [
        CadModelIfcSkippedRead(
            building=item.building, floor=item.floor, reason=item.reason, count=item.count
        )
        for item in plan.skipped
    ]
    skipped.extend(
        CadModelIfcSkippedRead(building="", floor=name, reason=reason)
        for name, reason in result.skipped
    )
    return CadModelIfcReport(
        floors_total=plan.floors_total,
        floors_exported=plan.floors_exported,
        elements=dict(result.written),
        skipped=skipped,
        unmapped_kinds=list(result.unmapped_kinds),
        notes=[*plan.notes, *_grid_notes(result.without_grid), *_scope_notes(building)],
        size=stored.size,
        sha256=stored.sha256,
        view_definition=view_definition,
    )


async def run_export(
    session: AsyncSession,
    job: Job,
    export: Callable[[], Awaitable[BaseModel]],
    *,
    stage: str,
    event: str,
) -> Job:
    """Оболочка задания выгрузки: отчёт в payload либо отказ с понятным сообщением."""
    job_id = job.id
    await jobs_service.start(session, job=job, stage=stage)
    await session.commit()
    try:
        report = await export()
        await _hold(session, job)
        result = await jobs_service.succeed(
            session, job=job, payload={_REPORT: report.model_dump(mode="json")}
        )
        await session.commit()
        return result
    except Exception as error:
        code = ErrorCode.CAD_MODEL_IFC_FAILED
        message = MESSAGES[code]
        if isinstance(error, DomainError):
            code, message = error.code, error.detail
        log.exception(event, job_id=str(job_id))
        await session.rollback()
        await session.refresh(job)
        if code is ErrorCode.JOB_LEASE_LOST:
            return job
        result = await jobs_service.fail(
            session, job=job, error_code=code.value, error_message=message
        )
        await session.commit()
        return result


async def _enqueue_verification(session: AsyncSession, job: Job, settings: Settings) -> None:
    if job.project_id is None or job.workspace_id is None:
        return
    if not await verify_enabled(session, settings, job.workspace_id):
        return
    report = report_of(job)
    if report is None:
        return
    active = await session.scalar(_verifications(job).where(Job.status.in_(_ACTIVE)).limit(1))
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
            "ifc_key": model_ifc_key(job.project_id, job.id, job.attempt),
            "ifc_sha256": report.sha256,
            "view_definition": report.view_definition,
        },
    )


async def execute_cad_model_ifc(
    session: AsyncSession, job: Job, storage: ObjectStorage, settings: Settings
) -> Job:
    """Тело задания. Отказ записывается с понятным сообщением, прежние файлы остаются."""
    result = await run_export(
        session,
        job,
        partial(_export, session, job, storage, settings),
        stage="model_ifc",
        event="cad_model_ifc_failed",
    )
    if result.status is JobStatus.SUCCEEDED:
        # Выгрузка уже зафиксирована. Сбой очереди проверки не отменяет выдачу файла.
        job_id = result.id
        try:
            await _enqueue_verification(session, result, settings)
            await session.commit()
        except Exception as error:
            log.warning(
                "cad_ifc_verify_enqueue_failed", job_id=str(job_id), error_type=type(error).__name__
            )
            await session.rollback()
            await session.refresh(result)
    return result
