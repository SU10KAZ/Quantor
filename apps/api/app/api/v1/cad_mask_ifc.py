"""Черновая выгрузка тома КР по маскам в IFC: поставить задание, прочитать отчёт, скачать файл.

Отдельно от выгрузки принятой модели (`cad_model_ifc`), флаги те же: `cad.export` и
`cad.ifc_export`, профиль файла - `cad.ifc_reference_view`, проверка - `cad.ifc_verify`.
"""

from __future__ import annotations

import uuid
from urllib.parse import quote

from fastapi import APIRouter, Depends, status
from fastapi.responses import StreamingResponse

from app.api.v1.deps import AuthDep, SessionDep, SettingsDep, StorageDep, require, require_feature
from app.auth.permissions import Permission
from app.auth.resolver import require_authenticated
from app.contracts.cad_mask_ifc import CadMaskIfcRead, CadMaskIfcReport, CadMaskIfcRequest
from app.contracts.cad_slab_preview import SheetFrame
from app.domain import JobStatus
from app.errors import ErrorCode, http_error, not_found
from app.models import Project
from app.services import cad as cad_service
from app.services import cad_mask_ifc, cad_model_ifc_job
from app.services import cad_mask_ifc_job as export_service
from app.services import projects as projects_service
from app.storage.base import ObjectNotFoundError, StorageUnavailableError
from app.storage.keys import cad_mask_ifc_key, cad_mask_ifc_report_key, display_filename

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


async def _view_definition(session: SessionDep, settings: SettingsDep, project: Project) -> str:
    """Профиль файла, действующий сейчас в пространстве проекта."""
    reference = await cad_model_ifc_job.reference_view_enabled(
        session, settings, project.workspace_id
    )
    return cad_model_ifc_job.VIEW_REFERENCE_12 if reference else cad_model_ifc_job.VIEW_COORDINATION


async def _file_size(storage: StorageDep, key: str) -> int:
    # До ответа: после заголовков об отсутствии файла уже не сказать.
    try:
        return (await storage.stat(key)).size
    except ObjectNotFoundError as error:
        raise http_error(ErrorCode.CONTENT_NOT_AVAILABLE) from error
    except StorageUnavailableError as error:
        raise http_error(ErrorCode.STORAGE_UNAVAILABLE) from error


def _title(project: Project, report: CadMaskIfcReport) -> str:
    """Имя для скачивания без расширения."""
    volume = display_filename(cad_mask_ifc.volume_name(report.filename))
    # У тома бывает два файла: положение тел в них разное, имена не должны совпасть.
    axes = ", свои оси" if report.frame == "volume" else ""
    # Пометка впереди: проводник и список загрузок обрезают конец длинного имени.
    return f"{cad_mask_ifc.PRELIMINARY} — {display_filename(project.name)} — {volume}{axes}"


@router.post(
    "/projects/{project_id}/cad/building3d/masks/ifc",
    response_model=CadMaskIfcRead,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Поставить черновую выгрузку тома КР по маскам в IFC; активное задание возвращается",
    dependencies=[require(Permission.DOCUMENT_READ)],
)
async def create_cad_mask_ifc(
    project_id: uuid.UUID,
    body: CadMaskIfcRequest,
    session: SessionDep,
    context: AuthDep,
    settings: SettingsDep,
) -> CadMaskIfcRead:
    project = await _project(session, context, project_id)
    await _check_revision(session, project, body.revision_id)
    job = await export_service.schedule(
        session,
        project=project,
        revision_id=body.revision_id,
        frame=body.frame,
        view_definition=await _view_definition(session, settings, project),
    )
    verify = await cad_model_ifc_job.verify_enabled(session, settings, project.workspace_id)
    result = await export_service.read(
        session, project, job, body.revision_id, body.frame, include_verification=verify
    )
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
    settings: SettingsDep,
) -> CadMaskIfcRead | None:
    project = await _project(session, context, project_id)
    await _check_revision(session, project, revision_id)
    job = await export_service.latest(
        session,
        project,
        revision_id,
        frame,
        view_definition=await _view_definition(session, settings, project),
    )
    if job is None:
        return None
    verify = await cad_model_ifc_job.verify_enabled(session, settings, project.workspace_id)
    return await export_service.read(
        session, project, job, revision_id, frame, include_verification=verify
    )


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
    size = await _file_size(storage, key)
    name = quote(f"{_title(project, report)}.ifc")
    disposition = f"attachment; filename=\"{export_service.FILE_NAME}\"; filename*=UTF-8''{name}"
    return StreamingResponse(
        storage.iter_stream(key),
        media_type=cad_model_ifc_job.IFC_MEDIA_TYPE,
        headers={
            "Content-Disposition": disposition,
            "Content-Length": str(size),
            "Cache-Control": "private, no-store",
        },
    )


@router.get(
    "/projects/{project_id}/cad/building3d/masks/ifc/{job_id}/report",
    summary="Скачать отчёт проверки черновой выгрузки тома в IFC",
    dependencies=[
        require_feature(cad_model_ifc_job.FEATURE_VERIFY),
        require(Permission.DOCUMENT_READ),
    ],
    response_class=StreamingResponse,
    responses={
        200: {
            "content": {"text/html": {"schema": {"type": "string", "format": "binary"}}},
            "description": "Отчёт проверки IFC",
        }
    },
)
async def download_cad_mask_ifc_report(
    project_id: uuid.UUID,
    job_id: uuid.UUID,
    session: SessionDep,
    context: AuthDep,
    storage: StorageDep,
) -> StreamingResponse:
    project = await _project(session, context, project_id)
    export = await export_service.find(session, project, job_id)
    report = None if export is None else export_service.report_of(export)
    if export is None or report is None:
        raise not_found("Выгрузка IFC")
    verification = await cad_model_ifc_job.find_verification(session, project, export)
    if (
        verification is None
        or verification.status is not JobStatus.SUCCEEDED
        or verification.payload.get("report_ready") is not True
    ):
        raise not_found("Отчёт проверки IFC")
    key = cad_mask_ifc_report_key(project.id, export.id, export.attempt)
    size = await _file_size(storage, key)
    name = quote(f"{_title(project, report)} — проверка IFC.html")
    return StreamingResponse(
        storage.iter_stream(key),
        media_type=cad_model_ifc_job.REPORT_MEDIA_TYPE,
        headers={
            "Content-Disposition": (
                f"attachment; filename=\"ifc-verification-report.html\"; filename*=UTF-8''{name}"
            ),
            "Content-Length": str(size),
            "Content-Security-Policy": (
                "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; "
                "frame-ancestors 'none'; form-action 'none'"
            ),
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        },
    )


qa_router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_authenticated)])
qa_router.include_router(router)
