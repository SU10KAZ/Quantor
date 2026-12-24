"""Автовыпуск базы по готовой сетке проекта (ADR-0060)."""

from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.tender_exchange import TenderBaseReleaseCreate, TenderBaseStatusRead
from app.core.config import Settings
from app.domain import JobStatus, JobType
from app.errors import DomainError, ErrorCode
from app.models import Job, Project, TenderBaseRelease
from app.services import feature_flags, jobs, tender_base
from app.storage.base import ObjectStorage

_ENQUEUE_LOCK = "tender_base_auto.enqueue"


async def _enabled(session: AsyncSession, settings: Settings, workspace_id: uuid.UUID) -> bool:
    flags = await feature_flags.evaluate_all(
        session, settings, feature_flags.EvaluationContext(workspace_id=workspace_id)
    )
    return flags["cad.export"].value and flags["tender.exchange"].value


async def enqueue_after_grid(session: AsyncSession, source: Job, settings: Settings) -> None:
    if source.status != JobStatus.SUCCEEDED or not source.workspace_id or not source.project_id:
        return
    await enqueue_project(
        session,
        settings,
        workspace_id=source.workspace_id,
        project_id=source.project_id,
        source_job_id=source.id,
    )


async def enqueue_project(
    session: AsyncSession,
    settings: Settings,
    *,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    source_job_id: uuid.UUID | None = None,
) -> None:
    """Одно ожидающее задание на проект, даже если несколько листов закончились одновременно.

    Постановщики ждут друг друга на своей блокировке, идущий выпуск их не держит. Изменение,
    сделанное во время выпуска, подхватит следующее задание.
    """
    if not await _enabled(session, settings, workspace_id):
        return
    await session.execute(
        select(
            func.pg_advisory_xact_lock(func.hashtextextended(f"{_ENQUEUE_LOCK}:{project_id}", 0))
        )
    )
    pending = await session.scalar(
        select(Job.id)
        .where(
            Job.workspace_id == workspace_id,
            Job.project_id == project_id,
            Job.job_type == JobType.TENDER_BASE_RELEASE,
            Job.status == JobStatus.QUEUED,
        )
        .with_for_update()
    )
    if pending is None:
        await jobs.enqueue(
            session,
            job_type=JobType.TENDER_BASE_RELEASE,
            workspace_id=workspace_id,
            project_id=project_id,
            payload={"source_job_id": str(source_job_id)} if source_job_id else {},
        )


async def execute_release(
    session: AsyncSession, job: Job, storage: ObjectStorage, settings: Settings
) -> Job:
    await jobs.start(session, job=job, stage="tender_base_release")
    await session.commit()
    project = await session.get(Project, job.project_id) if job.project_id else None
    if project is None or project.workspace_id != job.workspace_id:
        return await jobs.fail(session, job=job, error_code=ErrorCode.VALIDATION_FAILED.value)
    if not await _enabled(session, settings, project.workspace_id):
        return await jobs.cancel(session, job=job)
    try:
        await tender_base.create_release(
            session,
            storage,
            settings,
            actor=job,
            project=project,
            body=TenderBaseReleaseCreate(comment="Автовыпуск по координатной сетке здания"),
        )
    except DomainError as error:
        await session.rollback()
        await session.refresh(job)
        if error.code == ErrorCode.JOB_LEASE_LOST:
            return job
        return await jobs.fail(session, job=job, error_code=error.code.value)
    return job


async def read_status(session: AsyncSession, project: Project) -> TenderBaseStatusRead:
    latest = await session.scalar(
        select(Job)
        .where(
            Job.workspace_id == project.workspace_id,
            Job.project_id == project.id,
            Job.job_type == JobType.TENDER_BASE_RELEASE,
        )
        .order_by(Job.created_at.desc())
        .limit(1)
    )
    releases = (
        select(
            TenderBaseRelease.id,
            TenderBaseRelease.number,
            TenderBaseRelease.released_at,
            TenderBaseRelease.revoked_at,
            func.jsonb_array_length(TenderBaseRelease.views).label("views_count"),
        )
        .where(
            TenderBaseRelease.workspace_id == project.workspace_id,
            TenderBaseRelease.project_id == project.id,
        )
        .order_by(TenderBaseRelease.number.desc())
        .limit(1)
    )
    release = (await session.execute(releases)).first()
    revoked = release is not None and release.revoked_at is not None
    available = release
    if revoked:
        available = (
            await session.execute(releases.where(TenderBaseRelease.revoked_at.is_(None)))
        ).first()
    result = TenderBaseStatusRead(
        state="revoked" if revoked else "released" if available else "waiting",
        release_id=available.id if available else None,
        number=available.number if available else None,
        views_count=available.views_count if available else 0,
    )
    if latest is not None:
        if latest.status == JobStatus.QUEUED:
            result.state = "queued"
        elif latest.status == JobStatus.RUNNING:
            result.state = "running"
        elif release is None or latest.created_at > release.released_at:
            if latest.status == JobStatus.FAILED:
                result.state = "failed"
            elif latest.status == JobStatus.SUCCEEDED and not latest.payload.get("release_id"):
                result.state = "waiting"
    return result
