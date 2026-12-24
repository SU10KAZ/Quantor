"""Заполнение ВОР Заказчика (ADR-0055, п. 7): сравнение количеств и выгрузка копии формы.

Объекты сверки собираются по последним успешным конструкциям листов проекта, ведомостям отделки
зон МОП и принятым участкам кровли; количества - только от движка, количества Заказчика ни во что
не подставляются. Маршруты закрыты флагом пространства `cad.export` (флаг наследуется от роутера
`cad_vor`); чтение - DOCUMENT_READ, выгрузка - DOCUMENT_UPLOAD. Цен в выгрузке нет.
"""

from __future__ import annotations

import asyncio
import dataclasses
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import PurePosixPath
from typing import Annotated, Final
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Path, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select

from app.api.v1.cad_constructions import _load_walls, _sheet, _totals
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
from app.contracts.cad_building3d import CadBuilding3dServiceReason
from app.contracts.cad_constructions import WallsDocument
from app.contracts.cad_roof import CadRoofSheetRead
from app.contracts.cad_vor import CadVorSheetColumnsRead
from app.contracts.vor_fill import VorFillExportRead, VorFillRead, VorObjectKind, VorObjectRead
from app.domain import JobStatus
from app.errors import DomainError, ErrorCode, not_found
from app.models import CadVorDocument, CadVorItem, CadZone, Job, Project
from app.services import (
    cad_building3d,
    cad_building3d_assembly,
    cad_building3d_overviews,
    cad_finish_templates,
    cad_finishes,
    cad_partitions,
    cad_plan_parts,
    cad_roof,
    cad_roof_templates,
    cad_zones,
    cad_zones_review,
    calc_sheets,
    vor_fill,
    vor_fill_export,
)
from app.services import cad_vor as vor_service
from app.services import projects as projects_service
from app.services.cad_floor_title import floors_text
from app.services.cad_walls_version import current_walls_generator
from app.storage.base import ObjectNotFoundError, StorageUnavailableError

XLSX_CONTENT_TYPE: Final = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
STAMP_PATTERN: Final = r"^\d{8}T\d{6}Z$"
OVERVIEW_NOTE: Final = "общий план: без конструкций, посчитанных на планах частей"
SLAB_NOTE: Final = "общий план: плита учтена частью"

router = APIRouter(tags=["cad-vor"])

StampPath = Annotated[str, Path(pattern=STAMP_PATTERN)]


async def _project(session: SessionDep, context: AuthDep, project_id: uuid.UUID) -> Project:
    project = await projects_service.get_project(
        session, workspace_id=context.tenant, project_id=project_id
    )
    if project is None:
        raise not_found("Проект")
    return project


def _floors_count(floor_from: int | None, floor_to: int | None) -> int:
    """Число этажей типового листа по паспорту; диапазон не задан или перевёрнут - 1."""
    if floor_from is not None and floor_to is not None and floor_to >= floor_from:
        return floor_to - floor_from + 1
    return 1


def _floors_note(floor_from: int | None, floor_to: int | None) -> str | None:
    floors = _floors_count(floor_from, floor_to)
    if floors > 1:
        return f"типовой лист: этажи {floor_from}–{floor_to}, ×{floors}"
    return None


def _title_floors(document: WallsDocument) -> list[int]:
    """Этажи из заголовка плана (`walls.json`, как у 3D): перечисление «5, 7» - ровно два этажа."""
    title = document.heights.title
    if title is None:
        return []
    numbers = [int(floor) for floor in title.floors if floor.lstrip("-").isdigit()]
    return sorted(set(numbers)) if len(numbers) == len(title.floors) else []


@dataclass(frozen=True, slots=True)
class _Floors:
    count: int
    note: str | None
    # Заголовок плана и паспорт листа называют разные этажи: взят заголовок.
    conflict: str | None = None


def _sheet_floors(title: Sequence[int], floor_from: int | None, floor_to: int | None) -> _Floors:
    """Число этажей листа: по заголовку плана, без него - по диапазону паспорта."""
    if not title:
        return _Floors(_floors_count(floor_from, floor_to), _floors_note(floor_from, floor_to))
    text = floors_text([str(floor) for floor in title])
    count = len(title)
    note = f"типовой лист: этажи {text}, ×{count}" if count > 1 else None
    if floor_from is None or (title[0], title[-1]) == (floor_from, floor_to or floor_from):
        return _Floors(count, note)
    passport = f"{floor_from}–{floor_to}" if floor_to not in (None, floor_from) else f"{floor_from}"
    return _Floors(count, note, f"в заголовке плана - {text}, в паспорте листа - {passport}")


