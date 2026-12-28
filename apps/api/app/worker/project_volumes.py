"""Задание `project_volumes`: расчёт «Объёмов» на главной проекта (ADR-0067).

Модуль живёт в исполнителе, а не в `services`: объекты проекта собирает `api/v1/cad_vor_collect`,
а сервисы от слоя API не зависят. Расчёт только читает проект; сохраняется один итог.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.cad_vor_collect import build_project_objects
from app.core.config import Settings
from app.core.logging import get_logger
from app.errors import MESSAGES, DomainError, ErrorCode
from app.models import Job
from app.services import jobs as jobs_service
from app.services import project_volumes
from app.services import projects as projects_service
from app.storage.base import ObjectStorage

log = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class _Tenant:
    """Пространство задания вместо контекста запроса: личности у исполнителя нет."""

    tenant: uuid.UUID


async def _compute(
    session: AsyncSession, job: Job, storage: ObjectStorage, settings: Settings
) -> int:
    """Считает и сохраняет итог; возвращает число посчитанных листов."""
    project = None
    if job.workspace_id is not None and job.project_id is not None:
        project = await projects_service.get_project(
            session, workspace_id=job.workspace_id, project_id=job.project_id
        )
    if project is None:
        raise DomainError(ErrorCode.NOT_FOUND, "Проект удалён или не найден")
    # Отметка и счётчики - до чтения листов: правки за время расчёта дадут «устарело». В READ
    # COMMITTED чтение листов видит не меньше, чем счётчики, поэтому обратной ошибки нет.
    started = await project_volumes.current_moment(session)
    inputs = await project_volumes.input_counts(session, project.id)
    built = await build_project_objects(
        session, storage, settings, _Tenant(project.workspace_id), project
    )
    collected = built.collected
    volumes = project_volumes.build_volumes(
        computed_at=started,
        objects=built.objects,
        sheets=collected.sheets,
        unavailable=built.unavailable,
        warnings=built.warnings,
        skipped_sheets=collected.skipped,
        parts=project_volumes.contributions(
            collected.sheets,
            collected.finishes,
            collected.roofs,
            wet=collected.wet,
            wet_templates=collected.wet_templates,
            underground=collected.underground,
        ),
    )
    await project_volumes.save(storage, project, volumes, inputs)
    return volumes.sheets_counted


async def execute_project_volumes(
    session: AsyncSession, job: Job, storage: ObjectStorage, settings: Settings
) -> Job:
    """Тело задания. Отказ записывается с понятным сообщением, прежний итог остаётся."""
    job_id = job.id
    await jobs_service.start(session, job=job, stage="volumes")
    # Захват виден сразу, а отметка расчёта берётся в новой транзакции перед чтением листов.
    await session.commit()
    try:
        sheets_counted = await _compute(session, job, storage, settings)
        result = await jobs_service.succeed(
            session, job=job, payload={"sheets_counted": sheets_counted}
        )
        await session.commit()
        return result
    except Exception as error:
        code = ErrorCode.PROJECT_VOLUMES_FAILED
        message = MESSAGES[code]
        if isinstance(error, DomainError):
            code, message = error.code, error.detail
        log.exception("project_volumes_failed", job_id=str(job_id))
        await session.rollback()
        await session.refresh(job)
        result = await jobs_service.fail(
            session, job=job, error_code=code.value, error_message=message
        )
        await session.commit()
        return result
