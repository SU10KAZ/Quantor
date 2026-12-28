"""Опережающая сборка при открытии обзора проекта. Запрос 3D от неё не зависит."""

from __future__ import annotations

import asyncio
import time
from uuid import UUID

from app.core.logging import get_logger
from app.db.session import get_session_factory
from app.services import cad_building3d_assembly, cad_monolith, cad_sheet_building, projects
from app.services import cad_geometry_cache as cache
from app.storage import get_object_storage

log = get_logger(__name__)
_task: asyncio.Task[None] | None = None


def schedule(workspace_id: UUID, project_id: UUID, *, has_kr: bool) -> None:
    global _task
    if cache.enabled() and (_task is None or _task.done()):
        _task = asyncio.create_task(_run(workspace_id, project_id, has_kr))


async def stop() -> None:
    if _task is not None and not _task.done():
        _task.cancel()
        await asyncio.gather(_task, return_exceptions=True)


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
    storage = get_object_storage()
    async with get_session_factory()() as session:
        project = await projects.get_project(
            session, workspace_id=workspace_id, project_id=project_id
        )
        if project is None:
            return
        if has_kr:
            revisions = [
                revision.id
                async for job, revision, _ in cad_monolith.project_mask_sheets(session, project)
                if job.payload.get("stage_mode") == "auto_masks"
            ]
            for revision_id in revisions[:3]:
                await cad_sheet_building.read(session, storage, project, revision_id)
            if revisions:
                return
        await cad_building3d_assembly.prepared_json(
            session, storage, workspace_id=workspace_id, project_id=project_id
        )
