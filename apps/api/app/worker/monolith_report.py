"""Задание `cad_monolith_source`: сверка монолита АР и КР по этажам (ADR-0074).

Расчёт только читает проект; сохраняется один отчёт. Нет листов КР или этажей АР - это отчёт с
причиной, а не ошибка задания.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_monolith_source import CadMonolithSourceReport
from app.core.config import Settings
from app.core.logging import get_logger
from app.domain import JobStatus
from app.errors import MESSAGES, DomainError, ErrorCode
from app.models import Job
from app.services import jobs as jobs_service
from app.services import monolith_report, monolith_source_load
from app.services import projects as projects_service
from app.storage.base import ObjectStorage, StorageUnavailableError

log = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class _Lease:
    """Чьё задание сейчас: исполнитель и попытка. Откат сессии стирает их у самого `Job`."""

    job_id: uuid.UUID
    worker_id: str | None
    attempt: int


async def _held(session: AsyncSession, lease: _Lease) -> bool:
    """Задание ещё наше; до конца транзакции его не отменят и не отдадут другому.

    Без проверки отмена или чужая попытка затёрлись бы нашим отчётом, успехом или отказом.
    """
    owned = await session.scalar(
        select(Job.id)
        .where(
            Job.id == lease.job_id,
            Job.status == JobStatus.RUNNING,
            Job.worker_id == lease.worker_id,
            Job.attempt == lease.attempt,
        )
        .with_for_update()
    )
    return owned is not None


async def _compute(
    session: AsyncSession, job: Job, lease: _Lease, storage: ObjectStorage, settings: Settings
) -> CadMonolithSourceReport:
    """Считает и сохраняет отчёт. `session` ведёт задание и на время счёта соединения не держит."""
    if job.workspace_id is None or job.project_id is None:
        raise DomainError(ErrorCode.NOT_FOUND, "Проект удалён или не найден")
    # Своя сессия: `read` её закрывает до счёта, и вместе с нею отвязались бы и задание, и его
    # успех или отказ.
    async with AsyncSession(session.bind, expire_on_commit=False, autoflush=False) as own:
        project = await projects_service.get_project(
            own, workspace_id=job.workspace_id, project_id=job.project_id
        )
        if project is None:
            raise DomainError(ErrorCode.NOT_FOUND, "Проект удалён или не найден")
        # Отметка и счётчики - до чтения листов: правки за время сверки дадут «устарело».
        started = await monolith_report.current_moment(own)
        inputs = await monolith_report.input_counts(own, project.id)
        report = await monolith_source_load.read(own, storage, settings, project)
    if not await _held(session, lease):
        raise DomainError(ErrorCode.JOB_LEASE_LOST)
    await monolith_report.save(storage, project, report, computed_at=started, inputs=inputs)
    return report


async def execute_monolith_report(
    session: AsyncSession, job: Job, storage: ObjectStorage, settings: Settings
) -> Job:
    """Тело задания. Отказ записывается с понятным сообщением, прежний отчёт остаётся."""
    lease = _Lease(job.id, job.worker_id, job.attempt)
    await jobs_service.start(session, job=job, stage="monolith_source")
    # Захват виден сразу, а соединение задания свободно до записи итога.
    await session.commit()
    try:
        report = await _compute(session, job, lease, storage, settings)
        result = await jobs_service.succeed(
            session,
            job=job,
            payload={
                "matched": report.matched,
                "diverged": report.diverged,
                "unknown": report.unknown,
            },
        )
        await session.commit()
        return result
    except Exception as error:
        code = ErrorCode.CAD_MONOLITH_SOURCE_FAILED
        message = MESSAGES[code]
        if isinstance(error, DomainError):
            code, message = error.code, error.detail
        elif isinstance(error, StorageUnavailableError):
            code = ErrorCode.STORAGE_UNAVAILABLE
            message = MESSAGES[code]
        log.exception("monolith_report_failed", job_id=str(lease.job_id))
        await session.rollback()
        held = await _held(session, lease)
        await session.refresh(job)
        if not held:
            return job
        result = await jobs_service.fail(
            session, job=job, error_code=code.value, error_message=message
        )
        await session.commit()
        return result
