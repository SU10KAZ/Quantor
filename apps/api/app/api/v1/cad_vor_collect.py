"""Объекты количеств проекта: общая сборка для заполнения ВОР и «Объёмов» на главной.

Маршрутов здесь нет. Листы читаются расчётом конструкций (`cad_constructions`), поэтому модуль
стоит рядом с маршрутами, а не в `services`: сервисы от слоя API не зависят. ВОР Заказчика сборка
не читает и ничего в проекте не меняет.
"""

from __future__ import annotations

import dataclasses
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from fastapi import HTTPException

from app.api.v1.cad_constructions import _load_walls, _sheet, _totals
from app.api.v1.deps import SessionDep, SettingsDep, StorageDep
from app.auth.context import TenantScope
from app.contracts.cad_building3d import CadBuilding3dServiceReason
from app.contracts.cad_constructions import WallsDocument
from app.contracts.cad_roof import CadRoofSheetRead
from app.contracts.vor_fill import VorKindUnavailableRead, VorObjectRead
from app.errors import DomainError
from app.models import CadZone, Project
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
)
from app.services.cad_floor_title import floors_text
from app.services.cad_walls_version import current_walls_generator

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
    session: SessionDep, storage: StorageDep, context: TenantScope, project: Project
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


async def collect(
    session: SessionDep,
    storage: StorageDep,
    settings: SettingsDep,
    context: TenantScope,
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
                    vor_fill.SheetSource(
                        ref.label,
                        ref.job_id,
                        ref.page_index,
                        ref.view,
                        revision_id=ref.revision_id,
                    ),
                    roof,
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
                ref.label,
                ref.job_id,
                ref.page_index,
                ref.view,
                note,
                floors.count,
                revision_id=ref.revision_id,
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
    missing = vor_fill.missing_warning(collected.sheets)
    if missing is not None:
        warnings.append(missing)
    incomplete = sum(1 for obj in objects if obj.incomplete)
    if incomplete:
        warnings.append(
            f"Объектов с неполным количеством (часть величин не определена): {incomplete}."
        )
    return warnings


async def build_project_objects(
    session: SessionDep,
    storage: StorageDep,
    settings: SettingsDep,
    context: TenantScope,
    project: Project,
) -> ProjectObjects:
    collected = await collect(session, storage, settings, context, project)
    objects = vor_fill.build_objects(collected.sheets, collected.finishes, collected.roofs)
    unavailable = vor_fill.unavailable_kinds(
        objects,
        sheets_count=len(collected.sheets),
        mop_zones_count=collected.mop_zones,
        roof_areas_count=sum(len(roof.sheet.areas) for roof in collected.roofs),
    )
    return ProjectObjects(objects, unavailable, _warnings(collected, objects), collected)
