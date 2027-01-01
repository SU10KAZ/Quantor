"""Фасады АР, проверка видов и оболочки (ADR-0048, ADR-0082)."""

from __future__ import annotations

import asyncio
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from pydantic import ValidationError

from app.api.v1.cad import _read_artifact_json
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
from app.contracts.cad_facades import (
    FacadeIssueRead,
    FacadesDecide,
    FacadesDecided,
    FacadesFile,
    FacadesJobCreate,
    FacadesJobRead,
    FacadesRead,
)
from app.contracts.cad_facades_v2 import (
    FacadeBindingManualRequest,
    FacadeBindingRead,
    FacadeElementReclassifyRequest,
    FacadeElementV2,
    FacadeLegendItemRead,
    FacadeLegendPatch,
)
from app.contracts.cad_sections import SectionPageFile, SectionsFile
from app.errors import DomainError, ErrorCode, not_found
from app.models import DocumentRevision, Job, Project
from app.services import cad as cad_service
from app.services import cad_building3d_assembly as assembly
from app.services import cad_facade_binding as binding
from app.services import cad_facades, cad_sections, feature_flags
from app.services import cad_facades_v2 as v2
from app.services import projects as projects_service
from app.services.cad_facade_geometry import Plan
from app.services.cad_facade_takeoff import FacadeObjects
from app.services.vor_fill_facades import FacadeTakeoffRead, takeoff_read

router = APIRouter(
    prefix="/projects/{project_id}/cad/facades",
    tags=["cad-facades"],
    dependencies=[require_feature("cad.export")],
)


async def _project(session: SessionDep, context: AuthDep, project_id: uuid.UUID) -> Project:
    project = await projects_service.get_project(
        session, workspace_id=context.tenant, project_id=project_id
    )
    if project is None:
        raise not_found("Проект")
    return project


async def _scope(
    session: SessionDep, context: AuthDep, project_id: uuid.UUID, revision_id: uuid.UUID
) -> tuple[Project, DocumentRevision]:
    project = await _project(session, context, project_id)
    revision = await cad_service.revision_in_project(
        session, project=project, revision_id=revision_id
    )
    if revision is None:
        raise not_found("Файл")
    return project, revision


async def _include_v2(session: SessionDep, context: AuthDep, settings: SettingsDep) -> bool:
    flags = await feature_flags.as_mapping(
        session, settings, feature_flags.EvaluationContext(workspace_id=context.tenant)
    )
    return flags[v2.FEATURE]


def _job_read(job: Job) -> FacadesJobRead:
    raw = job.payload.get("page_indexes")
    return FacadesJobRead(
        job_id=job.id,
        revision_id=uuid.UUID(str(job.payload["revision_id"])),
        status=job.status.value,
        attempt=job.attempt,
        error_code=job.error_code,
        error_message=job.error_message,
        page_indexes=[int(item) for item in raw] if isinstance(raw, list) else None,
        created_at=job.created_at,
        finished_at=job.finished_at,
    )


@router.post(
    "/jobs",
    response_model=FacadesJobRead,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Поставить распознавание видов фасадов АР по исходному PDF ревизии",
    dependencies=[require(Permission.DOCUMENT_UPLOAD)],
)
async def create_cad_facades_job(
    project_id: uuid.UUID,
    body: FacadesJobCreate,
    session: SessionDep,
    context: AuthDep,
    settings: SettingsDep,
) -> FacadesJobRead:
    project, revision = await _scope(session, context, project_id, body.revision_id)
    job = await cad_facades.schedule(
        session,
        project=project,
        revision=revision,
        page_indexes=body.page_indexes,
        settings=settings,
    )
    result = _job_read(job)
    await session.commit()
    return result


