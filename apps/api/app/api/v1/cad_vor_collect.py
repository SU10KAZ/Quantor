"""Объекты количеств проекта: общая сборка для заполнения ВОР и «Объёмов» на главной.

Маршрутов здесь нет. Листы читаются расчётом конструкций (`cad_constructions`), поэтому модуль
стоит рядом с маршрутами, а не в `services`: сервисы от слоя API не зависят. ВОР Заказчика сборка
не читает и ничего в проекте не меняет.
"""

from __future__ import annotations

import asyncio
import dataclasses
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from fastapi import HTTPException
from sqlalchemy import select

from app.api.v1 import cad_facades
from app.api.v1.cad_constructions import ProjectTotalsCache, _load_walls, _sheet, _totals
from app.api.v1.deps import SessionDep, SettingsDep, StorageDep
from app.auth.context import AuthContext, TenantScope
from app.auth.permissions import Permission
from app.contracts.cad_building3d import CadBuilding3dServiceReason
from app.contracts.cad_constructions import WallsDocument
from app.contracts.cad_facades_v2 import FacadeLegendItemRead
from app.contracts.cad_roof import CadRoofSheetRead
from app.contracts.cad_waterproofing import CadWaterproofingTemplateRead
from app.contracts.vor_fill import VorKindUnavailableRead, VorObjectRead
from app.errors import DomainError
from app.models import CadFacadeView, CadZone, DocumentRevision, Project
from app.services import (
    cad_building3d,
    cad_building3d_assembly,
    cad_building3d_overviews,
    cad_facade_takeoff,
    cad_facades_v2,
    cad_finish_templates,
    cad_finishes,
    cad_plan_parts,
    cad_roof,
    cad_roof_templates,
    cad_waterproofing,
    cad_waterproofing_templates,
    cad_zones,
    cad_zones_review,
    feature_flags,
    vor_fill,
    vor_fill_underground,
    vor_fill_waterproofing,
)
from app.services.cad_floor_states import _TITLE_LEVELS
from app.services.cad_floor_title import floors_text
from app.services.cad_walls_version import current_walls_generator
from app.services.cad_waterproofing_sheet import WetSheetKey
from app.services.consistency.building_frame import level_code

OVERVIEW_NOTE: Final = "общий план: без конструкций, посчитанных на планах частей"
SLAB_NOTE: Final = "общий план: плита учтена частью"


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
    # Сами этажи, ровно `count` штук; пусто - не определены.
    levels: tuple[vor_fill.Level, ...] = ()


def _levels(numbers: Sequence[int], count: int) -> tuple[vor_fill.Level, ...]:
    """Этажи, на которые умножен лист; номеров не столько же, сколько этажей, - не определены."""
    if len(numbers) != count:
        return ()
    return tuple((number, level_code(number)) for number in numbers)


def _sheet_floors(
    title: Sequence[int], floor_from: int | None, floor_to: int | None, kind: str | None = None
) -> _Floors:
    """Этажи листа: по заголовку плана, без него - по диапазону паспорта.

    `kind` - вид плана из заголовка: этажей не названо - уровень без номера (кровля).
    """
    if not title:
        count = _floors_count(floor_from, floor_to)
        levels = _levels(cad_building3d_assembly.floor_numbers((), floor_from, floor_to), count)
        named = _TITLE_LEVELS.get(kind or "")
        if floor_from is None and named is not None:
            levels = ((None, named),)
        return _Floors(count, _floors_note(floor_from, floor_to), levels=levels)
    text = floors_text([str(floor) for floor in title])
    count = len(title)
    note = f"типовой лист: этажи {text}, ×{count}" if count > 1 else None
    levels = _levels(title, count)
    if floor_from is None or (title[0], title[-1]) == (floor_from, floor_to or floor_from):
        return _Floors(count, note, levels=levels)
    passport = f"{floor_from}–{floor_to}" if floor_to not in (None, floor_from) else f"{floor_from}"
    conflict = f"в заголовке плана - {text}, в паспорте листа - {passport}"
    return _Floors(count, note, conflict, levels)


