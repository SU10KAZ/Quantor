"""Полистовой статус конструктива КР и маски монолита (ADR-0002, ADR-0036).

Маршруты закрыты флагом пространства `cad.export` на сервере; доступ — по пространству,
проекту и ревизии, чужое — 404. Подключается раньше `cad.qa_router`: путь `/monolith/...`
не должен попадать под `/{job_id}`.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Path, status

from app.api.v1.cad import _scope
from app.api.v1.deps import (
    AuthDep,
    SessionDep,
    SettingsDep,
    StorageDep,
    require,
    require_feature,
)
from app.auth.permissions import Permission
from app.auth.resolver import require_authenticated
from app.contracts.cad_frame_review import CadFrameReviewCreate, CadFrameReviewRead
from app.contracts.cad_monolith import (
    CadMonolithJobCreate,
    CadMonolithJobRead,
    CadMonolithRevisionRead,
    CadMonolithSheetMasksRead,
    CadMonolithSheetRead,
    CadMonolithSheetUpdate,
)
from app.contracts.cad_slab_preview import CadSlabEstimateRead
from app.services import cad_frame_review, cad_monolith_estimates
from app.services import cad_monolith as cad_monolith_service

router = APIRouter(
    prefix="/projects/{project_id}/revisions/{revision_id}/cad/monolith",
    tags=["cad-monolith"],
    dependencies=[require_feature("cad.export")],
)


@router.post(
    "/jobs",
    response_model=CadMonolithJobRead,
    status_code=status.HTTP_202_ACCEPTED,
    operation_id="create_cad_monolith_job",
    summary="Поставить распознавание монолита КР по исходному PDF ревизии",
    dependencies=[require(Permission.DOCUMENT_UPLOAD)],
)
async def create_cad_monolith_job(
    project_id: uuid.UUID,
    revision_id: uuid.UUID,
    body: CadMonolithJobCreate,
    session: SessionDep,
    context: AuthDep,
    settings: SettingsDep,
) -> CadMonolithJobRead:
    project, revision = await _scope(session, context, project_id, revision_id)
    job = await cad_monolith_service.schedule(
        session,
        project=project,
        revision=revision,
        page_indexes=body.page_indexes,
        force=body.force,
        settings=settings,
        hints=body.hints,
        run_ai_review=body.run_ai_review,
        max_iterations=body.max_iterations,
        stage_mode=body.stage_mode,
        previous_job_id=body.previous_job_id,
    )
    result = cad_monolith_service.job_to_read(job)
    await session.commit()
    return result


@router.get(
    "/slab-estimate",
    operation_id="read_cad_slab_estimate",
    summary="Предварительные объёмы базовых плит по действующей публикации тома",
    dependencies=[require(Permission.DOCUMENT_READ)],
)
async def read_cad_slab_estimate(
    project_id: uuid.UUID,
    revision_id: uuid.UUID,
    job_id: uuid.UUID,
    session: SessionDep,
    storage: StorageDep,
    context: AuthDep,
) -> CadSlabEstimateRead:
    project, revision = await _scope(session, context, project_id, revision_id)
    return await cad_monolith_estimates.estimate(session, storage, project, revision, job_id)


@router.get(
    "/sheets",
    response_model=CadMonolithRevisionRead,
    operation_id="read_cad_monolith_sheets",
    summary="Полистовой статус конструктива КР и маскирования монолита по ревизии",
    dependencies=[require(Permission.DOCUMENT_READ)],
)
async def read_cad_monolith_sheets(
    project_id: uuid.UUID,
    revision_id: uuid.UUID,
    session: SessionDep,
    context: AuthDep,
    settings: SettingsDep,
) -> CadMonolithRevisionRead:
    await _scope(session, context, project_id, revision_id)
    result = await cad_monolith_service.list_revision_sheets(
        session,
        workspace_id=context.tenant,
        project_id=project_id,
        revision_id=revision_id,
    )
    result.current_generator_version = cad_monolith_service.current_generator_version(settings)
    return result


@router.get(
    "/sheets/{page_index}/masks",
    response_model=CadMonolithSheetMasksRead,
    operation_id="read_cad_monolith_sheet_masks",
    summary="Полигоны масок монолита КР для одного листа ревизии",
    dependencies=[require(Permission.DOCUMENT_READ)],
)
async def read_cad_monolith_sheet_masks(
    project_id: uuid.UUID,
    revision_id: uuid.UUID,
    page_index: Annotated[int, Path(ge=1)],
    session: SessionDep,
    storage: StorageDep,
    context: AuthDep,
    settings: SettingsDep,
) -> CadMonolithSheetMasksRead:
    await _scope(session, context, project_id, revision_id)
    result = await cad_monolith_service.read_sheet_masks(
        session,
        storage,
        workspace_id=context.tenant,
        project_id=project_id,
        revision_id=revision_id,
        page_index=page_index,
    )
    result.current_generator_version = cad_monolith_service.current_generator_version(settings)
    return result


@router.get(
    "/sheets/{page_index}/frame-review",
    operation_id="read_cad_frame_review",
    summary="Получить варианты для замечаний текущей версии листа",
    dependencies=[require(Permission.DOCUMENT_READ)],
)
async def read_cad_frame_review(
    project_id: uuid.UUID,
    revision_id: uuid.UUID,
    page_index: Annotated[int, Path(ge=1)],
    session: SessionDep,
    storage: StorageDep,
    context: AuthDep,
) -> CadFrameReviewRead:
    project, revision = await _scope(session, context, project_id, revision_id)
    return await cad_frame_review.review(session, storage, project, revision, page_index)


@router.post(
    "/sheets/{page_index}/frame-review",
    operation_id="create_cad_frame_review",
    status_code=status.HTTP_202_ACCEPTED,
    summary="Повторно обвести открытые замечания листа для сравнения",
    dependencies=[require(Permission.DOCUMENT_UPLOAD)],
)
async def create_cad_frame_review(
    project_id: uuid.UUID,
    revision_id: uuid.UUID,
    page_index: Annotated[int, Path(ge=1)],
    body: CadFrameReviewCreate,
    session: SessionDep,
    storage: StorageDep,
    context: AuthDep,
) -> CadFrameReviewRead:
    project, revision = await _scope(session, context, project_id, revision_id)
    result = await cad_frame_review.review(session, storage, project, revision, page_index, body)
    await session.commit()
    return result


@router.patch(
    "/sheets/{page_index}",
    response_model=CadMonolithSheetRead,
    operation_id="update_cad_monolith_sheet",
    summary="Обновить статус проверки и замечания по листу монолита КР",
    dependencies=[require(Permission.DOCUMENT_UPLOAD)],
)
async def update_cad_monolith_sheet(
    project_id: uuid.UUID,
    revision_id: uuid.UUID,
    page_index: Annotated[int, Path(ge=1)],
    body: CadMonolithSheetUpdate,
    session: SessionDep,
    context: AuthDep,
) -> CadMonolithSheetRead:
    project, revision = await _scope(session, context, project_id, revision_id)
    result = await cad_monolith_service.update_sheet(
        session,
        workspace_id=context.tenant,
        project_id=project_id,
        revision_id=revision_id,
        page_index=page_index,
        body=body,
    )
    if body.add_frame and body.add_frame.snapshot_id and not body.add_frame.edge_ids:
        # update_sheet уже удерживает блокировки ревизии и листа до commit.
        source = await cad_frame_review.source(session, project, revision, page_index)
        if source:
            await cad_frame_review.enqueue(session, source)
    await session.commit()
    return result


# Отдельная группа под общим требованием опознания; флаг пространства — на самом `router`.
qa_router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_authenticated)])
qa_router.include_router(router)
