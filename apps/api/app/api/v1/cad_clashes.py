"""Коллизии АР и КР (ADR-0080). Все выгрузки используют сохранённый отчёт."""

from __future__ import annotations

import hashlib
import uuid
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field

from app.api.v1.deps import AuthDep, FeatureCheck, SessionDep, SettingsDep, StorageDep, require
from app.auth.permissions import Permission
from app.auth.resolver import require_authenticated
from app.contracts.cad_clashes import ClashDecisionState, ClashItemRead, ClashReportRead
from app.errors import DomainError, ErrorCode, not_found
from app.models import Project
from app.services import cad_clash_decisions, cad_clash_report, projects
from app.services.cad_clash_report_xlsx import build_clash_report_xlsx
from app.services.cad_preview_cache import etag_matches

_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_BCF = "application/octet-stream"
_BINARY = {"schema": {"type": "string", "format": "binary"}}


class _ClashFeatureCheck(FeatureCheck):
    """Выключенный пилот скрывает отчёт так же, как отсутствующий файл."""

    async def __call__(self, session: SessionDep, settings: SettingsDep, context: AuthDep) -> None:
        try:
            await super().__call__(session, settings, context)
        except DomainError as error:
            if error.code is not ErrorCode.FEATURE_DISABLED:
                raise
            raise not_found("Отчёт о коллизиях") from error


router = APIRouter(
    prefix="/projects/{project_id}/cad/clashes",
    tags=["cad-clashes"],
    dependencies=[Depends(_ClashFeatureCheck("cad.clashes")), require(Permission.DOCUMENT_READ)],
)


async def _project(project_id: uuid.UUID, session: SessionDep, context: AuthDep) -> Project:
    project = await projects.get_project(
        session, workspace_id=context.tenant, project_id=project_id
    )
    if project is None:
        raise not_found("Проект")
    return project


ProjectDep = Annotated[Project, Depends(_project)]


async def _report(project: ProjectDep, session: SessionDep, storage: StorageDep) -> ClashReportRead:
    report = await cad_clash_report.view(session, storage, project)
    if report is None:
        raise not_found("Отчёт о коллизиях")
    return report


ReportDep = Annotated[ClashReportRead, Depends(_report)]


def _clash(fingerprint: str, report: ReportDep) -> ClashItemRead:
    for clash in report.clashes:
        if clash.clash_fingerprint == fingerprint:
            return clash
    raise not_found("Отпечаток коллизии")


ClashDep = Annotated[ClashItemRead, Depends(_clash)]


class ClashDecisionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    project_id: uuid.UUID
    clash_fingerprint: str
    state: ClashDecisionState
    dismiss_reason: str | None
    remark_revision_id: uuid.UUID | None
    remark_key: str | None
    decided_by: uuid.UUID | None
    decided_at: datetime | None
    created_at: datetime
    updated_at: datetime


class ClashDismissWrite(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    reason: str = Field(min_length=1, max_length=cad_clash_decisions.MAX_REASON_LENGTH)


@router.get(
    "",
    summary="Последняя сохранённая сверка АР и КР",
    response_model=ClashReportRead,
    responses={304: {"description": "Отчёт не изменился"}},
)
async def read_cad_clashes(request: Request, report: ReportDep, session: SessionDep) -> Response:
    # И решения, и признак устаревания могут измениться после записи файла.
    report = await cad_clash_decisions.attach_decisions(session, report.project_id, report)
    data = report.model_dump_json().encode()
    etag = f'"{hashlib.sha256(data).hexdigest()}"'
    headers = {"ETag": etag, "Cache-Control": "private, no-cache"}
    if etag_matches(request.headers.get("if-none-match"), etag):
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=headers)
    return Response(data, media_type="application/json", headers=headers)


@router.post(
    "/{fingerprint}/promote",
    summary="Создать замечание по подтверждённой коллизии",
    dependencies=[require(Permission.CAD_REMARK)],
)
async def promote_cad_clash(
    project: ProjectDep, clash: ClashDep, session: SessionDep, context: AuthDep
) -> ClashDecisionRead:
    try:
        decision = await cad_clash_decisions.promote_clash(
            session,
            project_id=project.id,
            clash=clash,
            user_id=context.principal.user_id,
            display_name=context.principal.display_name,
        )
    except ValueError as error:
        raise DomainError(ErrorCode.VALIDATION_FAILED, str(error)) from error
    result = ClashDecisionRead.model_validate(decision)
    await session.commit()
    return result


@router.post(
    "/{fingerprint}/dismiss",
    summary="Отклонить коллизию с указанием причины",
    dependencies=[require(Permission.CAD_REMARK)],
)
async def dismiss_cad_clash(
    project: ProjectDep,
    clash: ClashDep,
    body: ClashDismissWrite,
    session: SessionDep,
    context: AuthDep,
) -> ClashDecisionRead:
    try:
        decision = await cad_clash_decisions.dismiss_clash(
            session,
            project_id=project.id,
            fingerprint=clash.clash_fingerprint,
            reason=body.reason,
            user_id=context.principal.user_id,
        )
    except ValueError as error:
        raise DomainError(ErrorCode.VALIDATION_FAILED, str(error)) from error
    result = ClashDecisionRead.model_validate(decision)
    await session.commit()
    return result


def _attachment(content: bytes | str, media_type: str, filename: str) -> Response:
    return Response(
        content,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get(
    "/html",
    summary="Автономный отчёт о коллизиях для просмотра и печати",
    response_class=Response,
    responses={200: {"content": {"text/html": _BINARY}}},
)
async def download_cad_clashes_html(report: ReportDep, session: SessionDep) -> Response:
    from app.services.cad_clash_report_html import render_clash_report_html

    report = await cad_clash_decisions.attach_decisions(session, report.project_id, report)
    response = _attachment(render_clash_report_html(report), "text/html", "clashes.html")
    response.headers["Content-Security-Policy"] = (
        "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; "
        "frame-ancestors 'none'; form-action 'none'"
    )
    return response


@router.get(
    "/xlsx",
    summary="Сверка АР и КР в Excel",
    response_class=Response,
    responses={200: {"content": {_XLSX: _BINARY}}},
)
async def download_cad_clashes_xlsx(report: ReportDep, session: SessionDep) -> Response:
    report = await cad_clash_decisions.attach_decisions(session, report.project_id, report)
    return _attachment(build_clash_report_xlsx(report), _XLSX, "clashes.xlsx")


@router.get(
    "/bcfzip",
    summary="Коллизии АР и КР в формате BCF 2.1",
    response_class=Response,
    responses={200: {"content": {_BCF: _BINARY}}},
)
async def download_cad_clashes_bcfzip(report: ReportDep, session: SessionDep) -> Response:
    from app.services.cad_clash_report_bcf import build_clash_report_bcfzip

    report = await cad_clash_decisions.attach_decisions(session, report.project_id, report)
    return _attachment(build_clash_report_bcfzip(report), _BCF, "clashes.bcfzip")


class ClashRunRead(BaseModel):
    project_id: uuid.UUID
    accepted: Literal[True] = True
    queued: Literal[False] = False


@router.post(
    "/run",
    summary="Принять запрос на сверку АР и КР без постановки задания",
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[require(Permission.DOCUMENT_UPLOAD)],
)
async def run_cad_clashes(project: ProjectDep) -> ClashRunRead:
    return ClashRunRead(project_id=project.id)


qa_router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_authenticated)])
qa_router.include_router(router)
