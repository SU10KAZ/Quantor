"""Черновая выгрузка тома КР по маскам в IFC: поставить задание, прочитать отчёт, скачать файл.

Отдельно от выгрузки принятой модели (`cad_model_ifc`), флаги те же: `cad.export` и
`cad.ifc_export`.
"""

from __future__ import annotations

import uuid
from urllib.parse import quote

from fastapi import APIRouter, Depends, status
from fastapi.responses import StreamingResponse

from app.api.v1.deps import AuthDep, SessionDep, StorageDep, require, require_feature
from app.auth.permissions import Permission
from app.auth.resolver import require_authenticated
from app.contracts.cad_mask_ifc import CadMaskIfcRead, CadMaskIfcRequest
from app.contracts.cad_slab_preview import SheetFrame
from app.errors import ErrorCode, http_error, not_found
from app.models import Project
from app.services import cad as cad_service
from app.services import cad_mask_ifc, cad_model_ifc_job
from app.services import cad_mask_ifc_job as export_service
from app.services import projects as projects_service
from app.storage.base import ObjectNotFoundError, StorageUnavailableError
from app.storage.keys import cad_mask_ifc_key, display_filename

router = APIRouter(
    tags=["cad-mask-ifc"],
    dependencies=[require_feature("cad.export"), require_feature(cad_model_ifc_job.FEATURE)],
)


async def _project(session: SessionDep, context: AuthDep, project_id: uuid.UUID) -> Project:
    project = await projects_service.get_project(
        session, workspace_id=context.tenant, project_id=project_id
    )
    if project is None:
        raise not_found("Проект")
    return project


async def _check_revision(session: SessionDep, project: Project, revision_id: uuid.UUID) -> None:
    revision = await cad_service.revision_in_project(
        session, project=project, revision_id=revision_id
    )
    if revision is None:
        raise not_found("Ревизия")


@router.post(
    "/projects/{project_id}/cad/building3d/masks/ifc",
    response_model=CadMaskIfcRead,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Поставить черновую выгрузку тома КР по маскам в IFC; активное задание возвращается",
    dependencies=[require(Permission.DOCUMENT_READ)],
)
async def create_cad_mask_ifc(
    project_id: uuid.UUID, body: CadMaskIfcRequest, session: SessionDep, context: AuthDep
) -> CadMaskIfcRead:
    project = await _project(session, context, project_id)
    await _check_revision(session, project, body.revision_id)
    job = await export_service.schedule(
        session, project=project, revision_id=body.revision_id, frame=body.frame
    )
    result = await export_service.read(session, project, job, body.revision_id, body.frame)
    await session.commit()
    return result


@router.get(
    "/projects/{project_id}/cad/building3d/masks/ifc",
    response_model=CadMaskIfcRead | None,
    summary="Последняя черновая выгрузка тома в одной системе координат: состояние и отчёт",
    dependencies=[require(Permission.DOCUMENT_READ)],
)
async def read_cad_mask_ifc(
    project_id: uuid.UUID,
    revision_id: uuid.UUID,
    frame: SheetFrame,
    session: SessionDep,
    context: AuthDep,
) -> CadMaskIfcRead | None:
    project = await _project(session, context, project_id)
    await _check_revision(session, project, revision_id)
    job = await export_service.latest(session, project, revision_id, frame)
    if job is None:
        return None
    return await export_service.read(session, project, job, revision_id, frame)


@router.get(
    "/projects/{project_id}/cad/building3d/masks/ifc/{job_id}/file",
    summary="Файл IFC черновой выгрузки тома по маскам",
    dependencies=[require(Permission.DOCUMENT_READ)],
    response_class=StreamingResponse,
    responses={
        200: {
            "content": {
                cad_model_ifc_job.IFC_MEDIA_TYPE: {"schema": {"type": "string", "format": "binary"}}
            },
            "description": "IFC4, предварительно, не принято",
        }
    },
)
async def download_cad_mask_ifc(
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
    key = cad_mask_ifc_key(project.id, job.id, job.attempt)
    # До ответа: после заголовков об отсутствии файла уже не сказать.
    try:
        found = await storage.stat(key)
    except ObjectNotFoundError as error:
        raise http_error(ErrorCode.CONTENT_NOT_AVAILABLE) from error
    except StorageUnavailableError as error:
        raise http_error(ErrorCode.STORAGE_UNAVAILABLE) from error
    volume = display_filename(cad_mask_ifc.volume_name(report.filename))
    # Пометка впереди: проводник и список загрузок обрезают конец длинного имени.
    title = f"{display_filename(project.name)} — {volume}"
    # У тома бывает два файла: положение тел в них разное, имена не должны совпасть.
    axes = ", свои оси" if report.frame == "volume" else ""
    name = quote(f"{cad_mask_ifc.PRELIMINARY} — {title}{axes}.ifc")
    disposition = f"attachment; filename=\"{export_service.FILE_NAME}\"; filename*=UTF-8''{name}"
    return StreamingResponse(
        storage.iter_stream(key),
        media_type=cad_model_ifc_job.IFC_MEDIA_TYPE,
        headers={
            "Content-Disposition": disposition,
            "Content-Length": str(found.size),
            "Cache-Control": "private, no-store",
        },
    )


qa_router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_authenticated)])
qa_router.include_router(router)
