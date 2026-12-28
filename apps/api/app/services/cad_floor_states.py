"""Состояние листов CAD по этажам: корпус и секция -> этаж -> листы.

Листы и их состояние - те же, что в сводке проекта (`cad_summary.revision_states`). Корпус и этаж
берутся как в «Здании»: из заголовка плана (`cad_walls`), без него - из паспорта листа. Всё читается
из базы: сборка «Здания» открывает файлы конструкций каждого листа и для списка этажей не годится,
поэтому сведение корпусов по осям, которое делает только она, здесь не повторяется.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_constructions import CadSheetFloorTitle
from app.contracts.cad_summary import (
    CadFloorGroupRead,
    CadFloorSheetRead,
    CadFloorStateRead,
    CadProjectFloorsRead,
)
from app.models import Sheet, SheetPassport
from app.services import cad_building3d as b3d
from app.services import cad_summary
from app.services import documents as documents_service
from app.services.cad_building3d_assembly import floor_numbers
from app.services.consistency.building_frame import level_code, level_rank

# Уровень без номера по виду плана в заголовке - теми же словами, что пишет паспорт листа.
_TITLE_LEVELS: Final = {
    "roof": "кровля",
    "roof_exit": "выход на кровлю",
    "technical": "технический этаж",
}
_PageKey = tuple[uuid.UUID, int]
_Group = tuple[str, str, str | None, str | None]


@dataclass(frozen=True, slots=True)
class _Place:
    group: _Group
    # Номер этажа и подпись; этаж не определён - пусто.
    levels: tuple[tuple[int | None, str], ...]


def _group(title: CadSheetFloorTitle | None, passport: Any) -> _Group:
    corps = b3d._clean(title.corps) if title is not None else None
    section = b3d._clean(title.section) if title is not None else None
    if passport is not None:
        building = b3d._clean(passport.building)
        # Заголовок и паспорт называют разные корпуса: секция паспорта - чужого корпуса.
        if section is None and corps in (None, building):
            section = b3d._clean(passport.section)
        corps = corps or building
    key, label = b3d.group_of(corps, section)
    return key, label, corps, section


def place_of(title: CadSheetFloorTitle | None, passport: Any) -> _Place:
    """Корпус и этажи листа; `passport` - строка с полями паспорта листа."""
    numbers = floor_numbers(
        title.floors if title is not None else (),
        None if passport is None else passport.level_from_ordinal,
        None if passport is None else passport.level_to_ordinal,
    )
    levels: list[tuple[int | None, str]] = [(n, level_code(n)) for n in dict.fromkeys(numbers)]
    if not levels:
        named = _TITLE_LEVELS.get((title.kind if title is not None else None) or "")
        # Уровень паспорта с номером сюда не годится: его диапазон уже признан ошибкой разбора.
        if named is None and passport is not None and passport.level_from_ordinal is None:
            named = (passport.level_from or "").strip().lower() or None
        if named is not None:
            levels.append((None, named))
    return _Place(_group(title, passport), tuple(levels))


@dataclass(frozen=True, slots=True)
class _Item:
    sheet: CadFloorSheetRead
    place: _Place


async def _passports(
    session: AsyncSession, revision_ids: Sequence[uuid.UUID]
) -> dict[_PageKey, Any]:
    rows = await session.execute(
        select(
            SheetPassport.revision_id,
            SheetPassport.page_index,
            SheetPassport.building,
            SheetPassport.section,
            SheetPassport.level_from,
            SheetPassport.level_from_ordinal,
            SheetPassport.level_to_ordinal,
        ).where(SheetPassport.revision_id.in_(revision_ids), SheetPassport.status != "rejected")
    )
    return {(row.revision_id, row.page_index): row for row in rows.all()}


async def _items(
    session: AsyncSession, revisions: Sequence[cad_summary.RevisionStates]
) -> list[_Item]:
    """Листы в порядке документов и страниц."""
    revision_ids = [revision.revision_id for revision in revisions]
    passports = await _passports(session, revision_ids)
    sheet_rows = await session.execute(
        select(Sheet.revision_id, Sheet.page_index, Sheet.id).where(
            Sheet.revision_id.in_(revision_ids)
        )
    )
    sheet_ids = {(revision_id, page): item for revision_id, page, item in sheet_rows.tuples()}
    pipeline_sheets = {
        (revision.revision_id, sheet.page_index): sheet
        for revision in revisions
        if revision.pipeline is not None
        for sheet in revision.pipeline.sheets
    }
    # Листа КР без работы CAD в конвейере нет: его название читается отдельно.
    untitled = [
        sheet_ids[key]
        for revision in revisions
        for page in revision.states
        if (key := (revision.revision_id, page)) not in pipeline_sheets and key in sheet_ids
    ]
    stamps = await documents_service.sheet_titles(session, sheet_ids=untitled)
    items: list[_Item] = []
    for revision in revisions:
        for page, state in sorted(revision.states.items()):
            key = (revision.revision_id, page)
            known = pipeline_sheets.get(key)
            sheet_id = sheet_ids.get(key)
            title = known.title if known is not None else None
            if title is None and sheet_id is not None:
                title = stamps.get(sheet_id)
            items.append(
                _Item(
                    CadFloorSheetRead(
                        sheet_id=sheet_id,
                        document_id=revision.document_id,
                        revision_id=revision.revision_id,
                        page_index=page,
                        section=revision.section,
                        title=title or revision.mask_titles.get(page),
                        state=state,
                    ),
                    place_of(None if known is None else known.floor_title, passports.get(key)),
                )
            )
    return items


def assemble(items: Sequence[_Item]) -> CadProjectFloorsRead:
    """Раскладка по корпусам и этажам; порядок листов внутри этажа - как в `items`."""
    placed: dict[str, dict[tuple[int | None, str], list[CadFloorSheetRead]]] = {}
    # Подпись группы - от первого листа: регистр букв у листов бывает разный, ключ один.
    named: dict[str, _Group] = {}
    unknown: list[CadFloorSheetRead] = []
    for item in items:
        if not item.place.levels:
            unknown.append(item.sheet)
            continue
        key = item.place.group[0]
        named.setdefault(key, item.place.group)
        floors = placed.setdefault(key, {})
        for level in item.place.levels:
            floors.setdefault(level, []).append(item.sheet)

    groups: list[CadFloorGroupRead] = []
    for key, label, corps, section in sorted(
        named.values(), key=lambda g: (g[0] == b3d.GROUP_NONE_KEY, b3d._natural_key(g[1]), g[0])
    ):
        groups.append(
            CadFloorGroupRead(
                key=key,
                label=label,
                corps=corps,
                section=section,
                floors=[
                    CadFloorStateRead(
                        floor=level[0],
                        label=level[1],
                        sheets=sheets,
                        **cad_summary.count_states(s.state for s in sheets).model_dump(),
                    )
                    for level, sheets in sorted(
                        placed[key].items(), key=lambda pair: (level_rank(*pair[0]), pair[0][1])
                    )
                ],
            )
        )
    ordered = [s for group in groups for floor in group.floors for s in floor.sheets] + unknown
    return CadProjectFloorsRead(
        groups=groups,
        unknown_floor=unknown,
        next_review=next((sheet for sheet in ordered if sheet.state == "review"), None),
        **cad_summary.count_states(item.sheet.state for item in items).model_dump(),
    )


async def build_floors(
    session: AsyncSession, *, workspace_id: uuid.UUID, project_id: uuid.UUID
) -> CadProjectFloorsRead:
    revisions = await cad_summary.revision_states(
        session, workspace_id=workspace_id, project_ids=[project_id]
    )
    return assemble(await _items(session, revisions))
