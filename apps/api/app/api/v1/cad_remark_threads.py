"""Замечания CAD проекта: общий список, исполнитель, переписка и выгрузка (ADR-0066).

Маршруты закрыты флагом пространства `cad.export`; доступ - по пространству и проекту, чужое -
404. Замечание создают и правят прежние маршруты задания (`cad.py`).
"""

from __future__ import annotations

import asyncio
import uuid

from fastapi import APIRouter, Depends, Path, Response

from app.api.v1.deps import AuthDep, SessionDep, require, require_feature
from app.auth.context import AuthContext
from app.auth.permissions import Permission
from app.auth.resolver import require_authenticated
from app.contracts.cad_remark_threads import (
    CadRemarkActionWrite,
    CadRemarkAssigneeRead,
    CadRemarkEventRead,
    CadRemarkListItem,
    CadRemarkListRead,
)
from app.errors import not_found
from app.services import cad_remark_export, cad_remark_list, cad_remark_threads
from app.services import projects as projects_service

_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

router = APIRouter(
    prefix="/projects/{project_id}/cad",
    tags=["cad-qa"],
    dependencies=[require_feature("cad.export")],
)

RemarkKey = Path(min_length=1, max_length=64)


async def _require_project(
    session: SessionDep, context: AuthContext, project_id: uuid.UUID
) -> None:
    project = await projects_service.get_project(
        session, workspace_id=context.tenant, project_id=project_id
    )
    if project is None:
        raise not_found("Проект")


@router.get(
    "/remarks",
    response_model=CadRemarkListRead,
    summary="Замечания CAD по всему проекту: действующие строки, исполнители и счётчики",
    dependencies=[require(Permission.DOCUMENT_READ)],
)
async def list_cad_project_remarks(
    project_id: uuid.UUID, session: SessionDep, context: AuthDep
) -> CadRemarkListRead:
    await _require_project(session, context, project_id)
    return await cad_remark_list.list_project(
        session,
        workspace_id=context.tenant,
        project_id=project_id,
        user_id=context.principal.user_id,
    )


@router.get(
    "/remarks.xlsx",
    summary="Excel со списком замечаний CAD проекта",
    response_class=Response,
    responses={200: {"content": {_XLSX: {"schema": {"type": "string", "format": "binary"}}}}},
    dependencies=[require(Permission.DOCUMENT_READ)],
)
async def export_cad_project_remarks(
    project_id: uuid.UUID, session: SessionDep, context: AuthDep
) -> Response:
    await _require_project(session, context, project_id)
    listed = await cad_remark_list.list_project(
        session,
        workspace_id=context.tenant,
        project_id=project_id,
        user_id=context.principal.user_id,
    )
    replies = await cad_remark_list.last_replies(session, project_id=project_id)
    data = await asyncio.to_thread(cad_remark_export.workbook, listed.items, replies)
    return Response(
        data,
        media_type=_XLSX,
        headers={
            "Content-Disposition": 'attachment; filename="cad-remarks.xlsx"',
            "Cache-Control": "no-store",
        },
    )


@router.get(
    "/remarks/assignees",
    response_model=list[CadRemarkAssigneeRead],
    summary="Кого можно назначить исполнителем замечания",
    dependencies=[require(Permission.DOCUMENT_READ)],
)
async def list_cad_remark_assignees(
    project_id: uuid.UUID, session: SessionDep, context: AuthDep
) -> list[CadRemarkAssigneeRead]:
    await _require_project(session, context, project_id)
    return await cad_remark_list.assignees(session, workspace_id=context.tenant)


@router.get(
    "/remarks/{revision_id}/{remark_key}/events",
    response_model=list[CadRemarkEventRead],
    summary="История замечания: ответы и смены состояния",
    dependencies=[require(Permission.DOCUMENT_READ)],
)
async def list_cad_remark_events(
    project_id: uuid.UUID,
    revision_id: uuid.UUID,
    session: SessionDep,
    context: AuthDep,
    remark_key: str = RemarkKey,
) -> list[CadRemarkEventRead]:
    await _require_project(session, context, project_id)
    return await cad_remark_list.list_events(
        session,
        workspace_id=context.tenant,
        project_id=project_id,
        revision_id=revision_id,
        remark_key=remark_key,
    )


@router.post(
    "/remarks/{revision_id}/{remark_key}/actions",
    response_model=CadRemarkListItem,
    summary="Ответить, назначить, отметить исправленным, вернуть, закрыть или открыть замечание",
    dependencies=[require(Permission.CAD_REMARK)],
)
async def act_on_cad_remark(
    project_id: uuid.UUID,
    revision_id: uuid.UUID,
    body: CadRemarkActionWrite,
    session: SessionDep,
    context: AuthDep,
    remark_key: str = RemarkKey,
) -> CadRemarkListItem:
    await _require_project(session, context, project_id)
    item = await cad_remark_threads.apply_action(
        session,
        workspace_id=context.tenant,
        project_id=project_id,
        revision_id=revision_id,
        remark_key=remark_key,
        body=body,
        actor=cad_remark_threads.Actor(
            context.principal.user_id,
            cad_remark_list.person_name(context.principal.display_name),
        ),
    )
    await session.commit()
    return item


# Отдельная группа под общим требованием опознания; флаг пространства - на самом `router`.
qa_router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_authenticated)])
qa_router.include_router(router)
