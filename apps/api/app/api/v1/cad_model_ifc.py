"""Выгрузка модели «Здания» в IFC (ADR-0071): поставить задание, прочитать отчёт, скачать файл.

Файл пишет задание `cad_model_ifc` основного исполнителя: на большом здании это дольше предела
прокси. Маршруты закрыты двумя флагами пространства: `cad.export` и `cad.ifc_export`.
"""

from __future__ import annotations

import uuid
from urllib.parse import quote

from fastapi import APIRouter, Depends, status
from fastapi.responses import StreamingResponse

from app.api.v1.deps import AuthDep, SessionDep, StorageDep, require, require_feature
from app.auth.permissions import Permission
from app.auth.resolver import require_authenticated
from app.contracts.cad_model_ifc import CadModelIfcRead
from app.errors import ErrorCode, http_error, not_found
from app.models import Project
from app.services import cad_model_ifc_job as export_service
from app.services import projects as projects_service
from app.storage.base import ObjectNotFoundError, StorageUnavailableError
from app.storage.keys import display_filename, model_ifc_key

router = APIRouter(
    tags=["cad-model-ifc"],
    dependencies=[require_feature("cad.export"), require_feature(export_service.FEATURE)],
)


async def _project(session: SessionDep, context: AuthDep, project_id: uuid.UUID) -> Project:
    project = await projects_service.get_project(
        session, workspace_id=context.tenant, project_id=project_id
    )
    if project is None:
        raise not_found("Проект")
    return project


@router.post(
    "/projects/{project_id}/cad/building3d/ifc",
    response_model=CadModelIfcRead,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Поставить выгрузку модели «Здания» в IFC; активное задание возвращается",
    dependencies=[require(Permission.DOCUMENT_READ)],
)
async def create_cad_model_ifc(
    project_id: uuid.UUID, session: SessionDep, context: AuthDep
) -> CadModelIfcRead:
    project = await _project(session, context, project_id)
    job = await export_service.schedule(session, project=project)
    result = await export_service.read(session, project, job)
    await session.commit()
    return result


@router.get(
    "/projects/{project_id}/cad/building3d/ifc",
    response_model=CadModelIfcRead | None,
    summary="Последняя выгрузка модели «Здания» в IFC: состояние и отчёт",
    dependencies=[require(Permission.DOCUMENT_READ)],
)
async def read_cad_model_ifc(
    project_id: uuid.UUID, session: SessionDep, context: AuthDep
) -> CadModelIfcRead | None:
    project = await _project(session, context, project_id)
    job = await export_service.latest(session, project)
    return None if job is None else await export_service.read(session, project, job)


@router.get(
    "/projects/{project_id}/cad/building3d/ifc/{job_id}/file",
    summary="Файл IFC готовой выгрузки",
    dependencies=[require(Permission.DOCUMENT_READ)],
    response_class=StreamingResponse,
    responses={
        200: {
            "content": {
                export_service.IFC_MEDIA_TYPE: {"schema": {"type": "string", "format": "binary"}}
            },
            "description": "IFC4",
        }
    },
)
async def download_cad_model_ifc(
    project_id: uuid.UUID,
    job_id: uuid.UUID,
    session: SessionDep,
    context: AuthDep,
    storage: StorageDep,
) -> StreamingResponse:
    project = await _project(session, context, project_id)
    job = await export_service.find(session, project, job_id)
    report = None if job is None else export_service.report_of(job)
    if job is None or report is None:
        raise not_found("Файл IFC")
    key = model_ifc_key(project.id, job.id, job.attempt)
    # До ответа: после заголовков об отсутствии файла уже не сказать.
    try:
        found = await storage.stat(key)
    except ObjectNotFoundError as error:
        raise http_error(ErrorCode.CONTENT_NOT_AVAILABLE) from error
    except StorageUnavailableError as error:
        raise http_error(ErrorCode.STORAGE_UNAVAILABLE) from error
    name = quote(f"{display_filename(project.name)}.ifc")
    return StreamingResponse(
        storage.iter_stream(key),
        media_type=export_service.IFC_MEDIA_TYPE,
        headers={
            "Content-Disposition": f"attachment; filename=\"model.ifc\"; filename*=UTF-8''{name}",
            "Content-Length": str(found.size),
            "Cache-Control": "private, no-store",
        },
    )


qa_router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_authenticated)])
qa_router.include_router(router)
