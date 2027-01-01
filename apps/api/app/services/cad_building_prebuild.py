"""Опережающая сборка при публикации КР и открытии обзора. Запрос 3D от неё не зависит."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.logging import get_logger
from app.db.session import get_engine, get_session_factory
from app.domain import JobStatus, JobType
from app.models import DocumentRevision, Job
from app.services import cad_geometry_cache as cache
from app.services import cad_monolith, cad_sheet_building, jobs, pipeline_auto, projects
from app.storage import get_object_storage

log = get_logger(__name__)
_task: asyncio.Task[None] | None = None
_listener: asyncio.Task[None] | None = None
_CHANNEL = "quantor_kr_published"


async def notify_publication(session: AsyncSession, job: Job) -> None:
    """Кеш локален для API. PostgreSQL передаст только id задания после фиксации публикации."""
    if not jobs.is_auto_start(job) or job.payload.get("stage_mode") != "auto_masks":
        return
    try:
        async with session.begin_nested():
            await session.execute(select(func.pg_notify(_CHANNEL, str(job.id))))
    except Exception as exc:
        log.warning("building_notify_skipped", error=type(exc).__name__)


def start(settings: Settings) -> None:
    global _listener
    if not cache.enabled() or (_listener is not None and not _listener.done()):
        return
    if (
        settings.pipeline_auto_scope == "all" and settings.pipeline_auto_since is not None
    ) or pipeline_auto.pilot(settings):
        _listener = asyncio.create_task(_listen(settings))


@asynccontextmanager
async def _publications() -> AsyncIterator[asyncio.Queue[UUID]]:
    """Уведомления живут только до отключения. Запрос 3D сам восполняет промах кеша."""
    pending: asyncio.Queue[UUID] = asyncio.Queue(maxsize=32)

    def receive(_connection: object, _pid: int, _channel: str, payload: str) -> None:
        try:
            pending.put_nowait(UUID(payload))
        except (ValueError, asyncio.QueueFull):
            log.warning("building_notification_skipped")

    async with get_engine().connect() as connection:
        driver = (await connection.get_raw_connection()).driver_connection
        if driver is None:
            raise RuntimeError("Нет соединения для подписки на публикации КР")
        await driver.add_listener(_CHANNEL, receive)
        try:
            yield pending
        finally:
            await driver.remove_listener(_CHANNEL, receive)


async def _listen(settings: Settings) -> None:
    """Одна подписка на общий кеш процессов API. Единственный слот сборки делим с обзором."""
    try:
        async with cache.claim("listener", _CHANNEL) as acquired:
            if not acquired:
                return
            async with _publications() as pending:
                while True:
                    job_id = await pending.get()
                    try:
                        async with (
                            asyncio.timeout(90),
                            cache.claim("warm", "worker", wait=90) as slot,
                        ):
                            if slot:
                                await _prepare_publication(job_id, settings)
                    except Exception as exc:
                        log.warning("building_prebuild_skipped", error=type(exc).__name__)
    except Exception as exc:
        log.warning("building_listener_skipped", error=type(exc).__name__)


async def _prepare_publication(job_id: UUID, settings: Settings) -> None:
    """Только конкретный том из события. read_json заново сверит публикацию и входы."""
    async with get_session_factory()() as session:
        job = await session.get(Job, job_id)
        if (
            job is None
            or job.job_type != JobType.CAD_MONOLITH
            or job.status != JobStatus.SUCCEEDED
            or not jobs.is_auto_start(job)
            or job.payload.get("stage_mode") != "auto_masks"
            or job.workspace_id is None
            or job.project_id is None
        ):
            return
        revision = await session.get(DocumentRevision, UUID(job.payload["revision_id"]))
        if revision is None:
            return
        project = await pipeline_auto.volume_project(session, job, revision, settings)
        if project is not None:
            await cad_sheet_building.read_json(session, get_object_storage(), project, revision.id)


def schedule(workspace_id: UUID, project_id: UUID, *, has_kr: bool) -> None:
    global _task
    if has_kr and cache.enabled() and (_task is None or _task.done()):
        _task = asyncio.create_task(_run(workspace_id, project_id, has_kr))


async def stop() -> None:
    for task in (_listener, _task):
        if task is not None and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


async def _run(workspace_id: UUID, project_id: UUID, has_kr: bool) -> None:
    try:
        # Один фоновый расчёт на контейнер. Повторный опрос состояния листов
        # не запускает сборку чаще раза в минуту. Чтение 3D всегда проверяет входы.
        async with cache.claim("warm", "worker") as acquired:
            if not acquired:
                return
            key = cache.fingerprint((workspace_id, project_id, has_kr))
            last = await cache.read("warmed", key)
            if last and 0 <= time.time() - float(last) < 60:
                return
            async with asyncio.timeout(90):
                await _prepare(workspace_id, project_id, has_kr)
            await cache.write("warmed", key, str(time.time()).encode())
            log.info("building_prebuild_complete")
    except Exception as exc:
        log.warning("building_prebuild_skipped", error=type(exc).__name__)


async def _prepare(workspace_id: UUID, project_id: UUID, has_kr: bool) -> None:
    # Не переносим соединение, ORM-объекты и контекст авторизации из запроса.
    if not has_kr:
        return
    storage = get_object_storage()
    async with get_session_factory()() as session:
        project = await projects.get_project(
            session, workspace_id=workspace_id, project_id=project_id
        )
        if project is None:
            return
        revisions = [
            revision.id
            async for job, revision, _ in cad_monolith.project_mask_sheets(session, project)
            if job.payload.get("stage_mode") == "auto_masks"
        ]
        for revision_id in revisions[:3]:
            await cad_sheet_building.read_json(session, storage, project, revision_id)
