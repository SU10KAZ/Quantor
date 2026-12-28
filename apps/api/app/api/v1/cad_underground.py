"""Подземная гидроизоляция объекта (ADR-0073): части, решения, настройки, ведомость.

Маршруты закрыты флагом пространства `cad.export`; чужой проект, лист и состав - 404.
Обводку, размеры и отметки вводит человек, площади считает сервер. Каждая запись возвращает
ведомость целиком.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from app.api.v1.deps import AuthDep, SessionDep, require, require_feature
from app.auth.permissions import Permission
from app.auth.resolver import require_authenticated
from app.contracts.cad_underground import (
    CadUndergroundDecisionsWrite,
    CadUndergroundPartWrite,
    CadUndergroundRead,
    CadUndergroundSettingsWrite,
)
from app.errors import not_found
from app.services import cad_underground, cad_underground_write
from app.services import projects as projects_service

router = APIRouter(tags=["cad-underground"], dependencies=[require_feature("cad.export")])

PATH = "/projects/{project_id}/cad/underground"
SeenLedger = Annotated[
    str,
    Query(min_length=1, max_length=64, description="Отпечаток ведомости, которую видел человек"),
]


class _Ledger:
    """Ведомость своего проекта."""

    def __init__(self, project_id: uuid.UUID, session: SessionDep, context: AuthDep) -> None:
        self.project_id, self.session, self.context = project_id, session, context

    async def check(self) -> None:
        project = await projects_service.get_project(
            self.session, workspace_id=self.context.tenant, project_id=self.project_id
        )
        if project is None:
            raise not_found("Проект")

    async def read(self) -> CadUndergroundRead:
        return await cad_underground.load_ledger(self.session, project_id=self.project_id)

    async def saved(self) -> CadUndergroundRead:
        result = await self.read()
        await self.session.commit()
        return result


LedgerDep = Annotated[_Ledger, Depends()]


@router.get(
    PATH,
    response_model=CadUndergroundRead,
    summary="Подземная гидроизоляция объекта: части, итоги, предупреждения",
    dependencies=[require(Permission.DOCUMENT_READ)],
)
async def read_cad_underground(ledger: LedgerDep) -> CadUndergroundRead:
    await ledger.check()
    return await ledger.read()


@router.put(
    f"{PATH}/settings",
    response_model=CadUndergroundRead,
    summary="Настройки объекта: отметка нуля, заведение, верх плиты, стыки листов (целиком)",
    dependencies=[require(Permission.DOCUMENT_UPLOAD)],
)
async def put_cad_underground_settings(
    body: CadUndergroundSettingsWrite, ledger: LedgerDep
) -> CadUndergroundRead:
    """409 `CAD_UNDERGROUND_OUTDATED` - ведомость изменили после показа; 404 - лист стыка чужой."""
    await ledger.check()
    await cad_underground_write.put_settings(
        ledger.session,
        project_id=ledger.project_id,
        body=body,
        user_id=ledger.context.principal.user_id,
    )
    return await ledger.saved()


@router.post(
    f"{PATH}/parts",
    response_model=CadUndergroundRead,
    status_code=status.HTTP_201_CREATED,
    summary="Добавить часть",
    dependencies=[require(Permission.DOCUMENT_UPLOAD)],
)
async def create_cad_underground_part(
    body: CadUndergroundPartWrite, ledger: LedgerDep
) -> CadUndergroundRead:
    """422 `GEOMETRY_INVALID` - контур плиты пересекает сам себя; 409 `CAD_UNDERGROUND_OUTDATED` -
    ведомость изменили после показа. Без калибровки или отметки часть сохраняется, но площади у неё
    нет - причина в `reasons`."""
    await ledger.check()
    await cad_underground_write.save_part(
        ledger.session,
        project_id=ledger.project_id,
        part_id=None,
        body=body,
        user_id=ledger.context.principal.user_id,
    )
    return await ledger.saved()


@router.put(
    f"{PATH}/parts/decisions",
    response_model=CadUndergroundRead,
    summary="Принять, не считать или вернуть на проверку несколько частей (целиком или никак)",
    dependencies=[require(Permission.DOCUMENT_UPLOAD)],
)
async def put_cad_underground_decisions(
    body: CadUndergroundDecisionsWrite, ledger: LedgerDep
) -> CadUndergroundRead:
    """Подтверждает и действующую калибровку листа (`calibration_changed`)."""
    await ledger.check()
    await cad_underground_write.put_decisions(
        ledger.session, project_id=ledger.project_id, body=body
    )
    return await ledger.saved()


@router.put(
    f"{PATH}/parts/{{part_id}}",
    response_model=CadUndergroundRead,
    summary="Заменить часть целиком",
    dependencies=[require(Permission.DOCUMENT_UPLOAD)],
)
async def replace_cad_underground_part(
    part_id: uuid.UUID, body: CadUndergroundPartWrite, ledger: LedgerDep
) -> CadUndergroundRead:
    """Отказы - как у создания."""
    await ledger.check()
    await cad_underground_write.save_part(
        ledger.session,
        project_id=ledger.project_id,
        part_id=part_id,
        body=body,
        user_id=ledger.context.principal.user_id,
    )
    return await ledger.saved()


@router.delete(
    f"{PATH}/parts/{{part_id}}",
    response_model=CadUndergroundRead,
    summary="Удалить часть",
    dependencies=[require(Permission.DOCUMENT_UPLOAD)],
)
async def delete_cad_underground_part(
    part_id: uuid.UUID, seen_sha256: SeenLedger, ledger: LedgerDep
) -> CadUndergroundRead:
    """409 `CAD_UNDERGROUND_OUTDATED` - ведомость изменили после показа."""
    await ledger.check()
    await cad_underground_write.delete_part(
        ledger.session, project_id=ledger.project_id, part_id=part_id, seen_sha256=seen_sha256
    )
    return await ledger.saved()


# Отдельная группа под общим требованием опознания; флаг пространства - на самом `router`.
qa_router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_authenticated)])
qa_router.include_router(router)
