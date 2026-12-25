"""«Объёмы» на главной проекта (ADR-0067): поставить расчёт и прочитать сохранённый итог.

Сам расчёт - задание `project_volumes` основного исполнителя (`app.worker.project_volumes`): на
большом проекте он длиннее предела прокси.

Маршруты закрыты флагом `cad.export` (наследуется от роутера `cad_vor`), права - как у чтения
`/vor/fill`: расчёт в данных проекта ничего не меняет, сохраняется только сам итог.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, status

from app.api.v1.deps import AuthDep, SessionDep, StorageDep, require
from app.auth.permissions import Permission
from app.contracts.project_volumes import ProjectVolumesJobRead, ProjectVolumesRead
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
    status_code=status.HTTP_202_ACCEPTED,
    summary="Поставить расчёт объёмов проекта в очередь; активное задание возвращается",
    dependencies=[require(Permission.DOCUMENT_READ)],
)
async def compute_project_volumes(
    project_id: uuid.UUID, session: SessionDep, context: AuthDep, storage: StorageDep
) -> ProjectVolumesRead:
    project = await _project(session, context, project_id)
    await project_volumes.schedule(session, project=project)
    await session.commit()
    return await project_volumes.view(session, storage, project)


@router.get(
    "/projects/{project_id}/volumes",
    response_model=ProjectVolumesRead,
    summary="Последний сохранённый итог объёмов проекта и состояние расчёта; ничего не считает",
    dependencies=[require(Permission.DOCUMENT_READ)],
)
async def read_project_volumes(
    project_id: uuid.UUID, session: SessionDep, context: AuthDep, storage: StorageDep
) -> ProjectVolumesRead:
    project = await _project(session, context, project_id)
    return await project_volumes.view(session, storage, project)


@router.get(
    "/projects/{project_id}/volumes/job",
    response_model=ProjectVolumesJobRead | None,
    summary="Состояние последнего задания расчёта объёмов; сохранённый итог не читается",
    dependencies=[require(Permission.DOCUMENT_READ)],
)
async def read_project_volumes_job(
    project_id: uuid.UUID, session: SessionDep, context: AuthDep
) -> ProjectVolumesJobRead | None:
    project = await _project(session, context, project_id)
    return await project_volumes.job_state(session, project)