def _without_repeated_floor(document: WallsDocument, floors: _Floors) -> _Floors:
    """Этажи повторного плана, которые остаётся сложить.

    Отметки всех этажей листа известны - «Здание» проверило, что они есть на большем листе:
    остаётся ноль. Не известны - повторяется только этаж самого листа, остальные не теряются.
    """
    if floors.count <= 1 or cad_building3d.typical_plan(document, "") is not None:
        return dataclasses.replace(floors, count=0)
    count = floors.count - 1
    note = f"{floors.note}; один этаж есть на другом листе, сложено ×{count}"
    return dataclasses.replace(floors, count=count, note=note)


def _reason(error: DomainError | HTTPException) -> str:
    if isinstance(error, HTTPException):
        detail: object = error.detail
        return str(detail.get("message")) if isinstance(detail, dict) else str(detail)
    return str(error)


class _Collected:
    """Объекты проекта и что при сборе пропущено."""

    def __init__(self) -> None:
        self.sheets: list[vor_fill.SheetObjects] = []
        self.finishes: list[vor_fill.FinishObjects] = []
        self.roofs: list[vor_fill.RoofObjects] = []
        self.skipped: list[str] = []
        self.mop_zones = 0
        self.typical_sheets = 0
        self.floor_conflicts: list[str] = []
        self.other_sections = 0
        self.not_in_calc = 0
        self.duplicates = 0
        self.covered = 0
        self.overview_warnings: list[str] = []


def _relevant_roof(roof: CadRoofSheetRead, title_kind: str | None) -> bool:
    """Лист, о кровле которого есть что сказать: участки, потерянные решения или план кровли."""
    if roof.areas or roof.lost_decisions:
        return True
    return roof.status != "not_roof" and (
        roof.status is not None or title_kind in ("roof", "roof_exit")
    )


_ViewKey = tuple[uuid.UUID, int, int]


@dataclass(frozen=True, slots=True)
class _Repeats:
    """Что с листов уже посчитано на других листах, по сборке «Здания»."""

    # Повторный план этажа и общий план, целиком стоящий на планах частей: причина пропуска.
    duplicates: dict[_ViewKey, str]
    covered: dict[_ViewKey, str]
    # Общий план, от которого складывается остаток: адреса, посчитанные на планах частей, и доли
    # частей плиты, оставшиеся в расчёте.
    reduced: dict[_ViewKey, tuple[frozenset[str], dict[str, float]]]
    warnings: list[str]


async def _repeated_plans(
    session: SessionDep, storage: StorageDep, context: AuthDep, project: Project
) -> _Repeats:
    """Повторы этажей по сборке «Здания»: ВОР складывает те же листы и конструкции, что в 3D."""
    building = await cad_building3d_assembly.build_building3d(
        session, storage, workspace_id=context.tenant, project_id=project.id
    )

    def skipped(reason: CadBuilding3dServiceReason) -> dict[_ViewKey, str]:
        return {
            (sheet.revision_id, sheet.page_index, sheet.view): sheet.message
            for sheet in building.service_sheets
            if sheet.reason == reason
        }

    return _Repeats(
        skipped("superseded"),
        skipped("covered_by_parts"),
        {
            (sheet.revision_id, sheet.page_index, sheet.view): (
                frozenset(sheet.excluded_ids),
                sheet.slab_left,
            )
            for sheet in building.reduced_sheets
        },
        [w.message for w in building.warnings if w.code in cad_building3d_overviews.WARNING_CODES],
    )


async def _mop_zones(
    session: SessionDep, ref: cad_building3d.SheetRef
) -> tuple[list[CadZone], list[CadZone]]:
    """Действующие зоны страницы и из них МОП: по ним считается отделка."""
    zones = cad_zones_review.usable(
        await cad_zones.list_zones(session, revision_id=ref.revision_id, page_index=ref.page_index)
    )
    return zones, [zone for zone in zones if zone.kind == "room_mop"]


def _exclusions_warning(collected: _Collected) -> str | None:
    """Сколько посчитанных листов не сложено и почему; всё сложено - `None`."""
    parts = [
        f"{label} - {count}"
        for label, count in (
            ("листов других разделов", collected.other_sections),
            ("листов документов вне расчёта", collected.not_in_calc),
            ("повторных планов этажа", collected.duplicates),
            ("общих планов, посчитанных по планам частей", collected.covered),
        )
        if count
    ]
    if not parts:
        return None
    return f"Не вошли в объёмы: {', '.join(parts)}. Перечень - в пропущенных листах."


