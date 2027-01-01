"""Общий вид здания для 3D во вкладке CAD (ADR-0039): этажи проекта с отметками и контуром плиты.

Маршрут закрыт флагом пространства `cad.export` на сервере; доступ — по пространству и проекту,
чужое — 404. Только чтение: в итоги обмера, таблицы MEP и calc вид не входит.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request, Response, status

from app.api.v1 import cad_building_snapshot
from app.api.v1.deps import (
    AuthDep,
    SessionDep,
    SettingsDep,
    StorageDep,
    require,
    require_feature,
)
from app.auth.context import CredentialKind
from app.auth.permissions import Permission
from app.auth.resolver import require_authenticated
from app.contracts.cad_ai_coordination import AiCoordinationStart, AiCoordinationStarted
from app.contracts.cad_building3d import CadBuilding3dRead
from app.contracts.cad_draft_heights import CadDraftHeightEdit, CadDraftHeightsRead
from app.contracts.cad_floor_check import (
    CadFloorCheckRead,
    CadFloorReviewCreate,
    CadFloorReviewRead,
)
from app.contracts.cad_monolith_source import CadMonolithSourceJobRead, CadMonolithSourceRead
from app.contracts.cad_project_context import CadProjectContextRead
from app.contracts.cad_slab_preview import (
    CadBuildingMasksRead,
    CadMonolithVolumeRead,
    CadSheetBuildingRead,
    CadSlabExportRequest,
)
from app.domain import UserKind
from app.errors import DomainError, ErrorCode, not_found
from app.models import Project
from app.services import (
    cad,
    cad_axis_coordination_jobs,
    cad_building3d_assembly,
    cad_draft_heights,
    cad_floor_check,
    cad_floor_sections,
    cad_floor_text,
    cad_floor_trial,
    cad_geometry_cache,
    cad_mask_import,
    cad_mask_site,
    cad_monolith_estimates,
    cad_project_context,
    cad_sheet_building,
    cad_slab_export,
    monolith_report,
)
from app.services import projects as projects_service

router = APIRouter(tags=["cad-building3d"], dependencies=[require_feature("cad.export")])


@router.get(
    "/projects/{project_id}/cad/building3d",
    response_model=CadBuilding3dRead,
    summary="Общий вид здания: этажи проекта (листы CAD) с отметками и контуром плиты",
    dependencies=[require(Permission.DOCUMENT_READ)],
)
async def read_cad_building3d(
    project_id: uuid.UUID,
    session: SessionDep,
    context: AuthDep,
    storage: StorageDep,
    walls: Annotated[
        bool,
        Query(description="Добавить контуры конструкций этажей (по умолчанию ответ лёгкий)"),
    ] = False,
) -> CadBuilding3dRead | Response:
    project = await projects_service.get_project(
        session, workspace_id=context.tenant, project_id=project_id
    )
    if project is None:
        raise not_found("Проект")
    if cad_geometry_cache.enabled():
        data = await cad_building3d_assembly.prepared_json(
            session,
            storage,
            workspace_id=context.tenant,
            project_id=project_id,
            include_walls=walls,
        )
        return Response(data, media_type="application/json")
    return await cad_building3d_assembly.build_building3d(
        session, storage, workspace_id=context.tenant, project_id=project_id, include_walls=walls
    )


@router.get(
    "/projects/{project_id}/cad/building3d/masks",
    response_model=CadBuildingMasksRead,
    operation_id="read_cad_building_masks",
    summary="Собрать поэтажный сценарий базовых плит из проверенного среза масок КР",
    dependencies=[require(Permission.DOCUMENT_READ)],
)
async def read_cad_building_masks(
    project_id: uuid.UUID,
    session: SessionDep,
    context: AuthDep,
    storage: StorageDep,
) -> CadBuildingMasksRead:
    project = await projects_service.get_project(
        session, workspace_id=context.tenant, project_id=project_id
    )
    if project is None:
        raise not_found("Проект")
    building = await cad_mask_import.building(session, storage, project)
    for draft in building.drafts:
        building.draft_heights[draft.key] = await cad_draft_heights.read(session, project, draft)
    return building


def _etag_matches(if_none_match: str | None, etag: str) -> bool:
    if not if_none_match:
        return False
    if if_none_match.strip() == "*":
        return True
    expected = etag.strip().removeprefix("W/").strip()
    return any(
        tag.strip().removeprefix("W/").strip() == expected for tag in if_none_match.split(",")
    )


@router.get(
    "/projects/{project_id}/cad/building3d/masks/sheets",
    response_model=CadSheetBuildingRead,
    operation_id="read_cad_sheet_building",
    summary="Черновая 3D-модель тома по маскам КР: плиты и вертикали по этажам",
    dependencies=[require(Permission.DOCUMENT_READ)],
)
async def read_cad_sheet_building(
    project_id: uuid.UUID,
    revision_id: uuid.UUID,
    request: Request,
    session: SessionDep,
    context: AuthDep,
    storage: StorageDep,
) -> CadSheetBuildingRead | Response:
    project = await projects_service.get_project(
        session, workspace_id=context.tenant, project_id=project_id
    )
    if project is None:
        raise not_found("Проект")
    if cad_geometry_cache.enabled():
        data, etag = await cad_sheet_building.read_json(session, storage, project, revision_id)
        headers = {"ETag": etag, "Cache-Control": "private, no-cache"}
        if _etag_matches(request.headers.get("if-none-match"), etag):
            return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=headers)
        return Response(content=data, media_type="application/json", headers=headers)
    return await cad_sheet_building.read(session, storage, project, revision_id)


@router.post(
    "/projects/{project_id}/cad/building3d/masks/heights",
    operation_id="edit_cad_draft_heights",
    summary="Перестроить высоты пробной сборки или отменить правку уровня",
    dependencies=[require(Permission.PROJECT_UPDATE), require(Permission.DOCUMENT_READ)],
)
async def edit_cad_draft_heights(
    project_id: uuid.UUID,
    body: CadDraftHeightEdit,
    session: SessionDep,
    context: AuthDep,
    storage: StorageDep,
) -> CadDraftHeightsRead:
    if (
        context.credential is not CredentialKind.SESSION
        or context.principal.kind is not UserKind.HUMAN
    ):
        raise DomainError(ErrorCode.PERMISSION_DENIED, "Требуется сеанс инженера")
    project = await projects_service.get_project(
        session, workspace_id=context.tenant, project_id=project_id
    )
    if project is None:
        raise not_found("Проект")
    result = await cad_draft_heights.edit(
        session, storage, project, context.principal.user_id, body
    )
    await session.commit()
    return result


@router.get(
    "/projects/{project_id}/cad/building3d/masks/control",
    operation_id="read_cad_floor_check",
    summary="Контроль сборки КР на плане этажа и сравнение со смежным сечением",
    dependencies=[require(Permission.DOCUMENT_READ)],
)
async def read_cad_floor_check(
    project_id: uuid.UUID,
    revision_id: uuid.UUID,
    publication_id: uuid.UUID,
    inputs_sha256: Annotated[str, Query(pattern=r"^[a-f0-9]{64}$")],
    grid: Annotated[str, Query(min_length=1, max_length=64)],
    floor: int,
    direction: Literal["above", "below"],
    session: SessionDep,
    context: AuthDep,
    storage: StorageDep,
    trial: bool = False,
) -> CadFloorCheckRead:
    project = await projects_service.get_project(
        session, workspace_id=context.tenant, project_id=project_id
    )
    if project is None:
        raise not_found("Проект")
    projections: dict[str, cad_mask_site.Projection] = {}
    plans: dict[str, cad_mask_site.PlanCheck] = {}
    building = await cad_mask_import.building(
        session, storage, project, projections=projections, plans=plans
    )
    data = building.preview
    source = next(
        (
            s
            for s in building.sources
            if s.revision_id == revision_id and s.job_id == publication_id
        ),
        None,
    )
    if (
        not data
        or data.revision_id != revision_id
        or data.inputs_sha256 != inputs_sha256
        or source is None
    ):
        raise DomainError(ErrorCode.CAD_RESULT_NOT_READY, "Обновите сборку КР")
    await cad_floor_sections.supplement(storage, project, source, data, projections, grid)
    try:
        step: Literal[-1, 1] = 1 if direction == "above" else -1
        report = await cad_floor_check.check(session, data, projections, grid, floor, step)
        report.gaps = cad_floor_check.missing_floors(
            data,
            source,
            report.current,
            projections[report.current.view].section if report.section else None,
            plans,
        )
        report.evidence = await cad_floor_text.read(
            session, revision_id, report.current, {g.floor for g in report.gaps}
        )
        if trial:
            report.trial = await cad_floor_trial.simulate(
                session, data, projections, report, step, publication_id
            )
            if digest := report.trial.candidate_sha256:
                report.trial.decision = await cad_floor_trial.latest(
                    session, context.tenant, project_id, publication_id, digest
                )
        return report
    except ValueError as exc:
        raise DomainError(ErrorCode.CAD_RESULT_NOT_READY, str(exc)) from exc


@router.post(
    "/projects/{project_id}/cad/building3d/masks/control/review",
    operation_id="review_cad_floor_trial",
    summary="Записать инженерное решение по пробной правке без изменения масок",
    dependencies=[require(Permission.PROJECT_UPDATE), require(Permission.DOCUMENT_READ)],
)
async def review_cad_floor_trial(
    project_id: uuid.UUID,
    body: CadFloorReviewCreate,
    session: SessionDep,
    context: AuthDep,
    storage: StorageDep,
) -> CadFloorReviewRead:
    if (
        context.credential is not CredentialKind.SESSION
        or context.principal.kind is not UserKind.HUMAN
    ):
        raise DomainError(ErrorCode.PERMISSION_DENIED, "Требуется сеанс инженера")
    report = await read_cad_floor_check(
        project_id,
        body.revision_id,
        body.publication_id,
        body.inputs_sha256,
        body.grid,
        body.floor,
        body.direction,
        session,
        context,
        storage,
        trial=True,
    )
    decision = await cad_floor_trial.decide(
        session,
        context.tenant,
        project_id,
        context.principal.user_id,
        body,
        report.trial,
    )
    await session.commit()
    return decision


@router.get(
    "/projects/{project_id}/cad/building3d/monolith",
    operation_id="list_cad_monolith_volumes",
    summary="Текущие PDF проекта и состояние разбора монолита",
    dependencies=[require(Permission.DOCUMENT_READ)],
)
async def list_cad_monolith_volumes(
    project_id: uuid.UUID, session: SessionDep, context: AuthDep
) -> list[CadMonolithVolumeRead]:
    project = await projects_service.get_project(
        session, workspace_id=context.tenant, project_id=project_id
    )
    if project is None:
        raise not_found("Проект")
    return await cad_monolith_estimates.volumes(session, project)


async def _project(session: SessionDep, context: AuthDep, project_id: uuid.UUID) -> Project:
    project = await projects_service.get_project(
        session, workspace_id=context.tenant, project_id=project_id
    )
    if project is None:
        raise not_found("Проект")
    return project


@router.post(
    "/projects/{project_id}/cad/building3d/monolith-source",
    response_model=CadMonolithSourceRead,
    status_code=status.HTTP_202_ACCEPTED,
    operation_id="compute_cad_monolith_source",
    summary="Поставить сверку монолита АР и КР в очередь; активное задание возвращается",
    dependencies=[require(Permission.DOCUMENT_READ)],
)
async def compute_cad_monolith_source(
    project_id: uuid.UUID, session: SessionDep, context: AuthDep, storage: StorageDep
) -> CadMonolithSourceRead:
    """Данных проекта сверка не меняет, поэтому права - как у чтения (ADR-0067, ADR-0074)."""
    project = await _project(session, context, project_id)
    await monolith_report.schedule(session, project=project)
    await session.commit()
    return await monolith_report.view(session, storage, project)


@router.get(
    "/projects/{project_id}/cad/building3d/monolith-source",
    response_model=CadMonolithSourceRead,
    operation_id="read_cad_monolith_source",
    summary="Сохранённая сверка монолита АР и КР по этажам и её состояние; ничего не считает",
    dependencies=[require(Permission.DOCUMENT_READ)],
)
async def read_cad_monolith_source(
    project_id: uuid.UUID, session: SessionDep, context: AuthDep, storage: StorageDep
) -> CadMonolithSourceRead:
    """Только отчёт: объёмы, ВОР, 3D, IFC и выпуск базы его не читают (ADR-0074)."""
    project = await _project(session, context, project_id)
    return await monolith_report.view(session, storage, project)


@router.get(
    "/projects/{project_id}/cad/building3d/monolith-source/job",
    response_model=CadMonolithSourceJobRead | None,
    operation_id="read_cad_monolith_source_job",
    summary="Состояние последней сверки монолита АР и КР; сохранённый отчёт не читается",
    dependencies=[require(Permission.DOCUMENT_READ)],
)
async def read_cad_monolith_source_job(
    project_id: uuid.UUID, session: SessionDep, context: AuthDep
) -> CadMonolithSourceJobRead | None:
    project = await _project(session, context, project_id)
    return await monolith_report.job_state(session, project)


_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@router.post(
    "/projects/{project_id}/cad/building3d/monolith.xlsx",
    operation_id="export_cad_slab_estimates",
    summary="Excel для проверки сценариев базовых плит и исключений по томам",
    response_class=Response,
    responses={200: {"content": {_XLSX: {"schema": {"type": "string", "format": "binary"}}}}},
    dependencies=[require(Permission.DOCUMENT_READ)],
)
async def export_cad_slab_estimates(
    project_id: uuid.UUID,
    body: CadSlabExportRequest,
    session: SessionDep,
    context: AuthDep,
    storage: StorageDep,
) -> Response:
    project = await projects_service.get_project(
        session, workspace_id=context.tenant, project_id=project_id
    )
    if project is None:
        raise not_found("Проект")
    results = []
    for revision_id, job_id in body.publications.items():
        revision = await cad.revision_in_project(session, project=project, revision_id=revision_id)
        if revision is None:
            raise not_found("Файл")
        result = await cad_monolith_estimates.estimate(session, storage, project, revision, job_id)
        results.append((revision.source_filename, result))
    data = await asyncio.to_thread(cad_slab_export.workbook, results)
    return Response(
        data,
        media_type=_XLSX,
        headers={
            "Content-Disposition": 'attachment; filename="slabs-preview.xlsx"',
            "Cache-Control": "no-store",
        },
    )


@router.post(
    "/projects/{project_id}/cad/building3d/axis-coordination",
    response_model=AiCoordinationStarted,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Запустить ИИ-координацию осей вида с эталоном «Здания» (пилот)",
    dependencies=[require(Permission.DOCUMENT_UPLOAD)],
)
async def start_axis_coordination(
    project_id: uuid.UUID,
    body: AiCoordinationStart,
    session: SessionDep,
    context: AuthDep,
    settings: SettingsDep,
) -> AiCoordinationStarted:
    project = await projects_service.get_project(
        session, workspace_id=context.tenant, project_id=project_id
    )
    if project is None:
        raise not_found("Проект")
    job, target_id = await cad_axis_coordination_jobs.start_for_view(
        session,
        settings,
        workspace_id=context.tenant,
        project_id=project_id,
        revision_id=body.revision_id,
        page_index=body.page_index,
        view=body.view,
    )
    result = AiCoordinationStarted(
        job_id=job.id,
        status=job.status.value,
        target_walls_job_id=target_id,
    )
    await session.commit()
    return result


@router.get(
    "/projects/{project_id}/cad/project-context",
    response_model=CadProjectContextRead,
    summary="Проектный контекст CAD: координатная сетка, высоты (разрезы/КР), фасады и зоны",
    dependencies=[require(Permission.DOCUMENT_READ)],
)
async def read_cad_project_context(
    project_id: uuid.UUID,
    session: SessionDep,
    context: AuthDep,
    storage: StorageDep,
    revision_id: Annotated[
        uuid.UUID | None,
        Query(description="Ревизия фокусного вида (вместе с page_index и view)"),
    ] = None,
    page_index: Annotated[
        int | None,
        Query(ge=0, description="Индекс страницы фокусного вида с 0"),
    ] = None,
    view: Annotated[
        int | None,
        Query(ge=0, description="Номер фокусного вида на странице"),
    ] = None,
) -> CadProjectContextRead:
    focus_args = (revision_id is not None, page_index is not None, view is not None)
    if any(focus_args) and not all(focus_args):
        raise DomainError(
            ErrorCode.VALIDATION_FAILED,
            "Для фокусного вида укажите вместе revision_id, page_index и view",
        )
    project = await projects_service.get_project(
        session, workspace_id=context.tenant, project_id=project_id
    )
    if project is None:
        raise not_found("Проект")
    return await cad_project_context.build_project_context(
        session,
        storage,
        project=project,
        focus_revision_id=revision_id,
        focus_page_index=page_index,
        focus_view=view,
    )


# Снимок модели для главной: свои маршруты, флаг пространства - общий.
router.include_router(cad_building_snapshot.router)


# Отдельная группа под общим требованием опознания; флаг пространства - на самом `router`.
qa_router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_authenticated)])
qa_router.include_router(router)