@router.get(
    "",
    response_model=FacadesRead,
    response_model_exclude_unset=True,
    summary="Фасады ревизии: последнее задание, кандидаты видов, замечания генератора",
    dependencies=[require(Permission.DOCUMENT_READ)],
)
async def read_cad_facades(
    project_id: uuid.UUID,
    revision_id: Annotated[uuid.UUID, Query()],
    session: SessionDep,
    context: AuthDep,
    storage: StorageDep,
    include_v2: Annotated[bool, Depends(_include_v2)],
) -> FacadesRead:
    project, _ = await _scope(session, context, project_id, revision_id)
    latest, done = await cad_facades.latest_jobs(
        session, workspace_id=context.tenant, project_id=project_id, revision_id=revision_id
    )
    views = await cad_facades.list_views(
        session, workspace_id=context.tenant, project_id=project_id, revision_id=revision_id
    )
    issues: list[FacadeIssueRead] = []
    if done is not None:
        attempt = cad_service.result_of(done).get("attempt")
        raw = (
            await _read_artifact_json(storage, done, revision_id, attempt, cad_facades.FACADES_JSON)
            if type(attempt) is int
            else None
        )
        if raw is not None:
            try:
                document = FacadesFile.model_validate(raw)
            except ValidationError as error:
                raise DomainError(
                    ErrorCode.CAD_ENGINE_FAILED, "facades.json вне контракта"
                ) from error
            issues = [
                FacadeIssueRead(
                    code=item.code,
                    message=item.message,
                    page_index=item.page_index,
                    bbox=item.bbox,
                )
                for item in document.issues
            ]
    result = FacadesRead(
        revision_id=revision_id,
        job=None if latest is None else _job_read(latest),
        result_job_id=None if done is None else done.id,
        views=[cad_facades.view_read(row, include_v2=include_v2) for row in views],
        issues=issues,
    )
    if include_v2:
        result.legend_items = await v2.list_legend(session, project, revision_id)
        result.bindings = await v2.list_bindings(session, project, revision_id)
    return result


@router.post(
    "/views/decide",
    response_model=FacadesDecided,
    response_model_exclude_unset=True,
    summary="Принять, отклонить или вернуть в кандидаты виды фасадов (решение человека)",
    dependencies=[require(Permission.DOCUMENT_UPLOAD)],
)
async def decide_cad_facade_views(
    project_id: uuid.UUID,
    body: FacadesDecide,
    session: SessionDep,
    context: AuthDep,
    include_v2: Annotated[bool, Depends(_include_v2)],
) -> FacadesDecided:
    await _project(session, context, project_id)
    rows = await cad_facades.decide(
        session,
        workspace_id=context.tenant,
        project_id=project_id,
        view_ids=body.view_ids,
        decision=body.decision,
        user_id=context.principal.user_id,
    )
    result = FacadesDecided(
        views=[cad_facades.view_read(row, include_v2=include_v2) for row in rows]
    )
    await session.commit()
    return result


# Общий роутер уже требует cad.export. Для операций с оболочкой добавляем второй флаг.
v2_router = APIRouter(dependencies=[require_feature(v2.FEATURE)])
_ProjectDep = Annotated[Project, Depends(_project)]


async def _check_revision(
    session: SessionDep, project: _ProjectDep, revision_id: uuid.UUID | None = None
) -> uuid.UUID | None:
    if revision_id is not None:
        revision = await cad_service.revision_in_project(
            session, project=project, revision_id=revision_id
        )
        if revision is None:
            raise not_found("Файл")
    return revision_id


_RevisionDep = Annotated[uuid.UUID | None, Depends(_check_revision)]


@v2_router.get(
    "/legend",
    summary="Легенда материалов фасадов проекта или ревизии",
    dependencies=[require(Permission.DOCUMENT_READ)],
)
async def list_cad_facade_legend(
    session: SessionDep,
    project: _ProjectDep,
    revision_id: _RevisionDep,
) -> list[FacadeLegendItemRead]:
    return await v2.list_legend(session, project, revision_id)


@v2_router.patch(
    "/legend/{legend_item_id}",
    summary="Исправить или проверить образец легенды фасада",
    dependencies=[require(Permission.DOCUMENT_UPLOAD)],
)
async def patch_cad_facade_legend(
    legend_item_id: uuid.UUID,
    body: FacadeLegendPatch,
    session: SessionDep,
    context: AuthDep,
    project: _ProjectDep,
) -> FacadeLegendItemRead:
    result = await v2.patch_legend(
        session, project, legend_item_id, body, context.principal.user_id
    )
    await session.commit()
    return result


@v2_router.patch(
    "/views/{view_id}/elements/{element_id}",
    summary="Изменить классификацию элемента фасада",
    dependencies=[require(Permission.DOCUMENT_UPLOAD)],
)
async def reclassify_cad_facade_element(
    view_id: uuid.UUID,
    element_id: str,
    body: FacadeElementReclassifyRequest,
    session: SessionDep,
    context: AuthDep,
    project: _ProjectDep,
) -> FacadeElementV2:
    result = await v2.reclassify_element(
        session, project, view_id, element_id, body, context.principal.user_id
    )
    await session.commit()
    return result


