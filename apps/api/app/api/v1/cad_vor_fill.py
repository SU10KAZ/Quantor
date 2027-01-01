"""Заполнение ВОР Заказчика (ADR-0055, п. 7): сравнение количеств и выгрузка копии формы.

Объекты сверки - общая сборка `cad_vor_collect`: последние успешные конструкции листов проекта,
ведомости отделки зон МОП, принятые участки кровли, гидроизоляция; количества - только от
движка, количества Заказчика ни во что не подставляются. Маршруты закрыты флагом пространства
`cad.export` (флаг наследуется от роутера `cad_vor`); чтение - DOCUMENT_READ, выгрузка -
DOCUMENT_UPLOAD. Цен в выгрузке нет.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import PurePosixPath
from typing import Annotated, Final
from urllib.parse import quote

from fastapi import APIRouter, Path, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select

from app.api.v1.cad_vor_collect import build_project_objects, collect, collected_objects
from app.api.v1.deps import AuthDep, SessionDep, SettingsDep, StorageDep, require
from app.auth.permissions import Permission
from app.cad_worker import ai_vor_map
from app.contracts.ai_vor_map import (
    AiVorMapObjectRead,
    AiVorMapObjectRef,
    AiVorMapRead,
    AiVorMapResult,
    AiVorMapSuggestionRead,
    AiVorMapUnmatchedRead,
)
from app.contracts.cad_vor import CadVorSheetColumnsRead
from app.contracts.vor_fill import (
    VorFillExportRead,
    VorFillRead,
    VorObjectKind,
    VorObjectRead,
    VorTraceEntryRead,
    VorTracePageRead,
    VorVerificationStatus,
)
from app.domain import JobStatus
from app.errors import DomainError, ErrorCode, not_found
from app.models import CadVorDocument, CadVorItem, Job, Project
from app.services import (
    cad_summary,
    feature_flags,
    project_volumes,
    vor_fill,
    vor_fill_export,
    vor_trace,
)
from app.services import cad_vor as vor_service
from app.services import projects as projects_service
from app.storage.base import ObjectNotFoundError, StorageUnavailableError

XLSX_CONTENT_TYPE: Final = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
STAMP_PATTERN: Final = r"^\d{8}T\d{6}Z$"

router = APIRouter(tags=["cad-vor"])

StampPath = Annotated[str, Path(pattern=STAMP_PATTERN)]


async def _project(session: SessionDep, context: AuthDep, project_id: uuid.UUID) -> Project:
    project = await projects_service.get_project(
        session, workspace_id=context.tenant, project_id=project_id
    )
    if project is None:
        raise not_found("Проект")
    return project


async def _build(
    session: SessionDep,
    storage: StorageDep,
    settings: SettingsDep,
    context: AuthDep,
    project: Project,
) -> tuple[VorFillRead, CadVorDocument | None]:
    built = await build_project_objects(session, storage, settings, context, project)
    collected = built.collected
    pages = await cad_summary.page_states(
        session, workspace_id=context.tenant, project_id=project.id
    )
    objects = project_volumes.with_object_split(
        built.objects,
        project_volumes.contributions(
            collected.sheets,
            collected.finishes,
            collected.roofs,
            wet=collected.wet,
            wet_templates=collected.wet_templates,
            underground=collected.underground,
        ),
        pages.states,
        await project_volumes.sheet_ids_of(
            session, (source.revision_id for obj in built.objects for source in obj.sources)
        ),
    )
    by_key = {obj.group_key: obj for obj in objects}
    document = await vor_service.current_document(session, project_id=project.id)
    links = [
        link
        for link in await vor_service.load_links(session, project_id=project.id)
        if document is not None and link.item.document_id == document.id
    ]
    linked_keys = {link.group_key for link in links}
    read = VorFillRead(
        document_id=None if document is None else document.id,
        has_vor=document is not None,
        items=vor_fill.compare(links, by_key),
        unlinked=[obj for obj in objects if obj.group_key not in linked_keys],
        objects=objects,
        unavailable=built.unavailable,
        warnings=built.warnings,
        skipped_sheets=collected.skipped,
    )
    return read, document


@router.get(
    "/projects/{project_id}/vor/fill",
    response_model=VorFillRead,
    summary="Заполнение ВОР: количества Заказчика и Quantor по связанным позициям",
    dependencies=[require(Permission.DOCUMENT_READ)],
)
async def read_vor_fill(
    project_id: uuid.UUID,
    session: SessionDep,
    context: AuthDep,
    storage: StorageDep,
    settings: SettingsDep,
) -> VorFillRead:
    """Количества Quantor - только от движка; количества Заказчика не подставляются никуда."""
    project = await _project(session, context, project_id)
    read, _document = await _build(session, storage, settings, context, project)
    return read


async def _trace_read(
    project_id: uuid.UUID,
    session: SessionDep,
    context: AuthDep,
    storage: StorageDep,
    settings: SettingsDep,
    *,
    item_id: uuid.UUID | None = None,
    group_key: str | None = None,
) -> VorFillRead:
    project = await _project(session, context, project_id)
    document_id: uuid.UUID | None = None
    if item_id is not None:
        document_id = await session.scalar(
            select(CadVorItem.document_id)
            .join(CadVorDocument, CadVorDocument.id == CadVorItem.document_id)
            .where(
                CadVorDocument.workspace_id == context.tenant,
                CadVorDocument.project_id == project.id,
                CadVorItem.id == item_id,
            )
        )
        if document_id is None:
            raise not_found("Позиция ВОР")
    read, _ = await _build(session, storage, settings, context, project)
    keys: set[str] | None = None
    if item_id is not None:
        if read.document_id != document_id:
            raise not_found("Позиция ВОР")
        keys = {key for row in read.items if row.item.id == item_id for key in row.group_keys}
    elif group_key is not None:
        if not any(obj.group_key == group_key for obj in read.objects):
            raise not_found("Объект сверки")
        keys = {group_key}
    flags = await feature_flags.as_mapping(
        session, settings, feature_flags.EvaluationContext(workspace_id=context.tenant)
    )
    objects = await vor_trace.prepare_objects(
        session,
        storage,
        project,
        read.objects,
        kr_authority=flags["vor.kr_authority"],
        with_clashes=flags["cad.clashes"],
        selected_keys=keys,
    )
    return read.model_copy(update={"objects": objects})


def _trace_entries(objects: list[VorObjectRead]) -> Iterator[VorTraceEntryRead]:
    for obj in objects:
        if not any(part.global_id for part in obj.contributions):
            yield from vor_trace.build_trace_entries([obj])
            continue
        # У типового листа один element_id может иметь разные GlobalId на разных этажах.
        for part in obj.contributions:
            guid = vor_trace.exported_guid(part)
            yield from vor_trace.build_trace_entries(
                [obj.model_copy(update={"contributions": (part,)})],
                ifc_guid_map={part.element_id: guid} if guid else {},
                ifc_namespace=part.ifc_namespace,
                ifc_build_id=part.ifc_build_id,
            )


def _trace_page(
    read: VorFillRead,
    item_id: uuid.UUID | None,
    limit: int,
    offset: int,
    status: VorVerificationStatus | None,
    floor: int | None,
) -> VorTracePageRead:
    risks = vor_trace.detect_double_allocation_risks(
        read.items, {obj.group_key: obj for obj in read.objects}
    )
    page = vor_trace.paginate_trace(
        _trace_entries(read.objects),
        limit=limit,
        offset=offset,
        status_filter=status,
        floor_filter=floor,
    )
    for entry in page.entries:
        entry.vor_item_id = item_id
        part = entry.contribution
        if entry.group_key in risks and "double_allocation_risk" not in part.completeness_flags:
            part.completeness_flags = (*part.completeness_flags, "double_allocation_risk")
    return page


@router.get(
    "/projects/{project_id}/vor/items/{vor_item_id}/trace",
    response_model=VorTracePageRead,
    summary="Вклады элементов в позицию действующей ВОР",
    dependencies=[require(Permission.DOCUMENT_READ)],
)
async def read_vor_item_trace(
    project_id: uuid.UUID,
    vor_item_id: uuid.UUID,
    session: SessionDep,
    context: AuthDep,
    storage: StorageDep,
    settings: SettingsDep,
    limit: int = 200,
    offset: int = 0,
    status: VorVerificationStatus | None = None,
    floor: int | None = None,
) -> VorTracePageRead:
    read = await _trace_read(project_id, session, context, storage, settings, item_id=vor_item_id)
    return _trace_page(read, vor_item_id, limit, offset, status, floor)


@router.get(
    "/projects/{project_id}/vor/objects/{group_key:path}/trace",
    response_model=VorTracePageRead,
    summary="Вклады элементов в объект сверки ВОР",
    dependencies=[require(Permission.DOCUMENT_READ)],
)
async def read_vor_object_trace(
    project_id: uuid.UUID,
    group_key: str,
    session: SessionDep,
    context: AuthDep,
    storage: StorageDep,
    settings: SettingsDep,
    limit: int = 200,
    offset: int = 0,
    status: VorVerificationStatus | None = None,
    floor: int | None = None,
) -> VorTracePageRead:
    read = await _trace_read(project_id, session, context, storage, settings, group_key=group_key)
    linked = [row.item.id for row in read.items if group_key in row.group_keys]
    return _trace_page(read, linked[0] if len(linked) == 1 else None, limit, offset, status, floor)


@router.get(
    "/projects/{project_id}/vor/readiness",
    response_model=vor_trace.VorReadinessRead,
    summary="Готовность объектов к сверке ВОР и причины неполноты",
    dependencies=[require(Permission.DOCUMENT_READ)],
)
async def read_vor_readiness(
    project_id: uuid.UUID,
    session: SessionDep,
    context: AuthDep,
    storage: StorageDep,
    settings: SettingsDep,
) -> vor_trace.VorReadinessRead:
    read = await _trace_read(project_id, session, context, storage, settings)
    return vor_trace.build_readiness(read)


async def _read_all(storage: StorageDep, key: str) -> bytes:
    return b"".join([chunk async for chunk in storage.iter_stream(key)])


@router.post(
    "/projects/{project_id}/vor/fill/export",
    response_model=VorFillExportRead,
    summary="Выгрузить копию ВОР Заказчика с колонками Quantor и блоком «Нет в ВОР»",
    dependencies=[require(Permission.DOCUMENT_UPLOAD)],
)
async def export_vor_fill(
    project_id: uuid.UUID,
    session: SessionDep,
    context: AuthDep,
    storage: StorageDep,
    settings: SettingsDep,
) -> VorFillExportRead:
    """Оригинал в хранилище `cad-vor/...` не меняется; копия кладётся в `vor-fill/...`."""
    project = await _project(session, context, project_id)
    read, document = await _build(session, storage, settings, context, project)
    if document is None:
        raise DomainError(ErrorCode.VALIDATION_FAILED, "ВОР Заказчика не загружен")
    try:
        source = await _read_all(storage, document.storage_key)
    except ObjectNotFoundError as error:
        raise not_found("Файл ВОР") from error
    except StorageUnavailableError as error:
        raise DomainError(ErrorCode.STORAGE_UNAVAILABLE) from error
    sheets = [CadVorSheetColumnsRead.model_validate(entry) for entry in document.columns]
    data = await asyncio.to_thread(
        vor_fill_export.fill_workbook, source, sheets, read.items, read.unlinked
    )
    now = datetime.now(UTC)
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    await storage.put_bytes(
        f"vor-fill/{project.id}/{stamp}.xlsx",
        data,
        content_type=XLSX_CONTENT_TYPE,
        original_filename=_export_name(document.file_name),
        metadata={"project-id": str(project.id)},
    )
    return VorFillExportRead(
        file_name=_export_name(document.file_name),
        size=len(data),
        created_at=now,
        download_url=f"/api/v1/projects/{project.id}/vor/fill/files/{stamp}",
    )


def _export_name(source_name: str) -> str:
    return f"{PurePosixPath(source_name).stem}_Quantor.xlsx"


@router.get(
    "/projects/{project_id}/vor/fill/files/{stamp}",
    summary="Скачать выгруженный заполненный ВОР (XLSX)",
    dependencies=[require(Permission.DOCUMENT_READ)],
    response_class=StreamingResponse,
)
async def download_vor_fill(
    project_id: uuid.UUID,
    stamp: StampPath,
    session: SessionDep,
    context: AuthDep,
    storage: StorageDep,
) -> StreamingResponse:
    project = await _project(session, context, project_id)
    key = f"vor-fill/{project.id}/{stamp}.xlsx"
    try:
        await storage.stat(key)
    except ObjectNotFoundError as error:
        raise not_found("Файл выгрузки") from error
    except StorageUnavailableError as error:
        raise DomainError(ErrorCode.STORAGE_UNAVAILABLE) from error
    document = await vor_service.current_document(session, project_id=project.id)
    name = _export_name(document.file_name if document else "VOR.xlsx")
    return StreamingResponse(
        storage.iter_stream(key),
        media_type=XLSX_CONTENT_TYPE,
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"},
    )


# --------------------------------------------------------------------------- ИИ-сопоставление


def _object_kind(key: str) -> VorObjectKind:
    if key.startswith("kr|"):
        return "kr_monolith"
    if key.startswith(("lift_door|", "lift_shaft|")):
        return "lift"
    if key.startswith(("stair_flight|", "stair_landing|")):
        return "stair"
    if key.startswith("facade|"):
        return "facade"
    if key.startswith("infill|"):
        return "construction"
    if key.startswith("door|"):
        return "door"
    if key.startswith("roof|"):
        return "roof"
    if key.startswith("wet|"):
        return "waterproofing"
    if key.startswith("underground|"):
        return "underground"
    return "finish" if key.startswith("finish|") else "construction"


async def _project_objects(
    session: SessionDep,
    storage: StorageDep,
    settings: SettingsDep,
    context: AuthDep,
    project: Project,
) -> list[VorObjectRead]:
    """Объекты проекта тем же расчётом, что у `GET /vor/fill`."""
    collected = await collect(session, storage, settings, context, project)
    return collected_objects(collected)


@router.post(
    "/projects/{project_id}/vor/ai-map",
    response_model=AiVorMapRead,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Предложить сопоставление позиций ВОР с объектами Quantor (Claude)",
    dependencies=[require(Permission.DOCUMENT_UPLOAD)],
)
async def start_vor_ai_map(
    project_id: uuid.UUID,
    session: SessionDep,
    context: AuthDep,
    storage: StorageDep,
    settings: SettingsDep,
) -> AiVorMapRead:
    """Количества модели не даются: в пакет идут описания позиций и объектов. Связи - вручную."""
    project = await _project(session, context, project_id)
    if ai_vor_map.pilot_for_project(project.id, settings) is None:
        raise DomainError(
            ErrorCode.CAD_RESULT_NOT_READY, "ИИ-сопоставление недоступно для этого проекта"
        )
    last = await ai_vor_map.latest_job(session, project.id)
    if last is None or last.status not in (JobStatus.QUEUED, JobStatus.RUNNING):
        objects = await _project_objects(session, storage, settings, context, project)
        document = await vor_service.current_document(session, project_id=project.id)
        await ai_vor_map.enqueue_for_project(
            session,
            workspace_id=context.tenant,
            project_id=project.id,
            settings=settings,
            document=document,
            objects=objects,
        )
        await session.commit()
    return await _ai_map_read(session, settings, project)


def _object_ref(raw: object, key: str) -> AiVorMapObjectRef:
    title = key
    if isinstance(raw, dict):
        title = str(raw.get("description") or key)
    return AiVorMapObjectRef(group_key=key, kind=_object_kind(key), title=title)


async def _ai_map_read(
    session: SessionDep, settings: SettingsDep, project: Project
) -> AiVorMapRead:
    document = await vor_service.current_document(session, project_id=project.id)
    available = ai_vor_map.pilot_for_project(project.id, settings) is not None and (
        document is not None
    )
    job: Job | None = await ai_vor_map.latest_job(session, project.id)
    empty = AiVorMapRead(
        available=available,
        job_id=None,
        status=None,
        error_message=None,
        stale=False,
        model=None,
        prompt_version=None,
        suggestions=[],
        unmatched=[],
        limitations=[],
    )
    if job is None:
        return empty
    empty.job_id, empty.status, empty.error_message = job.id, job.status, job.error_message
    raw_result = job.payload.get("ai_vor_map")
    if job.status is not JobStatus.SUCCEEDED or raw_result is None:
        return empty
    result = AiVorMapResult.model_validate(raw_result)
    empty.model, empty.prompt_version = result.model, result.prompt_version
    empty.limitations = [*result.report.limitations, *result.dropped]
    if document is None or document.id != result.document_id:
        empty.stale = True
        return empty
    snapshot = {
        str(row["group_key"]): row
        for row in job.payload.get("objects", [])
        if isinstance(row, dict)
    }
    links = await vor_service.load_links(session, project_id=project.id)
    linked = {(link.item.id, link.group_key) for link in links}
    item_ids = [uuid.UUID(match.vor_item_id) for match in result.report.matches]
    rows = await session.scalars(
        select(CadVorItem).where(CadVorItem.document_id == document.id, CadVorItem.id.in_(item_ids))
    )
    items = {item.id: item for item in rows}
    for match in result.report.matches:
        item = items.get(uuid.UUID(match.vor_item_id))
        if item is None:
            continue
        empty.suggestions.append(
            AiVorMapSuggestionRead(
                item=vor_service.item_read(item),
                objects=[
                    AiVorMapObjectRead(
                        **_object_ref(snapshot.get(key), key).model_dump(),
                        linked=(item.id, key) in linked,
                    )
                    for key in match.group_keys
                ],
                confidence=match.confidence,
                rationale=match.rationale,
            )
        )
    empty.unmatched = [
        AiVorMapUnmatchedRead(
            object=_object_ref(snapshot.get(row.group_key), row.group_key), reason=row.reason
        )
        for row in result.report.unmatched_objects
    ]
    return empty


@router.get(
    "/projects/{project_id}/vor/ai-map",
    response_model=AiVorMapRead,
    summary="Последнее ИИ-сопоставление ВОР: статус и предложения связей",
    dependencies=[require(Permission.DOCUMENT_READ)],
)
async def read_vor_ai_map(
    project_id: uuid.UUID, session: SessionDep, context: AuthDep, settings: SettingsDep
) -> AiVorMapRead:
    project = await _project(session, context, project_id)
    return await _ai_map_read(session, settings, project)
