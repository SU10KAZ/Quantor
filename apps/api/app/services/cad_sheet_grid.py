"""Сетка здания для видов КР: оси действующего выпуска базы. Здание здесь не пересчитывается."""

from __future__ import annotations

import math
from collections import OrderedDict, defaultdict
from itertools import combinations
from typing import Final
from uuid import UUID
from zipfile import BadZipFile

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_project_context import CadProjectCoordinationContext
from app.contracts.tender_exchange import (
    ObjectBaseCoordination,
    ObjectBaseCoordinationAxis,
    ObjectBaseCoordinationGroup,
)
from app.models import Project, TenderBaseRelease
from app.services import cad_project_context
from app.services.cad_building3d import AXIS_TOLERANCE_MM
from app.services.cad_building3d_grid import GRID_AGREE_DEG
from app.services.cad_sheet_axes import Line, Lines, dot, turn
from app.services.model_sheets import normalize_label
from app.services.tender_base_coordination import SPREAD_DOUBT_MM
from app.storage.base import ObjectStorage

NO_RELEASE: Final = (
    "Сетки здания нет: у проекта нет действующего выпуска базы. Виды стоят на опорном виде тома."
)
# Выпуск неизменяем, а страница просит все тома проекта подряд: пакет качается один раз.
CACHE_MAX: Final = 8
_CACHE: OrderedDict[UUID, CadProjectCoordinationContext] = OrderedDict()


async def active(
    session: AsyncSession, storage: ObjectStorage, project: Project
) -> tuple[CadProjectCoordinationContext | None, str]:
    """Сетка действующего выпуска базы либо причина, почему её нет. Здание не пересчитывается."""
    release_id = await session.scalar(
        select(TenderBaseRelease.id)
        .where(
            TenderBaseRelease.workspace_id == project.workspace_id,
            TenderBaseRelease.project_id == project.id,
            TenderBaseRelease.revoked_at.is_(None),
        )
        .order_by(TenderBaseRelease.number.desc())
        .limit(1)
    )
    if release_id is None:
        return None, NO_RELEASE
    grid = _CACHE.get(release_id)
    if grid is None:
        try:
            grid = await cad_project_context._active_release_coordination(
                session, storage, workspace_id=project.workspace_id, project_id=project.id
            )
        except BadZipFile:
            # Испорченный пакет — не отказ тома: виды встанут на опорный вид.
            grid = None
        if grid is None or grid.release_id is None:
            return None, "Сетка выпуска базы не прочитана. Виды стоят на опорном виде тома."
        _CACHE[grid.release_id] = grid
        while len(_CACHE) > CACHE_MAX:
            _CACHE.popitem(last=False)
    return grid, ""


def _axis_line(axis: ObjectBaseCoordinationAxis) -> Line:
    x, y = axis.direction
    n = -y / math.hypot(x, y), x / math.hypot(x, y)
    return Line(n, dot(n, (axis.point_mm[0], axis.point_mm[1])))


def _same_place(a: ObjectBaseCoordinationAxis, b: ObjectBaseCoordinationAxis) -> bool:
    line = _axis_line(b)
    return (
        abs(turn(_axis_line(a).n, line.n)) <= GRID_AGREE_DEG
        and abs(dot(line.n, (a.point_mm[0], a.point_mm[1])) - line.d) <= AXIS_TOLERANCE_MM
    )


def lines(grid: ObjectBaseCoordination) -> tuple[Lines, list[str]]:
    """Оси здания и названия групп, которые в опору не взяты.

    Ось, разошедшаяся между этажами, не опора. Группа, чьи общие марки все стоят не там, где у
    согласных между собой групп, на объект не поставлена: её координаты чужие.
    """
    axes: list[tuple[ObjectBaseCoordinationGroup, dict[str, list[ObjectBaseCoordinationAxis]]]] = []
    for group in grid.groups:
        known: dict[str, list[ObjectBaseCoordinationAxis]] = defaultdict(list)
        for axis in group.axes:
            if axis.spread_mm <= SPREAD_DOUBT_MM and any(axis.direction):
                known[normalize_label(axis.label)].append(axis)
        axes.append((group, known))
    agrees: dict[int, set[int]] = defaultdict(set)
    clashes: dict[int, set[int]] = defaultdict(set)
    for (i, (_, a)), (j, (_, b)) in combinations(enumerate(axes), 2):
        for label in a.keys() & b.keys():
            same = any(_same_place(x, y) for x in a[label] for y in b[label])
            relation = agrees if same else clashes
            relation[i].add(j)
            relation[j].add(i)
    found: Lines = defaultdict(list)
    strangers: list[str] = []
    for i, (group, known) in enumerate(axes):
        if not agrees[i] and any(agrees[j] for j in clashes[i]):
            strangers.append(group.group_label)
            continue
        for label, places in known.items():
            found[label] += [_axis_line(axis) for axis in places]
    return found, strangers
