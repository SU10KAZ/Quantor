"""Где листы-части стоят на общем плане этажа и чем это доказано (ADR-0065).

Сначала листы ставятся по группе или общим осям; не подтверждённые так - по стенам
(`cad_plan_parts_walls`), уже зная занятые участки. Постановка на объект здесь не используется:
это вторая расстановка всего объекта, а место она даёт хуже осей (ADR-0065).
"""

from __future__ import annotations

import functools
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from typing import Final

from app.contracts.cad_building3d import CadBuilding3dFloorRead
from app.services import cad_building3d as b3d
from app.services import cad_plan_parts as parts
from app.services import cad_plan_parts_walls as by_walls

# Доля конструкции общего плана на листах-частях, с которой она считается той же самой.
COVERED_SHARE: Final = 0.9
# Меньше этой доли плиты на частях нет; между долями она стоит и там, и там.
TOUCHED_SHARE: Final = parts.TOUCHED_SHARE


@dataclass(frozen=True, slots=True)
class Places:
    """Участки частей в кадре общего плана; номера листов - индексы входных этажей."""

    regions: dict[int, parts.Region]
    unproven: tuple[int, ...]
    # Части, чьё место найдено только по стенам.
    by_walls: tuple[int, ...]


def _move(floor: CadBuilding3dFloorRead) -> parts.Move:
    return parts.Move(floor.rotation_deg, *floor.offset_mm)


def _by_axes(items: Sequence[b3d.BuiltFloor], overview: int, part: int) -> parts.Move | None:
    """Место по собственным общим осям двух листов."""
    if not (items[overview].axes.usable and items[part].axes.usable):
        return None
    direct = b3d._align_by_labels(items[part], items[overview])
    return _move(direct) if direct.alignment == "axes" else None


def _moves(
    items: Sequence[b3d.BuiltFloor],
    aligned: Sequence[CadBuilding3dFloorRead],
    overview: int,
    part: int,
) -> list[Callable[[], parts.Move | None]]:
    """Способы перевести лист-часть в кадр общего плана, от прямого к косвенному."""

    def by_group() -> parts.Move | None:
        first, second = aligned[overview], aligned[part]
        if first.group_key != second.group_key or "none" in (first.alignment, second.alignment):
            return None
        return _move(second).into(_move(first))

    return [by_group, functools.partial(_by_axes, items, overview, part)]


def _located(
    target: by_walls.Target,
    part_plan: parts.PlanSheet,
    moves: Sequence[Callable[[], parts.Move | None]],
    direct: Callable[[], parts.Move | None],
) -> tuple[parts.Region | None, bool]:
    """Участок части в кадре общего плана и нужно ли предупреждение, если место не подтверждено."""
    doubt = True
    for find in moves:
        move = find()
        if move is None:
            continue
        region = parts.region_of(parts.moved(part_plan.footprints, move))
        total, hits = parts.evidence(target.footprints, region)
        if total >= parts.PROOF_MIN_POINTS and hits >= parts.PROOF_SHARE * total:
            return region, False
        # Стен общего плана на участке части нет и плиты не накладываются: двоиться нечему.
        doubt = total >= parts.PROOF_MIN_POINTS or any(
            parts.slab_share(item, region) >= TOUCHED_SHARE
            for item in target.footprints
            if item.kind == "slab"
        )
    # Стен на общем плане почти нет, сверять не с чем: место дают общие оси двух листов, если
    # плита части при этом лежит на плите общего плана, а редкие стены не против.
    move = direct() if doubt else None
    if move is not None:
        region = parts.region_of(parts.moved(part_plan.footprints, move))
        total, hits = parts.evidence(target.footprints, region)
        common = len(region.slabs & target.region.slabs)
        if (
            region.slabs
            and total < parts.PROOF_MIN_POINTS
            and hits >= parts.PROOF_SHARE * total
            and common >= COVERED_SHARE * len(region.slabs)
        ):
            return region, False
    return None, doubt


def place_parts(
    items: Sequence[b3d.BuiltFloor],
    aligned: Sequence[CadBuilding3dFloorRead],
    overview: int,
    near: Sequence[int],
    superseded: Collection[int],
) -> Places:
    """Участки листов `near` на общем плане `overview` и части, чьё место не подтверждено."""
    plan = items[overview].plan
    if plan is None:
        return Places({}, (), ())
    target = by_walls.Target(plan.footprints)
    regions: dict[int, parts.Region] = {}
    doubts: dict[int, bool] = {}
    pending: dict[int, parts.PlanSheet] = {}
    for i in near:
        part_plan = items[i].plan
        if part_plan is None:
            continue
        region, doubt = _located(
            target,
            part_plan,
            _moves(items, aligned, overview, i),
            functools.partial(_by_axes, items, overview, i),
        )
        if region is not None:
            regions[i] = region
        else:
            pending[i] = part_plan
            doubts[i] = doubt
    found: list[int] = []
    if pending:
        axes = {i: sheet.axes for i in near if (sheet := items[i].plan) is not None}

        def union(of: Collection[int]) -> parts.Region:
            result = parts.Region()
            for one in of:
                result.add(regions[one])
            return result

        # Листы «в осях» занимают участки первыми: план корпуса не отбирает место у части.
        order = sorted(pending, key=lambda i: not pending[i].part)
        candidates = {i: by_walls.places_on(target, pending[i].footprints) for i in order}
        # Занятый участок отсекает лишние места: повторять, пока что-то ставится.
        progress = True
        while progress:
            progress = False
            for i in order:
                if i in regions:
                    continue
                same = [j for j in regions if not (axes[i] and axes[j] and axes[i] != axes[j])]
                place = by_walls.choose(candidates[i], union(regions), union(same))
                if place is not None:
                    regions[i] = place.region
                    found.append(i)
                    progress = True
    # Предупреждаем только о листах «в осях»: план корпуса без места общего плана не касается.
    unproven = tuple(
        i
        for i, sheet in pending.items()
        if sheet.part and i not in regions and doubts[i] and i not in superseded
    )
    return Places(dict(sorted(regions.items())), unproven, tuple(sorted(found)))
