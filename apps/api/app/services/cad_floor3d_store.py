"""Хранение данных человека для 3D-вида этажа: уровень проекта и решения по отверстиям плиты.

Уровень проекта — на проект (толщина плиты из разреза), решения — на лист (ревизия, страница, вид)
и ключ геометрии отверстия (ADR-0039). Модуль не знает про walls.json: проверку существования
отверстия делает вызывающий.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncGenerator, Callable
from contextlib import aclosing

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_floor3d import (
    CadProjectLevelsRead,
    CadProjectLevelsWrite,
    WallsFloorExtras,
    WallsSlabHole,
)
from app.models import CadProjectLevels, CadSlabHoleDecision
from app.services.cad_floor3d import hole_keys, match_moved_holes

# Плиты прежних результатов вида, от нового к старому; читаются лениво, по одной.
OlderExtras = Callable[[], AsyncGenerator[WallsFloorExtras]]


async def load_project_levels(
    session: AsyncSession, *, project_id: uuid.UUID
) -> CadProjectLevelsRead:
    row = await session.scalar(
        select(CadProjectLevels)
        .where(CadProjectLevels.project_id == project_id)
        .execution_options(populate_existing=True)
    )
    if row is None:
        return CadProjectLevelsRead(slab_thickness_mm=None, slab_source_ref=None, updated_at=None)
    return CadProjectLevelsRead(
        slab_thickness_mm=row.slab_thickness_mm,
        slab_source_ref=row.slab_source_ref,
        updated_at=row.updated_at,
    )


async def save_project_levels(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    levels: CadProjectLevelsWrite,
    user_id: uuid.UUID | None,
) -> CadProjectLevelsRead:
    """Уровни проекта заменяются целиком; пустая толщина снимает и лист-источник."""
    thickness = levels.slab_thickness_mm
    values = {
        "slab_thickness_mm": thickness,
        "slab_source_ref": None if thickness is None else levels.slab_source_ref,
        "updated_by": user_id,
    }
    statement = insert(CadProjectLevels).values(
        project_id=project_id, workspace_id=workspace_id, **values
    )
    await session.execute(
        statement.on_conflict_do_update(
            index_elements=[CadProjectLevels.project_id],
            set_={**values, "updated_at": func.now()},
        )
    )
    return await load_project_levels(session, project_id=project_id)


async def load_hole_decisions(
    session: AsyncSession, *, revision_id: uuid.UUID, page_index: int, view: int
) -> dict[str, bool]:
    rows = await session.scalars(
        select(CadSlabHoleDecision)
        .where(
            CadSlabHoleDecision.revision_id == revision_id,
            CadSlabHoleDecision.page_index == page_index,
            CadSlabHoleDecision.view == view,
        )
        .execution_options(populate_existing=True)
    )
    return {row.hole_key: row.enabled for row in rows}


def _holes_by_key(extras: WallsFloorExtras) -> dict[str, WallsSlabHole]:
    return dict(zip(hole_keys(extras), extras.slab_holes, strict=True))


async def reconcile_hole_decisions(
    session: AsyncSession,
    *,
    revision_id: uuid.UUID,
    page_index: int,
    view: int,
    current: WallsFloorExtras,
    older: OlderExtras,
    persist: bool = False,
) -> tuple[dict[str, bool], int]:
    """Решения листа; осиротевшие после пересчёта переносятся на то же отверстие нового файла.

    Ключ отверстия - хеш геометрии: сдвиг контура на миллиметры его меняет, и «не отверстие»
    снова вычиталось. Возвращает решения и число перенесённых. Прежние файлы читаются, только
    когда есть и решение без отверстия, и отверстие без решения. `persist` - записать перенос;
    без него строки не блокируются (запрос, который не делает commit).
    """
    decisions = await load_hole_decisions(
        session, revision_id=revision_id, page_index=page_index, view=view
    )
    holes = _holes_by_key(current)
    undecided = {key for key in holes if key not in decisions}
    wanted = {key for key in decisions if key not in holes}
    if not wanted or not undecided:
        return decisions, 0
    orphans: dict[str, WallsSlabHole] = {}
    async with aclosing(older()) as files:
        async for extras in files:
            for key, hole in _holes_by_key(extras).items():
                if key in wanted:
                    orphans.setdefault(key, hole)
            if len(orphans) == len(wanted):
                break
    carried = 0
    # Пара ищется среди всех отверстий: рядом с уже решённым сосед решение не получает.
    for old_key, new_key in match_moved_holes(orphans, holes).items():
        if new_key not in undecided:
            continue
        if not persist:
            decisions[new_key] = decisions.pop(old_key)
            continue
        try:
            # Гонка с решением на тот же ключ: сирота остаётся сиротой до следующего чтения.
            async with session.begin_nested():
                await session.execute(
                    update(CadSlabHoleDecision)
                    .where(
                        CadSlabHoleDecision.revision_id == revision_id,
                        CadSlabHoleDecision.page_index == page_index,
                        CadSlabHoleDecision.view == view,
                        CadSlabHoleDecision.hole_key == old_key,
                    )
                    .values(hole_key=new_key)
                )
        except IntegrityError:
            continue
        decisions[new_key] = decisions.pop(old_key)
        carried += 1
    return decisions, carried


async def save_hole_decision(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    revision_id: uuid.UUID,
    page_index: int,
    view: int,
    hole_key: str,
    enabled: bool,
    user_id: uuid.UUID | None,
) -> None:
    statement = insert(CadSlabHoleDecision).values(
        id=uuid.uuid4(),
        workspace_id=workspace_id,
        project_id=project_id,
        revision_id=revision_id,
        page_index=page_index,
        view=view,
        hole_key=hole_key,
        enabled=enabled,
        updated_by=user_id,
    )
    await session.execute(
        statement.on_conflict_do_update(
            constraint="uq_cad_slab_hole_decisions_sheet_key",
            set_={"enabled": enabled, "updated_by": user_id, "updated_at": func.now()},
        )
    )
