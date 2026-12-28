"""Итог, который считает задание, а читает API: хранение JSON, постановка и признак устаревания.

Общее для «Объёмов» проекта (ADR-0067) и отчёта «АР и КР» (ADR-0074). Что именно считать, форму
JSON и список входов задаёт сам итог.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Final

from sqlalchemy import ColumnElement, ScalarSelect, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from app.domain import JobStatus, JobType
from app.errors import DomainError, ErrorCode
from app.models import Job, Project
from app.services import jobs as jobs_service
from app.storage.base import ObjectNotFoundError, ObjectStorage, StorageUnavailableError

ACTIVE: Final = (JobStatus.QUEUED, JobStatus.RUNNING)

Stamp = InstrumentedAttribute[datetime] | InstrumentedAttribute[datetime | None]
# Вход итога: столбец отметки и условие «строки этого проекта».
Input = tuple[Stamp, ColumnElement[bool]]


# --------------------------------------------------------------------------- хранение


async def write_json(
    storage: ObjectStorage, project: Project, key: str, data: bytes, *, filename: str
) -> None:
    try:
        await storage.put_bytes(
            key,
            data,
            content_type="application/json",
            original_filename=filename,
            metadata={"project-id": str(project.id)},
        )
    except StorageUnavailableError as error:
        raise DomainError(ErrorCode.STORAGE_UNAVAILABLE) from error


async def read_json(storage: ObjectStorage, key: str) -> bytes | None:
    """Сохранённый JSON; файла нет - `None`."""
    try:
        return b"".join([chunk async for chunk in storage.iter_stream(key)])
    except ObjectNotFoundError:
        return None
    except StorageUnavailableError as error:
        raise DomainError(ErrorCode.STORAGE_UNAVAILABLE) from error


# --------------------------------------------------------------------------- задание


async def latest_job(session: AsyncSession, project: Project, job_type: JobType) -> Job | None:
    job: Job | None = await session.scalar(
        select(Job)
        .where(
            Job.workspace_id == project.workspace_id,
            Job.project_id == project.id,
            Job.job_type == job_type,
        )
        .order_by(Job.created_at.desc(), Job.id.desc())
        .limit(1)
    )
    return job


async def schedule(session: AsyncSession, *, project: Project, job_type: JobType) -> Job:
    """Ставит задание расчёта; уже есть активное - возвращает его (проект под блокировкой)."""
    await session.execute(select(Project.id).where(Project.id == project.id).with_for_update())
    active = await session.scalar(
        select(Job)
        .where(
            Job.job_type == job_type,
            Job.project_id == project.id,
            Job.status.in_(ACTIVE),
        )
        .order_by(Job.created_at.desc())
        .limit(1)
    )
    if active is not None:
        return active
    return await jobs_service.enqueue(
        session,
        job_type=job_type,
        workspace_id=project.workspace_id,
        project_id=project.id,
        payload={"project_id": str(project.id)},
    )


def shown_job(job: Job | None, computed_at: datetime | None) -> Job | None:
    """Активное задание или отказ и отмена позже сохранённого итога; иначе показывать нечего."""
    if job is None or job.status is JobStatus.SUCCEEDED:
        return None
    if job.status not in ACTIVE and computed_at is not None and job.created_at <= computed_at:
        return None
    return job


# --------------------------------------------------------------------------- устаревание


async def current_moment(session: AsyncSession) -> datetime:
    """Время базы (начало транзакции): с ним сравниваются отметки `now()` других записей."""
    return (await session.execute(select(func.now()))).scalar_one()


async def changed_after(
    session: AsyncSession,
    project_id: uuid.UUID,
    moment: datetime,
    *,
    inputs: Sequence[Input],
    jobs: ColumnElement[bool],
) -> bool:
    """После `moment` успешно завершилось задание из `jobs` или менялся один из входов."""

    def latest(column: Stamp, *where: ColumnElement[bool]) -> ScalarSelect[datetime | None]:
        return select(func.max(column)).where(*where).scalar_subquery()

    stamps = [latest(column, where) for column, where in inputs]
    stamps.append(
        latest(
            Job.finished_at,
            Job.project_id == project_id,
            jobs,
            Job.status == JobStatus.SUCCEEDED,
        )
    )
    # `greatest` в PostgreSQL пропускает NULL: пустые таблицы не мешают.
    newest = (await session.execute(select(func.greatest(*stamps)))).scalar_one()
    return newest is not None and newest > moment


async def input_counts(session: AsyncSession, inputs: Sequence[Input]) -> list[int]:
    """Число непустых отметок по каждому входу, в порядке списка: так видно удаления.

    Один запрос - один снимок базы. Задания не считаются: их чистят отдельно.
    """
    counts = [select(func.count(column)).where(where).scalar_subquery() for column, where in inputs]
    row = (await session.execute(select(*counts))).one()
    return [int(value) for value in row]


async def counts_differ(
    session: AsyncSession, inputs: Sequence[Input], saved: list[int] | None
) -> bool:
    """Нет сохранённых счётчиков или список входов с тех пор другой - сравнить нечем."""
    if saved is None:
        return False
    current = await input_counts(session, inputs)
    return len(saved) == len(current) and saved != current