def _without_repeated_floor(document: WallsDocument, floors: _Floors) -> _Floors:
    """Этажи повторного плана, которые остаётся сложить.

    Отметки всех этажей листа известны - «Здание» проверило, что они есть на большем листе:
    остаётся ноль. Не известны - повторяется только этаж самого листа, остальные не теряются.
    """
    if floors.count <= 1 or cad_building3d.typical_plan(document, "") is not None:
        return dataclasses.replace(floors, count=0)
    count = floors.count - 1
    note = f"{floors.note}; один этаж есть на другом листе, сложено ×{count}"
    # Какой из этажей на другом листе - неизвестно: этажи остатка не называются.
    return dataclasses.replace(floors, count=count, note=note, levels=())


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
        self.facades: cad_facade_takeoff.FacadeTakeoff | None = None
        self.facade_views_count = 0
        self.wet: list[vor_fill_waterproofing.WetObjects] = []
        self.underground: vor_fill_underground.UndergroundObjects | None = None
        self.wet_templates: list[CadWaterproofingTemplateRead] = []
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
    session: SessionDep,
    storage: StorageDep,
    context: TenantScope,
    project: Project,
    inputs: cad_building3d_assembly._Inputs,
) -> _Repeats:
    """Повторы этажей по сборке «Здания»: ВОР складывает те же листы и конструкции, что в 3D."""
    building = await cad_building3d_assembly.build_building3d(
        session, storage, workspace_id=context.tenant, project_id=project.id, inputs=inputs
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


def _mop_zones(page_zones: Sequence[CadZone]) -> tuple[list[CadZone], list[CadZone]]:
    """Действующие зоны страницы и из них МОП: по ним считается отделка."""
    zones = cad_zones_review.usable(page_zones)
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


async def accepted_facades(
    session: SessionDep, storage: StorageDep, project: Project
) -> list[cad_facade_takeoff.FacadeObjects]:
    """Привязки как у ведомости фасадов, включая автоматические и ручные решения."""
    # Предварительная проверка. Действующие ревизии отбирает _resolve_bindings для ВОР и IFC.
    # Иначе даже из-за одного кандидата _resolve_bindings соберёт всё здание со стенами.
    accepted_id = await session.scalar(
        select(CadFacadeView.id)
        .join(DocumentRevision, DocumentRevision.id == CadFacadeView.revision_id)
        .where(
            CadFacadeView.workspace_id == project.workspace_id,
            CadFacadeView.project_id == project.id,
            CadFacadeView.status == "accepted",
            CadFacadeView.body == "vector",
        )
        .limit(1)
    )
    if accepted_id is None:
        return []
    sources, bindings = await cad_facades._resolve_bindings(session, storage, project, None)
    by_id = {binding.facade_view_id: binding for binding in bindings}
    accepted = [
        (revision, source.view)
        for revision, source in sources
        if source.view.status == "accepted"
        and source.view.body == "vector"
        and source.view.id in by_id
    ]
    if not accepted:
        return []
    legends: dict[tuple[uuid.UUID, uuid.UUID], list[FacadeLegendItemRead]] = {}
    for item in await cad_facades_v2.list_legend(session, project):
        if item.status == "accepted":
            legends.setdefault((item.revision_id, item.job_id), []).append(item)
    return [
        cad_facade_takeoff.FacadeObjects(
            revision, view, by_id[view.id], legends.get((revision, view.job_id), [])
        )
        for revision, view in accepted
    ]


async def _collect_facades(
    session: SessionDep,
    storage: StorageDep,
    settings: SettingsDep,
    context: TenantScope,
    project: Project,
    collected: _Collected,
) -> None:
    # У фоновой сводки «Объёмов» нет пользователя и нет группы фасадов.
    if not isinstance(context, AuthContext) or not context.has(Permission.DOCUMENT_READ):
        return
    if context.tenant != project.workspace_id:
        return
    # Роутер ВОР уже проверил cad.export. Используем его кеш до долгого обхода листов.
    flags = await feature_flags.as_mapping(
        session, settings, feature_flags.EvaluationContext(workspace_id=context.tenant)
    )
    if not flags["cad.export"] or not flags[cad_facades_v2.FEATURE]:
        return
    facades = await accepted_facades(session, storage, project)
    if facades:
        collected.facade_views_count = len(facades)
        collected.facades = await asyncio.to_thread(cad_facade_takeoff.build_takeoff, facades)


async def collect(
    session: SessionDep,
    storage: StorageDep,
    settings: SettingsDep,
    context: TenantScope,
    project: Project,
) -> _Collected:
    """Листы проекта читаются строго по очереди (сессия не конкурентна); сбой листа - пропуск."""
    collected = _Collected()
    await _collect_facades(session, storage, settings, context, project, collected)
    # Один снимок отбора, высот и плиты для поиска повторов и суммирования (ADR-0065).
    # Сами файлы всех этажей между двумя проходами в памяти не держим.
    inputs = await cad_building3d_assembly._collect(
        session, storage, context.tenant, project.id, include_walls=False, all_sections=False
    )
    for item in inputs.excluded:
        collected.skipped.append(item.message)
        if item.reason == "other_section":
            collected.other_sections += 1
        else:
            collected.not_in_calc += 1
    repeats = await _repeated_plans(session, storage, context, project, inputs)
    collected.overview_warnings.extend(repeats.warnings)
    sheets = inputs.sheets
    shared = ProjectTotalsCache(
        context.tenant,
        project.id,
        inputs.project_slab,
        {(s.revision_id, s.page_index, s.view): s.overrides for s in sheets},
        quantities_only=True,
    )
    del inputs
    generator = current_walls_generator(settings)
    finishing = await shared.finishing(session, None)
    without_finish = finishing is not None and finishing.without_finish
    templates = [
        cad_finish_templates.template_read(row)
        for row in await cad_finish_templates.list_templates(session, project_id=project.id)
    ]
    roof_templates = [
        cad_roof_templates.template_read(row)
        for row in await cad_roof_templates.list_templates(session, project_id=project.id)
    ]
    collected.wet_templates = await cad_waterproofing_templates.read_templates(
        session, project_id=project.id
    )
    pages_done: set[tuple[uuid.UUID, int]] = set()

    async def collect_sheet(ref: cad_building3d.SheetRef) -> None:
        # Отдельный вызов освобождает локальные ссылки на JSON, задания и зоны даже при пропуске.
        if ref.walls_key is None:
            collected.skipped.append(f"{ref.label}: конструкций нет")
            return
        try:
            sheet = await _sheet(session, context, project.id, ref.job_id, ref.page_index, ref.view)
            walls = await _load_walls(session, storage, sheet, cache_result=False)
            roof = await cad_roof.load_roof_sheet(
                session,
                storage,
                parent=sheet.parent,
                key=cad_roof.RoofSheetKey(project.id, ref.revision_id, ref.page_index, ref.view),
                document=walls.document,
                walls_sha256=walls.sha256,
                templates=roof_templates,
            )
            wet = await cad_waterproofing.load_wet_sheet(
                session,
                storage,
                parent=sheet.parent,
                key=WetSheetKey(project.id, ref.revision_id, ref.page_index, ref.view),
                document=walls.document,
                walls_sha256=walls.sha256,
                templates=collected.wet_templates,
            )
            wet_skipped = vor_fill_waterproofing.skipped_note(wet)
            title = walls.document.heights.title
            title_kind = None if title is None else title.kind
            floors = _sheet_floors(
                _title_floors(walls.document),
                ref.passport_floor_from,
                ref.passport_floor_to,
                title_kind,
            )
            roof_objects = (
                vor_fill.RoofObjects(
                    vor_fill.SheetSource(
                        ref.label,
                        ref.job_id,
                        ref.page_index,
                        ref.view,
                        revision_id=ref.revision_id,
                        # Кровля листа одна: на несколько этажей она не раскладывается.
                        levels=floors.levels if len(floors.levels) == 1 else (),
                    ),
                    roof,
                )
                if _relevant_roof(roof, title_kind)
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
                collected.skipped.append(f"{ref.label}: {problem}{only_roof}{wet_skipped}")
                return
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
                        _zones, mop = _mop_zones(
                            await cad_zones.list_zones(
                                session, revision_id=ref.revision_id, page_index=ref.page_index
                            )
                        )
                        if mop:
                            duplicate += (
                                f" Зоны МОП этого листа ({len(mop)}) в отделку не вошли: разметьте "
                                "их на планах частей."
                            )
                    collected.skipped.append(duplicate + wet_skipped)
                    return
            excluded, slab_left = repeats.reduced.get(view_key, (frozenset(), {}))
            page_zones = await cad_zones.list_zones(
                session, revision_id=ref.revision_id, page_index=ref.page_index
            )
            result, _levels = await _totals(
                session,
                storage,
                sheet,
                walls,
                excluded=excluded,
                slab_left=slab_left,
                shared=shared,
                page_zones=page_zones,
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
                ref.label,
                ref.job_id,
                ref.page_index,
                ref.view,
                note,
                floors.count,
                revision_id=ref.revision_id,
                levels=floors.levels,
            )
            collected.sheets.append(vor_fill.SheetObjects.from_result(source, result))
            del walls, result
            if roof_objects is not None:
                collected.roofs.append(roof_objects)
            collected.wet.append(
                vor_fill_waterproofing.WetObjects.on_overview(source, wet, excluded)
                if view_key in repeats.reduced
                else vor_fill_waterproofing.WetObjects(source, wet)
            )
            page = (ref.revision_id, ref.page_index)
            if page in pages_done:
                return
            pages_done.add(page)
            zones, mop = _mop_zones(page_zones)
            collected.mop_zones += len(mop)
            if not mop:
                return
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

    for ref in sheets:
        await collect_sheet(ref)
    collected.wet = vor_fill_waterproofing.in_project(collected.wet, collected.wet_templates)
    collected.underground = await vor_fill_underground.load(
        session, project_id=project.id, templates=collected.wet_templates
    )
    collected.skipped.extend(vor_fill_underground.skipped_sheets(collected.underground))
    return collected


@dataclass(frozen=True, slots=True)
class ProjectObjects:
    """Объекты проекта, причины отсутствия видов и предупреждения сборки; без ВОР Заказчика."""

    objects: list[VorObjectRead]
    unavailable: list[VorKindUnavailableRead]
    warnings: list[str]
    collected: _Collected


def _warnings(collected: _Collected, objects: Sequence[VorObjectRead]) -> list[str]:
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
    warnings.extend(vor_fill_waterproofing.wet_warnings(collected.wet))
    warnings.extend(vor_fill_underground.underground_warnings(collected.underground))
    if collected.facades is not None:
        warnings.extend(collected.facades.warnings)
    missing = vor_fill.missing_warning(collected.sheets)
    if missing is not None:
        warnings.append(missing)
    incomplete = sum(1 for obj in objects if obj.incomplete)
    if incomplete:
        warnings.append(
            f"Объектов с неполным количеством (часть величин не определена): {incomplete}."
        )
    return warnings


def collected_objects(collected: _Collected) -> list[VorObjectRead]:
    """Объекты сверки собранных листов; одни и те же у ВОР, «Объёмов» и ИИ-сопоставления."""
    objects = vor_fill.build_objects(
        collected.sheets, collected.finishes, collected.roofs, facades=collected.facades or ()
    )
    objects += vor_fill_waterproofing.build_wet_objects(collected.wet, collected.wet_templates)
    return objects + vor_fill_underground.build_underground_objects(collected.underground)


async def build_project_objects(
    session: SessionDep,
    storage: StorageDep,
    settings: SettingsDep,
    context: TenantScope,
    project: Project,
) -> ProjectObjects:
    collected = await collect(session, storage, settings, context, project)
    objects = collected_objects(collected)
    unavailable = vor_fill.unavailable_kinds(
        objects,
        sheets_count=len(collected.sheets),
        mop_zones_count=collected.mop_zones,
        roof_areas_count=sum(len(roof.sheet.areas) for roof in collected.roofs),
        facade_views_count=collected.facade_views_count,
    )
    unavailable += vor_fill_waterproofing.wet_unavailable(objects, collected.wet)
    unavailable += vor_fill_underground.underground_unavailable(collected.underground)
    return ProjectObjects(objects, unavailable, _warnings(collected, objects), collected)
