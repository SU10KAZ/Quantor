"""Снимок модели здания для главной (ADR-0077): записать из «Здания», показать в списке и «Обзоре».

Подключается в `cad_building3d.router` и вместе с ним закрыт флагом пространства `cad.export`;
доступ - по пространству и проекту, чужое - 404.
"""

from __future__ import annotations

import uuid
from typing import Any, Final

from fastapi import APIRouter, Request, Response, status

from app.api.v1.deps import AuthDep, SessionDep, StorageDep, require
from app.auth.context import AuthContext
from app.auth.permissions import Permission
from app.errors import not_found
from app.models import Project
from app.services import building_snapshot
from app.services import projects as projects_service
from app.services.cad_preview_cache import etag_matches

router = APIRouter(tags=["cad-building3d"])

_PATH: Final = "/projects/{project_id}/cad/building3d/snapshot"
_IMAGE: Final[dict[str, Any]] = {
    media: {"schema": {"type": "string", "format": "binary"}}
    for media in building_snapshot.MEDIA_TYPES
}


async def _project(session: SessionDep, context: AuthContext, project_id: uuid.UUID) -> Project:
    project = await projects_service.get_project(
        session, workspace_id=context.tenant, project_id=project_id
    )
    if project is None:
        raise not_found("Проект")
    return project


@router.put(
    _PATH,
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    operation_id="write_cad_building_snapshot",
    summary="Сохранить снимок модели здания (WebP или PNG до 1 МБ); прежний заменяется",
    dependencies=[require(Permission.DOCUMENT_UPLOAD)],
    openapi_extra={"requestBody": {"required": True, "content": _IMAGE}},
)
async def write_cad_building_snapshot(
    project_id: uuid.UUID,
    request: Request,
    session: SessionDep,
    context: AuthDep,
    storage: StorageDep,
) -> Response:
    """Тело - сам файл изображения. Картинка - иллюстрация, в расчёт и итоги не входит."""
    project = await _project(session, context, project_id)
    length = request.headers.get("content-length", "")
    snapshot = await building_snapshot.receive(
        request.stream(),
        declared_type=request.headers.get("content-type", ""),
        declared_size=int(length) if length.isdigit() else None,
    )
    await building_snapshot.write(
        storage, project, snapshot, kr=request.headers.get("X-Quantor-Snapshot") == "kr-v1"
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    _PATH,
    response_class=Response,
    operation_id="read_cad_building_snapshot",
    summary="Снимок модели здания для главной: только картинка",
    responses={
        200: {"content": _IMAGE},
        304: {"description": "Снимок не менялся"},
    },
    dependencies=[require(Permission.DOCUMENT_READ)],
)
async def read_cad_building_snapshot(
    project_id: uuid.UUID,
    request: Request,
    session: SessionDep,
    context: AuthDep,
    storage: StorageDep,
) -> Response:
    """Иллюстрация «Здания»: ни в расчёт, ни в итоги не входит."""
    project = await _project(session, context, project_id)
    snapshot = await building_snapshot.read(
        storage, project, kr=request.headers.get("X-Quantor-Snapshot") == "kr-v1"
    )
    headers = {
        "ETag": snapshot.etag,
        "Vary": "X-Quantor-Snapshot",
        "Cache-Control": "private, no-cache",
        "X-Content-Type-Options": "nosniff",
    }
    if etag_matches(request.headers.get("if-none-match"), snapshot.etag):
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=headers)
    return Response(snapshot.data, media_type=snapshot.media_type, headers=headers)
