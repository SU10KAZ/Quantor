"""«Объёмы» на главной проекта (ADR-0067): посчитать сейчас и прочитать сохранённый итог.

Маршруты закрыты флагом `cad.export` (наследуется от роутера `cad_vor`), права - как у чтения
`/vor/fill`: расчёт в данных проекта ничего не меняет, сохраняется только сам итог.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter

from app.api.v1.cad_vor_collect import build_project_objects
from app.api.v1.deps import AuthDep, SessionDep, SettingsDep, StorageDep, require
from app.auth.permissions import Permission
from app.contracts.project_volumes import ProjectVolumesRead
from app.errors import not_found
from app.models import Project
from app.services import project_volumes
from app.services import projects as projects_service

router = APIRouter(tags=["cad-volumes"])


async def _project(session: SessionDep, context: AuthDep, project_id: uuid.UUID) -> Project:
    project = await projects_service.get_project(
        session, workspace_id=context.tenant, project_id=project_id
    )
    if project is None:
        raise not_found("Проект")
    return project


@router.post(
    "/projects/{project_id}/volumes",
    response_model=ProjectVolumesRead,
    summary="Посчитать объёмы проекта по листам и сохранить итог",
    dependencies=[require(Permission.DOCUMENT_READ)],
)
async def compute_project_volumes(
    project_id: uuid.UUID,
    session: SessionDep,
    context: AuthDep,
    storage: StorageDep,
    settings: SettingsDep,
) -> ProjectVolumesRead:
    project = await _project(session, context, project_id)
    # Отметка до чтения листов: правки за время расчёта дадут «устарело».
    started = await project_volumes.current_moment(session)
    built = await build_project_objects(session, storage, settings, context, project)
    volumes = project_volumes.build_volumes(
        computed_at=started,
        objects=built.objects,
        sheets=built.collected.sheets,
        unavailable=built.unavailable,
        warnings=built.warnings,
        skipped_sheets=built.collected.skipped,
    )
    await project_volumes.save(storage, project, volumes)
    stale = await project_volumes.changed_after(session, project.id, started)
    return volumes.model_copy(update={"stale": stale})


@router.get(
    "/projects/{project_id}/volumes",
    response_model=ProjectVolumesRead,
    summary="Последний сохранённый итог объёмов проекта; ничего не считает",
    dependencies=[require(Permission.DOCUMENT_READ)],
)
async def read_project_volumes(
    project_id: uuid.UUID, session: SessionDep, context: AuthDep, storage: StorageDep
) -> ProjectVolumesRead:
    project = await _project(session, context, project_id)
    volumes = await project_volumes.load(storage, project)
    if volumes is None or volumes.computed_at is None:
        return project_volumes.not_computed()
    stale = await project_volumes.changed_after(session, project.id, volumes.computed_at)
    return volumes.model_copy(update={"stale": stale})
