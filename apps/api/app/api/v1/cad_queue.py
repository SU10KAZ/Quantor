"""Очередь CAD проекта (исполнитель берёт задания по одному): что идёт, что ждёт, сколько впереди.
Там же сводка листов проекта (`/summary`), их состояние по этажам (`/floors`), ход расчёта после
загрузки (`/first-run`) и счётчики сразу нескольких проектов для списка (`/cad/project-counts`).

Маршрут закрыт флагом пространства `cad.export`; доступ - по пространству и проекту, чужое - 404.
Задания других пространств в ответ не попадают, только общие счётчики исполнителя.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Query

from app.api.v1.deps import AuthDep, SessionDep, SettingsDep, require, require_feature
from app.auth.permissions import Permission
from app.auth.resolver import require_authenticated
from app.contracts.cad_first_run import CadFirstRunRead
from app.contracts.cad_queue import CadQueueRead
from app.contracts.cad_summary import (
    CadProjectCountsRead,
    CadProjectFloorsRead,
    CadProjectSummaryRead,
)
from app.errors import not_found
from app.services import (
    cad_building_prebuild,
    cad_first_run,
    cad_floor_states,
    cad_queue,
    cad_summary,
)
from app.services import projects as projects_service

router = APIRouter(
    prefix="/projects/{project_id}/cad",
    tags=["cad-queue"],
    dependencies=[require_feature("cad.export")],
)
# Без проекта в пути: `/projects/<слово>` перехватил бы маршрут проекта.
counts_router = APIRouter(
    prefix="/cad", tags=["cad-queue"], dependencies=[require_feature("cad.export")]
)
# Счётчики читают задания всех запрошенных проектов: списку хватает одной страницы карточек.
MAX_COUNTED_PROJECTS: Final = 50


@router.get(
    "/queue",
    response_model=CadQueueRead,
    summary="Очередь CAD проекта: выполняется, ждёт, недавно завершено",
    dependencies=[require(Permission.DOCUMENT_READ)],
)
async def read_cad_queue(
    project_id: uuid.UUID, session: SessionDep, context: AuthDep
) -> CadQueueRead:
    project = await projects_service.get_project(
        session, workspace_id=context.tenant, project_id=project_id
    )
    if project is None:
        raise not_found("Проект")
    return await cad_queue.build_queue(session, workspace_id=context.tenant, project_id=project_id)


@router.get(
    "/summary",
    response_model=CadProjectSummaryRead,
    summary="Сводка распознавания CAD проекта: листы готово / идёт / ошибка / не запускалось",
    dependencies=[require(Permission.DOCUMENT_READ)],
)
async def read_cad_summary(
    project_id: uuid.UUID, session: SessionDep, context: AuthDep
) -> CadProjectSummaryRead:
    project = await projects_service.get_project(
        session, workspace_id=context.tenant, project_id=project_id
    )
    if project is None:
        raise not_found("Проект")
    return await cad_summary.build_summary(
        session, workspace_id=context.tenant, project_id=project_id
    )


@router.get(
    "/floors",
    response_model=CadProjectFloorsRead,
    summary="Состояние листов CAD по корпусам и этажам и следующий лист на проверку",
    dependencies=[require(Permission.DOCUMENT_READ)],
)
async def read_cad_floor_states(
    project_id: uuid.UUID, session: SessionDep, context: AuthDep
) -> CadProjectFloorsRead:
    project = await projects_service.get_project(
        session, workspace_id=context.tenant, project_id=project_id
    )
    if project is None:
        raise not_found("Проект")
    floors = await cad_floor_states.build_floors(
        session, workspace_id=context.tenant, project_id=project_id
    )
    if not floors.sheets_running and (floors.sheets_done or floors.sheets_review):
        has_kr = any(s.section == "kr" for s in floors.unknown_floor) or any(
            s.section == "kr"
            for group in floors.groups
            for floor in group.floors
            for s in floor.sheets
        )
        cad_building_prebuild.schedule(context.tenant, project_id, has_kr=has_kr)
    return floors


@router.get(
    "/first-run",
    response_model=CadFirstRunRead,
    summary="Ход расчёта после загрузки: файлы, планы, готовые контуры и что ждёт человека",
    dependencies=[require(Permission.DOCUMENT_READ)],
)
async def read_cad_first_run(
    project_id: uuid.UUID, session: SessionDep, context: AuthDep, settings: SettingsDep
) -> CadFirstRunRead:
    project = await projects_service.get_project(
        session, workspace_id=context.tenant, project_id=project_id
    )
    if project is None:
        raise not_found("Проект")
    return await cad_first_run.build_first_run(session, project=project, settings=settings)


@counts_router.get(
    "/project-counts",
    response_model=list[CadProjectCountsRead],
    summary="Счётчики листов CAD по состоянию для списка проектов; чужих проектов в ответе нет",
    dependencies=[require(Permission.DOCUMENT_READ)],
)
async def read_cad_project_counts(
    project_id: Annotated[
        list[uuid.UUID],
        Query(min_length=1, max_length=MAX_COUNTED_PROJECTS, description="Проекты списка"),
    ],
    session: SessionDep,
    context: AuthDep,
) -> list[CadProjectCountsRead]:
    return await cad_summary.project_counts(
        session, workspace_id=context.tenant, project_ids=project_id
    )


qa_router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_authenticated)])
qa_router.include_router(router)
qa_router.include_router(counts_router)
