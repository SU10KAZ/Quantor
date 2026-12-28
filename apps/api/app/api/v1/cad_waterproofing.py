"""Гидроизоляция мокрых помещений во вкладке CAD (ADR-0072): составы, ведомость, решения.

Маршруты закрыты флагом пространства `cad.export`; доступ - по пространству, проекту и ревизии,
чужое - 404. Грани даёт движок, состав, решение и ручной контур - человек.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Response, status

from app.api.v1.cad_constructions import _load_walls, _Sheet, _sheet, _Walls
from app.api.v1.deps import AuthDep, SessionDep, StorageDep, require, require_feature
from app.auth.permissions import Permission
from app.auth.resolver import require_authenticated
from app.contracts.cad_waterproofing import (
    CadWaterproofingTemplatePatch,
    CadWaterproofingTemplateRead,
    CadWaterproofingTemplateWrite,
    CadWetManualRoomWrite,
    CadWetRoomDecisionsWrite,
    CadWetSheetRead,
)
from app.errors import DomainError, ErrorCode, not_found
from app.models import CadWaterproofingTemplate, Job
from app.services import (
    cad_waterproofing,
    cad_waterproofing_templates,
    cad_waterproofing_write,
)
from app.services import projects as projects_service
from app.services.cad_finishes import FinishFrame
from app.services.cad_waterproofing_sheet import WetSheetKey
from app.services.cad_waterproofing_views import ViewArea, view_area

router = APIRouter(tags=["cad-waterproofing"], dependencies=[require_feature("cad.export")])

TEMPLATES_PATH = "/projects/{project_id}/cad/waterproofing-templates"
VIEW_PATH = "/projects/{project_id}/cad/{job_id}/views/{page_index}/{view}/wet-rooms"
RoomId = Annotated[str, Path(min_length=1, max_length=64)]
SeenWalls = Annotated[
    str,
    Query(min_length=1, max_length=64, description="Отпечаток расчёта, который видел человек"),
]


async def _require_project(session: SessionDep, context: AuthDep, project_id: uuid.UUID) -> None:
    project = await projects_service.get_project(
        session, workspace_id=context.tenant, project_id=project_id
    )
    if project is None:
        raise not_found("Проект")


async def _template(
    session: SessionDep, context: AuthDep, project_id: uuid.UUID, template_id: uuid.UUID
) -> CadWaterproofingTemplate:
    await _require_project(session, context, project_id)
    row = await cad_waterproofing_templates.get_template(
        session, project_id=project_id, template_id=template_id
    )
    if row is None:
        raise not_found("Состав гидроизоляции")
    return row


class _View:
    """Вид листа своего проекта с последним расчётом конструкций."""

    def __init__(
        self,
        project_id: uuid.UUID,
        job_id: uuid.UUID,
        page_index: int,
        view: int,
        session: SessionDep,
        context: AuthDep,
        storage: StorageDep,
    ) -> None:
        self.project_id, self.job_id = project_id, job_id
        self.page_index, self.view = page_index, view
        self.session, self.context, self.storage = session, context, storage

    async def load(self) -> tuple[_Sheet, _Walls, WetSheetKey]:
        await _require_project(self.session, self.context, self.project_id)
        sheet = await _sheet(
            self.session, self.context, self.project_id, self.job_id, self.page_index, self.view
        )
        walls = await _load_walls(self.session, self.storage, sheet)
        key = WetSheetKey(self.project_id, sheet.revision_id, self.page_index, self.view)
        return sheet, walls, key

    async def for_write(
        self, seen_sha256: str
    ) -> tuple[Job, _Walls, WetSheetKey, FinishFrame | None]:
        """Решают по той ведомости, которую видел человек. Хранилище - до блокировки."""
        sheet, walls, key = await self.load()
        if seen_sha256 != walls.sha256:
            raise DomainError(ErrorCode.CAD_WET_OUTDATED)
        frame = await cad_waterproofing.sheet_frame(
            self.session, self.storage, parent=sheet.parent, key=key
        )
        return sheet.parent, walls, key, frame

    async def area(
        self, parent: Job, key: WetSheetKey, frame: FinishFrame | None
    ) -> ViewArea | None:
        """Границы вида для ручного контура - тоже до блокировки."""
        if frame is None:
            return None
        return await view_area(
            self.storage,
            parent=parent,
            revision_id=key.revision_id,
            page_index=key.page_index,
            view=key.view,
            frame=frame,
        )

    async def saved(
        self, parent: Job, walls: _Walls, key: WetSheetKey, frame: FinishFrame | None
    ) -> CadWetSheetRead:
        """Ведомость после записи и фиксация."""
        result = await cad_waterproofing.stored_wet_sheet(
            self.session,
            parent=parent,
            key=key,
            document=walls.document,
            walls_sha256=walls.sha256,
            frame=frame,
        )
        await self.session.commit()
        return result


ViewDep = Annotated[_View, Depends()]


@router.get(
    TEMPLATES_PATH,
    response_model=list[CadWaterproofingTemplateRead],
    summary="Составы гидроизоляции проекта",
    dependencies=[require(Permission.DOCUMENT_READ)],
)
async def list_cad_waterproofing_templates(
    project_id: uuid.UUID, session: SessionDep, context: AuthDep
) -> list[CadWaterproofingTemplateRead]:
    await _require_project(session, context, project_id)
    return await cad_waterproofing_templates.read_templates(session, project_id=project_id)


@router.post(
    TEMPLATES_PATH,
    response_model=CadWaterproofingTemplateRead,
    status_code=status.HTTP_201_CREATED,
    summary="Создать состав гидроизоляции проекта",
    dependencies=[require(Permission.DOCUMENT_UPLOAD)],
)
async def create_cad_waterproofing_template(
    project_id: uuid.UUID,
    body: CadWaterproofingTemplateWrite,
    session: SessionDep,
    context: AuthDep,
) -> CadWaterproofingTemplateRead:
    """409 `CAD_WATERPROOFING_TEMPLATE_NAME_TAKEN` - название занято."""
    await _require_project(session, context, project_id)
    row = await cad_waterproofing_templates.create_template(
        session, project_id=project_id, body=body, user_id=context.principal.user_id
    )
    result = cad_waterproofing_templates.template_read(row)
    await session.commit()
    return result


@router.patch(
    f"{TEMPLATES_PATH}/{{template_id}}",
    response_model=CadWaterproofingTemplateRead,
    summary="Изменить состав гидроизоляции",
    dependencies=[require(Permission.DOCUMENT_UPLOAD)],
)
async def update_cad_waterproofing_template(
    project_id: uuid.UUID,
    template_id: uuid.UUID,
    body: CadWaterproofingTemplatePatch,
    session: SessionDep,
    context: AuthDep,
) -> CadWaterproofingTemplateRead:
    row = await _template(session, context, project_id, template_id)
    row = await cad_waterproofing_templates.update_template(session, row=row, body=body)
    result = cad_waterproofing_templates.template_read(row)
    await session.commit()
    return result


@router.delete(
    f"{TEMPLATES_PATH}/{{template_id}}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Удалить состав гидроизоляции (у принятых помещений состав снимается)",
    dependencies=[require(Permission.DOCUMENT_UPLOAD)],
)
async def delete_cad_waterproofing_template(
    project_id: uuid.UUID, template_id: uuid.UUID, session: SessionDep, context: AuthDep
) -> Response:
    row = await _template(session, context, project_id, template_id)
    await cad_waterproofing_templates.delete_template(session, row=row)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    VIEW_PATH,
    response_model=CadWetSheetRead,
    summary="Мокрые помещения вида листа: решения, суммы, предупреждения",
    dependencies=[require(Permission.DOCUMENT_READ)],
)
async def read_cad_wet_rooms(sheet_view: ViewDep) -> CadWetSheetRead:
    sheet, walls, key = await sheet_view.load()
    return await cad_waterproofing.load_wet_sheet(
        sheet_view.session,
        sheet_view.storage,
        parent=sheet.parent,
        key=key,
        document=walls.document,
        walls_sha256=walls.sha256,
    )


@router.put(
    f"{VIEW_PATH}/decisions",
    response_model=CadWetSheetRead,
    summary="Принять или исключить помещения, не считать марки без грани (целиком или никак)",
    dependencies=[require(Permission.DOCUMENT_UPLOAD)],
)
async def put_cad_wet_room_decisions(
    body: CadWetRoomDecisionsWrite, sheet_view: ViewDep
) -> CadWetSheetRead:
    """409 `CAD_WET_OUTDATED` - лист пересчитан после показа ведомости; `CAD_CALIBRATION_REQUIRED` -
    кадр не подтверждён. 422 `VALIDATION_FAILED` - в пачке есть помещение с замечаниями."""
    parent, walls, key, frame = await sheet_view.for_write(body.walls_sha256)
    await cad_waterproofing_write.put_decisions(
        sheet_view.session,
        key=key,
        document=walls.document,
        frame=frame,
        items=body.decisions,
        user_id=sheet_view.context.principal.user_id,
    )
    return await sheet_view.saved(parent, walls, key, frame)


@router.delete(
    f"{VIEW_PATH}/decisions/lost",
    response_model=CadWetSheetRead,
    summary="Удалить решения, не нашедшие помещения",
    dependencies=[require(Permission.DOCUMENT_UPLOAD)],
)
async def delete_cad_wet_room_lost_decisions(
    walls_sha256: SeenWalls, sheet_view: ViewDep
) -> CadWetSheetRead:
    """422 `VALIDATION_FAILED` - помещения не посчитаны; 409 - нет кадра или расчёт обновился."""
    parent, walls, key, frame = await sheet_view.for_write(walls_sha256)
    await cad_waterproofing_write.delete_lost_decisions(
        sheet_view.session, key=key, document=walls.document, frame=frame
    )
    return await sheet_view.saved(parent, walls, key, frame)


@router.post(
    f"{VIEW_PATH}/manual",
    response_model=CadWetSheetRead,
    status_code=status.HTTP_201_CREATED,
    summary="Обвести помещение без грани",
    dependencies=[require(Permission.DOCUMENT_UPLOAD)],
)
async def create_cad_wet_manual_room(
    body: CadWetManualRoomWrite, sheet_view: ViewDep
) -> CadWetSheetRead:
    """422 `GEOMETRY_INVALID` - контур пересекает сам себя, `VALIDATION_FAILED` - контур выходит за
    границы вида (у другого вида страницы свой масштаб); 409 `CAD_CALIBRATION_REQUIRED` - кадр
    листа не подтверждён, `CAD_WET_OUTDATED` - лист пересчитан после показа ведомости."""
    parent, walls, key, frame = await sheet_view.for_write(body.walls_sha256)
    await cad_waterproofing_write.add_manual_room(
        sheet_view.session,
        key=key,
        document=walls.document,
        frame=frame,
        area=await sheet_view.area(parent, key, frame),
        body=body,
        user_id=sheet_view.context.principal.user_id,
    )
    return await sheet_view.saved(parent, walls, key, frame)


@router.delete(
    f"{VIEW_PATH}/{{room_id}}",
    response_model=CadWetSheetRead,
    summary="Снять решение по помещению или марке либо удалить ручной контур",
    dependencies=[require(Permission.DOCUMENT_UPLOAD)],
)
async def delete_cad_wet_room(
    room_id: RoomId, walls_sha256: SeenWalls, sheet_view: ViewDep
) -> CadWetSheetRead:
    """409 `CAD_WET_OUTDATED` - лист пересчитан после показа ведомости."""
    parent, walls, key, frame = await sheet_view.for_write(walls_sha256)
    await cad_waterproofing_write.delete_room(
        sheet_view.session, key=key, document=walls.document, frame=frame, room_id=room_id
    )
    return await sheet_view.saved(parent, walls, key, frame)


# Отдельная группа под общим требованием опознания; флаг пространства - на самом `router`.
qa_router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_authenticated)])
qa_router.include_router(router)