async def _collect(
    session: SessionDep,
    storage: StorageDep,
    settings: SettingsDep,
    context: AuthDep,
    project: Project,
) -> _Collected:
    """Листы проекта читаются строго по очереди (сессия не конкурентна); сбой листа - пропуск."""
    collected = _Collected()
    refs, _warnings, _slab = await cad_building3d.collect_sheets(
        session, workspace_id=context.tenant, project_id=project.id
    )
    selection = calc_sheets.select_calc_sheets(refs)
    for item in selection.excluded:
        collected.skipped.append(item.message)
        if item.reason == "other_section":
            collected.other_sections += 1
        else:
            collected.not_in_calc += 1
    repeats = await _repeated_plans(session, storage, context, project)
    collected.overview_warnings.extend(repeats.warnings)
    generator = current_walls_generator(settings)
    without_finish = await cad_partitions.apartment_without_finish(session, project_id=project.id)
    templates = [
        cad_finish_templates.template_read(row)
        for row in await cad_finish_templates.list_templates(session, project_id=project.id)
    ]
    roof_templates = [
        cad_roof_templates.template_read(row)
        for row in await cad_roof_templates.list_templates(session, project_id=project.id)
    ]
    pages_done: set[tuple[uuid.UUID, int]] = set()
    for ref in selection.sheets:
        if ref.walls_key is None:
            collected.skipped.append(f"{ref.label}: конструкций нет")
            continue
        try:
            sheet = await _sheet(session, context, project.id, ref.job_id, ref.page_index, ref.view)
            walls = await _load_walls(session, storage, sheet)
            roof = await cad_roof.load_roof_sheet(
                session,
                storage,
                parent=sheet.parent,
                key=cad_roof.RoofSheetKey(project.id, ref.revision_id, ref.page_index, ref.view),
                document=walls.document,
                walls_sha256=walls.sha256,
                templates=roof_templates,
            )
            title = walls.document.heights.title
            roof_objects = (
                vor_fill.RoofObjects(
                    vor_fill.SheetSource(ref.label, ref.job_id, ref.page_index, ref.view), roof
                )
                if _relevant_roof(roof, None if title is None else title.kind)
                else None
            )
            problem = cad_building3d.plan_problem(walls.document, ref.passport_kind)
            if problem is not None:
                # Лист кровли без плана этажа входит в ВОР только своей кровлей (ADR-0064).
                only_roof = ""
                if roof_objects is not None:
                    collected.roofs.append(roof_objects)
                    if roof_objects.accepted_m2:
                        only_roof = " (в ВОР вошла только кровля)"
                collected.skipped.append(f"{ref.label}: {problem}{only_roof}")
                continue
            floors = _sheet_floors(
                _title_floors(walls.document), ref.passport_floor_from, ref.passport_floor_to
            )
            view_key = (ref.revision_id, ref.page_index, ref.view)
            covered = repeats.covered.get(view_key)
            duplicate = repeats.duplicates.get(view_key, covered)
            if duplicate is not None:
                if covered is None:
                    collected.duplicates += 1
                    floors = _without_repeated_floor(walls.document, floors)
                else:
                    # Общий план и его части - один набор этажей: снимаются все этажи листа.
                    collected.covered += 1
                    floors = dataclasses.replace(floors, count=0)
                if floors.count == 0:
                    if roof_objects is not None and roof_objects.accepted_m2:
                        duplicate += (
                            " Принятая кровля этого листа в ВОР тоже не добавлена: "
                            f"{roof_objects.accepted_m2:.2f} м²."
                        )
                    if covered is not None:
                        _zones, mop = await _mop_zones(session, ref)
                        if mop:
                            duplicate += (
                                f" Зоны МОП этого листа ({len(mop)}) в отделку не вошли: разметьте "
                                "их на планах частей."
                            )
                    collected.skipped.append(duplicate)
                    continue
            excluded, slab_left = repeats.reduced.get(view_key, (frozenset(), {}))
            result, _levels = await _totals(
                session, storage, sheet, walls, excluded=excluded, slab_left=slab_left
            )
            collected.typical_sheets += 1 if floors.count > 1 else 0
            if floors.conflict is not None:
                collected.floor_conflicts.append(f"{ref.label}: {floors.conflict}")
            notes = [
                floors.note,
                OVERVIEW_NOTE if excluded else None,
                SLAB_NOTE if slab_left else None,
            ]
            note = "; ".join(text for text in notes if text) or None
            source = vor_fill.SheetSource(
                ref.label, ref.job_id, ref.page_index, ref.view, note, floors.count
            )
            collected.sheets.append(vor_fill.SheetObjects.from_result(source, result))
            if roof_objects is not None:
                collected.roofs.append(roof_objects)
            page = (ref.revision_id, ref.page_index)
            if page in pages_done:
                continue
            pages_done.add(page)
            zones, mop = await _mop_zones(session, ref)
            collected.mop_zones += len(mop)
            if not mop:
                continue
            if view_key in repeats.reduced:
                collected.overview_warnings.append(
                    f"{ref.label}: зоны МОП общего плана этажа ({len(mop)}) складываются целиком - "
                    "проверьте, что их нет на планах частей."
                )
            finish_context = await cad_finishes.load_finish_context(
                session,
                storage,
                workspace_id=context.tenant,
                project_id=project.id,
                revision_id=ref.revision_id,
                page_index=ref.page_index,
                current_generator=generator,
            )
            statement = cad_finishes.build_finish_sheet(
                revision_id=ref.revision_id,
                page_index=ref.page_index,
                zones=await cad_zones.zones_read(session, zones),
                templates=templates,
                levels_wall_height_mm=finish_context.wall_height_mm,
                walls=finish_context.walls,
                apartment_without_finish=without_finish,
            )
            collected.finishes.append(vor_fill.FinishObjects(source, statement.zones))
        except (DomainError, HTTPException) as error:
            collected.skipped.append(f"{ref.label}: {_reason(error)}")
            # «Здание» этот лист прочитало и уменьшило на его участок общий план.
            if cad_plan_parts.is_part_title(ref.stamp_title) and any(
                key[0] == ref.revision_id for key in (*repeats.reduced, *repeats.covered)
            ):
                collected.overview_warnings.append(
                    f"{ref.label}: план части этажа не прочитан, а общий план мог быть уменьшен на "
                    "его участок - этот участок в объёмы не вошёл."
                )
    return collected