async def _section_pages(
    session: SessionDep, storage: StorageDep, project: Project
) -> list[SectionPageFile]:
    result: list[SectionPageFile] = []
    for (job, revision), active in (await v2.section_jobs(session, project)).items():
        attempt = cad_service.result_of(job).get("attempt")
        if type(attempt) is not int:
            continue
        raw = await _read_artifact_json(storage, job, revision, attempt, cad_sections.SECTIONS_JSON)
        if not isinstance(raw, dict) or raw.get("schema") != cad_sections.SECTIONS_SCHEMA:
            continue
        try:
            document = SectionsFile.model_validate(raw)
        except ValidationError as error:
            raise DomainError(ErrorCode.CAD_ENGINE_FAILED, "sections.json вне контракта") from error
        start = 0
        for page in document.sections:
            levels = [
                level for i, level in enumerate(page.levels, start) if i in active and level.windows
            ]
            start += len(page.levels)
            if levels:
                result.append(page.model_copy(update={"levels": levels}))
    return result


def _plans(model: assembly.Assembly) -> list[Plan]:
    plans = []
    for floor in model.building.floors:
        sheet, item = model.sheets[floor.revision_id, floor.page_index, floor.view]
        numbers = assembly.floor_numbers(
            item.title_floors, sheet.passport_floor_from, sheet.passport_floor_to
        )
        if len(numbers) > 1:
            numbers = [
                n
                for n in numbers
                if f"{n} эт." == floor.label.partition(" (по листу")[0].split(" · ")[-1]
            ]
        number = numbers[0] if len(numbers) == 1 else None
        plans.append(Plan(floor, item.axes, number, item.windows))
    return plans


@v2_router.get(
    "/bindings",
    summary="Привязки фасадов к зданию по проекту или ревизии",
    dependencies=[require(Permission.DOCUMENT_READ)],
)
async def list_cad_facade_bindings(
    session: SessionDep,
    storage: StorageDep,
    project: _ProjectDep,
    revision_id: _RevisionDep,
) -> list[FacadeBindingRead]:
    _, bindings = await _resolve_bindings(session, storage, project, revision_id)
    return bindings


async def _resolve_bindings(
    session: SessionDep, storage: StorageDep, project: Project, revision_id: uuid.UUID | None
) -> tuple[list[tuple[uuid.UUID, binding.Source]], list[FacadeBindingRead]]:
    saved = await v2.list_bindings(session, project, revision_id)
    manual = {b.facade_view_id for b in saved if b.binding_status == "manual"}
    rows = await v2.binding_views(session, project, revision_id, manual)
    # Архивная ручная привязка не должна резервировать ребро действующего фасада.
    visible_ids = {row.id for row, _ in rows}
    saved = [item for item in saved if item.facade_view_id in visible_ids]
    sources = [
        (row.revision_id, binding.Source(cad_facades.view_read(row), revision_at, row.created_at))
        for row, revision_at in rows
    ]
    if not any(row.status != "rejected" and row.id not in manual for row, _ in rows):
        return sources, [b for b in saved if b.binding_status == "manual"]
    views = [source for _, source in sources]
    model = await assembly.assemble_building3d(
        session,
        storage,
        workspace_id=project.workspace_id,
        project_id=project.id,
        include_walls=True,
    )
    plans = _plans(model)
    sections = await _section_pages(session, storage, project) if plans else []
    return sources, await asyncio.to_thread(
        binding.build_bindings, views, plans, saved=saved, sections=sections
    )


@v2_router.get(
    "/takeoff",
    summary="Площади принятых фасадов и объекты сверки ВОР",
    dependencies=[require(Permission.DOCUMENT_READ)],
)
async def read_cad_facade_takeoff(
    session: SessionDep,
    storage: StorageDep,
    project: _ProjectDep,
    revision_id: _RevisionDep,
    reveal_depth_mm: Annotated[float | None, Query(gt=0, allow_inf_nan=False)] = None,
) -> FacadeTakeoffRead:
    sources, bindings = await _resolve_bindings(session, storage, project, revision_id)
    by_id = {b.facade_view_id: b for b in bindings}
    legend = await v2.list_legend(session, project, revision_id)
    data = [
        FacadeObjects(revision, source.view, by_id[source.view.id], legend, reveal_depth_mm)
        for revision, source in sources
        if source.view.id in by_id
    ]
    return await asyncio.to_thread(takeoff_read, data)


@v2_router.put(
    "/views/{view_id}/binding",
    summary="Сохранить ручную привязку вида фасада к зданию",
    dependencies=[require(Permission.DOCUMENT_UPLOAD)],
)
async def put_cad_facade_binding(
    view_id: uuid.UUID,
    body: FacadeBindingManualRequest,
    session: SessionDep,
    context: AuthDep,
    project: _ProjectDep,
) -> FacadeBindingRead:
    result = await v2.save_manual_binding(
        session, project, view_id, body, context.principal.user_id
    )
    await session.commit()
    return result


router.include_router(v2_router)
qa_router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_authenticated)])
qa_router.include_router(router)
