"""Кровля во вкладке CAD (ADR-0064): шаблоны состава, ведомость вида листа, решения по участкам.

Маршруты закрыты флагом пространства `cad.export`; доступ - по пространству, проекту и ревизии,
чужое - 404. Участки даёт движок, состав и решение - человек. Количества считаются при чтении.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Response, status

from app.api.v1.cad_constructions import _load_walls, _Sheet, _sheet, _Walls
from app.api.v1.deps import AuthDep, SessionDep, StorageDep, require, require_feature
from app.auth.permissions import Permission
from app.auth.resolver import require_authenticated
from app.contracts.cad_roof import (
    CadRoofDecisionWrite,
    CadRoofSheetRead,
    CadRoofTemplatePatch,
    CadRoofTemplateRead,
    CadRoofTemplateWrite,
)
from app.errors import DomainError, ErrorCode, not_found
from app.models import CadRoofTemplate
from app.services import cad_roof, cad_roof_templates
from app.services import projects as projects_service

router = APIRouter(tags=["cad-roof"], dependencies=[require_feature("cad.export")])

VIEW_PATH = "/projects/{project_id}/cad/{job_id}/views/{page_index}/{view}/roof"
AreaId = Annotated[str, Path(min_length=1, max_length=64)]
SeenWalls = Annotated[
    str,
    Query(min_length=1, max_length=64, description="Отпечаток расчёта, который видел человек"),
]


def _require_seen_walls(walls: _Walls, seen_sha256: str) -> None:
    """Решают по той ведомости, которую видел человек: после пересчёта id участков другие."""
    if seen_sha256 != walls.sha256:
        raise DomainError(ErrorCode.CAD_ROOF_OUTDATED)


async def _require_project(session: SessionDep, context: AuthDep, project_id: uuid.UUID) -> None:
    project = await projects_service.get_project(
        session, workspace_id=context.tenant, project_id=project_id
    )
    if project is None:
        raise not_found("Проект")


async def _template(
    session: SessionDep, context: AuthDep, project_id: uuid.UUID, template_id: uuid.UUID
) -> CadRoofTemplate:
    await _require_project(session, context, project_id)
    row = await cad_roof_templates.get_template(
        session, project_id=project_id, template_id=template_id
    )
    if row is None:
        raise not_found("Состав кровли")
    return row


async def _view(
    session: SessionDep,
    storage: StorageDep,
    context: AuthDep,
    project_id: uuid.UUID,
    job_id: uuid.UUID,
    page_index: int,
    view: int,
) -> tuple[_Sheet, _Walls, cad_roof.RoofSheetKey]:
    await _require_project(session, context, project_id)
    sheet = await _sheet(session, context, project_id, job_id, page_index, view)
    walls = await _load_walls(session, storage, sheet)
    key = cad_roof.RoofSheetKey(project_id, sheet.revision_id, page_index, view)
    return sheet, walls, key


@router.get(
    "/projects/{project_id}/cad/roof-templates",
    response_model=list[CadRoofTemplateRead],
    summary="Составы кровли проекта",
    dependencies=[require(Permission.DOCUMENT_READ)],
)
async def list_cad_roof_templates(
    project_id: uuid.UUID, session: SessionDep, context: AuthDep
) -> list[CadRoofTemplateRead]:
    await _require_project(session, context, project_id)
    rows = await cad_roof_templates.list_templates(session, project_id=project_id)
    return [cad_roof_templates.template_read(row) for row in rows]


@router.post(
    "/projects/{project_id}/cad/roof-templates",
    response_model=CadRoofTemplateRead,
    status_code=status.HTTP_201_CREATED,
    summary="Создать состав кровли проекта",
    dependencies=[require(Permission.DOCUMENT_UPLOAD)],
)
async def create_cad_roof_template(
    project_id: uuid.UUID, body: CadRoofTemplateWrite, session: SessionDep, context: AuthDep
) -> CadRoofTemplateRead:
    """409 `CAD_ROOF_TEMPLATE_NAME_TAKEN` - название занято."""
    await _require_project(session, context, project_id)
    row = await cad_roof_templates.create_template(
        session, project_id=project_id, body=body, user_id=context.principal.user_id
    )
    result = cad_roof_templates.template_read(row)
    await session.commit()
    return result


@router.patch(
    "/projects/{project_id}/cad/roof-templates/{template_id}",
    response_model=CadRoofTemplateRead,
    summary="Изменить состав кровли",
    dependencies=[require(Permission.DOCUMENT_UPLOAD)],
)
async def update_cad_roof_template(
    project_id: uuid.UUID,
    template_id: uuid.UUID,
    body: CadRoofTemplatePatch,
    session: SessionDep,
    context: AuthDep,
) -> CadRoofTemplateRead:
    row = await _template(session, context, project_id, template_id)
    row = await cad_roof_templates.update_template(session, row=row, body=body)
    result = cad_roof_templates.template_read(row)
    await session.commit()
    return result


@router.delete(
    "/projects/{project_id}/cad/roof-templates/{template_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Удалить состав кровли (у принятых участков состав снимается)",
    dependencies=[require(Permission.DOCUMENT_UPLOAD)],
)
async def delete_cad_roof_template(
    project_id: uuid.UUID, template_id: uuid.UUID, session: SessionDep, context: AuthDep
) -> Response:
    row = await _template(session, context, project_id, template_id)
    await cad_roof_templates.delete_template(session, row=row)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    VIEW_PATH,
    response_model=CadRoofSheetRead,
    summary="Кровля вида листа: участки, решения, слои, суммы, предупреждения",
    dependencies=[require(Permission.DOCUMENT_READ)],
)
async def read_cad_roof(
    project_id: uuid.UUID,
    job_id: uuid.UUID,
    page_index: int,
    view: int,
    session: SessionDep,
    context: AuthDep,
    storage: StorageDep,
) -> CadRoofSheetRead:
    sheet, walls, key = await _view(session, storage, context, project_id, job_id, page_index, view)
    return await cad_roof.load_roof_sheet(
        session,
        storage,
        parent=sheet.parent,
        key=key,
        document=walls.document,
        walls_sha256=walls.sha256,
    )


@router.put(
    f"{VIEW_PATH}/areas/{{area_id}}",
    response_model=CadRoofSheetRead,
    summary="Решение по участку кровли: принять (с составом или без) или исключить",
    dependencies=[require(Permission.DOCUMENT_UPLOAD)],
)
async def put_cad_roof_decision(
    project_id: uuid.UUID,
    job_id: uuid.UUID,
    page_index: int,
    view: int,
    area_id: AreaId,
    body: CadRoofDecisionWrite,
    session: SessionDep,
    context: AuthDep,
    storage: StorageDep,
) -> CadRoofSheetRead:
    """409 `CAD_ROOF_OUTDATED` - лист пересчитан после показа ведомости."""
    sheet, walls, key = await _view(session, storage, context, project_id, job_id, page_index, view)
    _require_seen_walls(walls, body.walls_sha256)
    # Хранилище читается до блокировки кровли; под блокировкой и до commit - только база.
    frame = await cad_roof.sheet_frame(session, storage, parent=sheet.parent, key=key)
    await cad_roof.put_decision(
        session,
        key=key,
        document=walls.document,
        frame=frame,
        area_id=area_id,
        body=body,
        user_id=context.principal.user_id,
    )
    result = await cad_roof.stored_roof_sheet(
        session, key=key, document=walls.document, walls_sha256=walls.sha256, frame=frame
    )
    await session.commit()
    return result


@router.delete(
    f"{VIEW_PATH}/areas/{{area_id}}",
    response_model=CadRoofSheetRead,
    summary="Снять решение по участку кровли",
    dependencies=[require(Permission.DOCUMENT_UPLOAD)],
)
async def delete_cad_roof_decision(
    project_id: uuid.UUID,
    job_id: uuid.UUID,
    page_index: int,
    view: int,
    area_id: AreaId,
    walls_sha256: SeenWalls,
    session: SessionDep,
    context: AuthDep,
    storage: StorageDep,
) -> CadRoofSheetRead:
    """409 `CAD_ROOF_OUTDATED` - лист пересчитан после показа ведомости."""
    sheet, walls, key = await _view(session, storage, context, project_id, job_id, page_index, view)
    _require_seen_walls(walls, walls_sha256)
    frame = await cad_roof.sheet_frame(session, storage, parent=sheet.parent, key=key)
    await cad_roof.delete_decision(
        session, key=key, document=walls.document, frame=frame, area_id=area_id
    )
    result = await cad_roof.stored_roof_sheet(
        session, key=key, document=walls.document, walls_sha256=walls.sha256, frame=frame
    )
    await session.commit()
    return result


@router.delete(
    f"{VIEW_PATH}/lost-decisions",
    response_model=CadRoofSheetRead,
    summary="Удалить решения, не нашедшие участка кровли",
    dependencies=[require(Permission.DOCUMENT_UPLOAD)],
)
async def delete_cad_roof_lost_decisions(
    project_id: uuid.UUID,
    job_id: uuid.UUID,
    page_index: int,
    view: int,
    walls_sha256: SeenWalls,
    session: SessionDep,
    context: AuthDep,
    storage: StorageDep,
) -> CadRoofSheetRead:
    """400/422 `VALIDATION_FAILED` - кровля не посчитана; `CAD_CALIBRATION_REQUIRED` - нет кадра;
    409 `CAD_ROOF_OUTDATED` - лист пересчитан после показа ведомости."""
    sheet, walls, key = await _view(session, storage, context, project_id, job_id, page_index, view)
    _require_seen_walls(walls, walls_sha256)
    frame = await cad_roof.sheet_frame(session, storage, parent=sheet.parent, key=key)
    await cad_roof.delete_lost_decisions(session, key=key, document=walls.document, frame=frame)
    result = await cad_roof.stored_roof_sheet(
        session, key=key, document=walls.document, walls_sha256=walls.sha256, frame=frame
    )
    await session.commit()
    return result


# Отдельная группа под общим требованием опознания; флаг пространства - на самом `router`.
qa_router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_authenticated)])
qa_router.include_router(router)