async def _build(
    session: SessionDep,
    storage: StorageDep,
    settings: SettingsDep,
    context: AuthDep,
    project: Project,
) -> tuple[VorFillRead, CadVorDocument | None]:
    collected = await _collect(session, storage, settings, context, project)
    objects = vor_fill.build_objects(collected.sheets, collected.finishes, collected.roofs)
    by_key = {obj.group_key: obj for obj in objects}
    document = await vor_service.current_document(session, project_id=project.id)
    links = [
        link
        for link in await vor_service.load_links(session, project_id=project.id)
        if document is not None and link.item.document_id == document.id
    ]
    linked_keys = {link.group_key for link in links}
    warnings: list[str] = []
    if collected.typical_sheets:
        warnings.append(
            f"Типовых листов: {collected.typical_sheets}, "
            "количества умножены на число этажей листа."
        )
    if collected.floor_conflicts:
        warnings.append(
            "Этажи листа расходятся, взят заголовок плана: "
            + "; ".join(collected.floor_conflicts)
            + "."
        )
    excluded = _exclusions_warning(collected)
    if excluded is not None:
        warnings.append(excluded)
    warnings.extend(collected.overview_warnings)
    warnings.extend(vor_fill.roof_warnings(collected.roofs))
    missing = vor_fill.missing_warning(collected.sheets)
    if missing is not None:
        warnings.append(missing)
    incomplete = sum(1 for obj in objects if obj.incomplete)
    if incomplete:
        warnings.append(
            f"Объектов с неполным количеством (часть величин не определена): {incomplete}."
        )
    read = VorFillRead(
        document_id=None if document is None else document.id,
        has_vor=document is not None,
        items=vor_fill.compare(links, by_key),
        unlinked=[obj for obj in objects if obj.group_key not in linked_keys],
        objects=objects,
        unavailable=vor_fill.unavailable_kinds(
            objects,
            sheets_count=len(collected.sheets),
            mop_zones_count=collected.mop_zones,
            roof_areas_count=sum(len(roof.sheet.areas) for roof in collected.roofs),
        ),
        warnings=warnings,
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
    if key.startswith("door|"):
        return "door"
    if key.startswith("roof|"):
        return "roof"
    return "finish" if key.startswith("finish|") else "construction"


async def _project_objects(
    session: SessionDep,
    storage: StorageDep,
    settings: SettingsDep,
    context: AuthDep,
    project: Project,
) -> list[VorObjectRead]:
    """Объекты проекта тем же расчётом, что у `GET /vor/fill`."""
    collected = await _collect(session, storage, settings, context, project)
    return vor_fill.build_objects(collected.sheets, collected.finishes, collected.roofs)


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
