"""Общий план этажа и листы его частей «в осях»: каждый участок в объёмы один раз (ADR-0065).

Общий план (М 1:200) и планы того же этажа по частям (М 1:100) показывают одни и те же стены.
Часть подробнее, поэтому уступает всегда общий план, и только там, где часть действительно стоит:

- конструкция общего плана не складывается, если на её месте стоят конструкции листов-частей;
- конструкция, которой на частях нет, остаётся: участок непостроенной части не теряется;
- не осталось ничего - лист уходит целиком (`covered`);
- место части не подтверждено стенами обоих листов (а где стен почти нет - общими осями и плитой) -
  всё по-прежнему, но с предупреждением.

Чистый расчёт по этажам листов; отпечатки конструкций - `cad_plan_parts`.
"""

from __future__ import annotations

import dataclasses
import functools
import re
import uuid
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from app.contracts.cad_building3d import CadBuilding3dFloorRead
from app.services import cad_building3d as b3d
from app.services import cad_plan_parts as parts
from app.services.calc_sheets import is_forced

# Доля конструкции общего плана на листах-частях, с которой она считается той же самой.
COVERED_SHARE: Final = 0.9
# Меньше этой доли - конструкции на частях нет; между долями она стоит и там, и там.
TOUCHED_SHARE: Final = 0.1
# Место части подтверждено: на её участке хотя бы половина контура стен общего плана лежит на
# стенах части (случайное совпадение чужого места - до четверти), всего не меньше 80 точек (16 м).
PROOF_SHARE: Final = 0.5
PROOF_MIN_POINTS: Final = 80

CODE_COVERED: Final = "overview_covered"
CODE_REDUCED: Final = "overview_reduced"
CODE_UNPROVEN: Final = "overview_parts_unproven"
CODE_FORCED: Final = "overview_forced"
# Предупреждения, которые касаются объёмов: их повторяет ВОР.
WARNING_CODES: Final = frozenset({CODE_REDUCED, CODE_UNPROVEN, CODE_FORCED})

Placed = Callable[[], tuple[Sequence[CadBuilding3dFloorRead], frozenset[str]]]


@dataclass(frozen=True, slots=True)
class Overview:
    """Что решено об общем плане; номера листов - индексы входных этажей.

    `excluded` - конструкции, части плиты и проёмы, посчитанные на листах `parts`; `left` - сколько
    конструкций остаётся, из них `shared` частично стоят и на частях. `unproven` - листы-части, чьё
    место на общем плане не подтверждено. `forced` - человек велел складывать документ всегда:
    части найдены, но из общего плана ничего не убрано.
    """

    parts: tuple[int, ...]
    unproven: tuple[int, ...]
    excluded: frozenset[str] = frozenset()
    removed: int = 0
    left: int = 0
    shared: int = 0
    forced: bool = False

    @property
    def covered(self) -> bool:
        return bool(self.excluded) and self.left == 0


# --------------------------------------------------------------------------- какие листы сравнивать


def _passport_floors(sheet: b3d.SheetRef) -> frozenset[int]:
    first = sheet.passport_floor_from
    if first is None:
        return frozenset()
    last = first if sheet.passport_floor_to is None else sheet.passport_floor_to
    return frozenset(range(first, last + 1))


def mark_plan_sheets(sheets: Sequence[b3d.SheetRef]) -> list[b3d.SheetRef]:
    """Отметить листы, которым нужны отпечатки конструкций: части «в осях» и возможные общие планы.

    Документов с частями немного; остальные листы читаются и кешируются как раньше.
    """
    floors: dict[object, list[frozenset[int]]] = {}
    for sheet in sheets:
        if parts.is_part_title(sheet.stamp_title):
            floors.setdefault(sheet.document_id, []).append(_passport_floors(sheet))

    def wanted(sheet: b3d.SheetRef) -> bool:
        if sheet.walls_key is None or sheet.document_id not in floors:
            return False
        own = _passport_floors(sheet)
        return not own or any(not other or own & other for other in floors[sheet.document_id])

    return [dataclasses.replace(s, plan_parts=True) if wanted(s) else s for s in sheets]


def unbuilt_parts(
    sheets: Sequence[b3d.SheetRef],
    overview: b3d.SheetRef,
    empty: Collection[tuple[uuid.UUID, int, int]] = (),
) -> list[b3d.SheetRef]:
    """Листы-части того же документа и этажа (по паспорту) без посчитанных конструкций.

    `empty` - виды, где расчёт был, но конструкций не нашёл.
    """
    own = _passport_floors(overview)
    return [
        sheet
        for sheet in sheets
        if (sheet.walls_key is None or (sheet.revision_id, sheet.page_index, sheet.view) in empty)
        and sheet.document_id == overview.document_id
        and parts.is_part_title(sheet.stamp_title)
        and own
        and _passport_floors(sheet) == own
    ]


def plan_sheet(
    sheet: b3d.SheetRef, floors: Sequence[int], footprints: Sequence[parts.Footprint]
) -> parts.PlanSheet | None:
    """Описание листа для сравнения; без названия в штампе не отличить общий план от части."""
    if not footprints or not sheet.stamp_title:
        return None
    return parts.PlanSheet(
        document_id=sheet.document_id,
        part=parts.is_part_title(sheet.stamp_title),
        floors=frozenset(floors),
        forced=is_forced(sheet),
        footprints=tuple(footprints),
    )


def is_part(item: b3d.BuiltFloor) -> bool:
    return item.plan is not None and item.plan.part


def _differ(first: str | None, second: str | None) -> bool:
    return bool(first and second and first.casefold() != second.casefold())


def _names(value: str | None) -> frozenset[str]:
    """Корпуса или секции из подписи: «1, 2» и «12-14» - перечень, «А» - одно имя."""
    result: set[str] = set()
    for piece in re.split(r"[,;]", (value or "").casefold()):
        span = re.fullmatch(r"\s*(\d{1,3})\s*[-–—]\s*(\d{1,3})\s*", piece)
        if span is not None:
            result.update(str(n) for n in range(int(span[1]), int(span[2]) + 1))
        elif piece.strip():
            result.add(piece.strip())
    return frozenset(result)


def _same_floor(first: b3d.BuiltFloor, second: b3d.BuiltFloor) -> bool:
    """Один этаж: одни и те же номера этажей, а без номеров - одна отметка.

    Номер сильнее отметки: у стилобата отметка общего плана и частей расходится на метры.
    """
    one, two = first.plan, second.plan
    if one is None or two is None or _differ(first.floor.kind, second.floor.kind):
        return False
    if one.floors or two.floors:
        return one.floors == two.floors
    return (
        first.typical is None
        and second.typical is None
        and first.floor.elevation_known
        and second.floor.elevation_known
        and abs(first.floor.base_z_mm - second.floor.base_z_mm) <= b3d.SITE_SAME_LEVEL_MM
    )


def _candidate(overview: b3d.BuiltFloor, other: b3d.BuiltFloor) -> bool:
    """Лист может быть частью общего плана: назван «в осях» либо план корпуса рядом с общим."""
    one, two = overview.plan, other.plan
    if one is None or two is None or one.document_id != two.document_id:
        return False
    corps = _names(overview.floor.corps or overview.hint[0])
    section = _names(overview.floor.section or overview.hint[1])
    other_corps = _names(other.floor.corps or other.hint[0])
    other_section = _names(other.floor.section or other.hint[1])
    if (corps and other_corps and not corps & other_corps) or (
        section and other_section and not section & other_section
    ):
        return False
    return (
        (two.part or bool(other_corps and (not corps or other_corps < corps)))
        and _same_floor(overview, other)
        and b3d._floor_area_m2(other.floor) < b3d._floor_area_m2(overview.floor)
    )


# --------------------------------------------------------------------------- место части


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
    placed: Placed,
    overview: int,
    part: int,
) -> list[Callable[[], parts.Move | None]]:
    """Способы перевести лист-часть в кадр общего плана, от прямого к косвенному."""

    def by_group() -> parts.Move | None:
        first, second = aligned[overview], aligned[part]
        if first.group_key != second.group_key or "none" in (first.alignment, second.alignment):
            return None
        return _move(second).into(_move(first))

    def by_site() -> parts.Move | None:
        floors, groups = placed()
        first, second = floors[overview], floors[part]
        if "none" in (first.alignment, second.alignment) or not (
            {first.group_key, second.group_key} <= groups
        ):
            return None
        return _move(second).into(_move(first))

    return [by_group, functools.partial(_by_axes, items, overview, part), by_site]


def _located(
    plan: parts.PlanSheet,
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
        total, hits = parts.evidence(plan.footprints, region)
        if total >= PROOF_MIN_POINTS and hits >= PROOF_SHARE * total:
            return region, False
        # Стен общего плана на участке части нет и плиты не накладываются: двоиться нечему.
        doubt = total >= PROOF_MIN_POINTS or any(
            parts.slab_share(item, region) >= TOUCHED_SHARE
            for item in plan.footprints
            if item.kind == "slab"
        )
    # Стен на общем плане почти нет, сверять не с чем: место дают общие оси двух листов, если
    # плита части при этом лежит на плите общего плана, а редкие стены не против.
    move = direct() if doubt else None
    if move is not None:
        region = parts.region_of(parts.moved(part_plan.footprints, move))
        total, hits = parts.evidence(plan.footprints, region)
        common = len(region.slabs & parts.region_of(plan.footprints).slabs)
        if (
            region.slabs
            and total < PROOF_MIN_POINTS
            and hits >= PROOF_SHARE * total
            and common >= COVERED_SHARE * len(region.slabs)
        ):
            return region, False
    return None, doubt


# --------------------------------------------------------------------------- решение


def _share(item: parts.Footprint, region: parts.Region) -> float:
    return parts.slab_share(item, region) if item.kind == "slab" else parts.wall_share(item, region)


def _compare(
    plan: parts.PlanSheet, regions: Mapping[int, parts.Region]
) -> tuple[frozenset[str], list[parts.Footprint], list[parts.Footprint]]:
    """Адреса, посчитанные на частях; оставшиеся конструкции; из них - стоящие и там, и там."""
    union = parts.Region()
    for region in regions.values():
        union.add(region)
    excluded: set[str] = set()
    left: list[parts.Footprint] = []
    shared: list[parts.Footprint] = []
    for item in plan.footprints:
        if item.kind == "opening":
            continue
        share = _share(item, union)
        if share >= COVERED_SHARE:
            excluded.add(item.id)
            continue
        left.append(item)
        if share >= TOUCHED_SHARE:
            shared.append(item)
    for item in plan.footprints:
        # Проём следует за своей стеной; без стен рядом - за таким же проёмом на части.
        if item.kind == "opening" and (
            all(host in excluded for host in item.hosts)
            if item.hosts
            else parts.opening_known(item, union)
        ):
            excluded.add(item.id)
    return frozenset(excluded), left, shared


def find_overviews(
    items: Sequence[b3d.BuiltFloor],
    aligned: Sequence[CadBuilding3dFloorRead],
    superseded: Mapping[int, int],
    placed: Placed,
) -> dict[int, Overview]:
    """Общие планы этажей и что из них уже стоит на листах-частях.

    `superseded` - дубли, снятые сравнением листа с листом (`find_superseded`). Часть, снятая как
    дубль этого же общего плана, возвращается вместо него, когда общий план её участок отдаёт
    целиком; иначе она остаётся снятой, а её участок считается по общему плану.
    """
    result: dict[int, Overview] = {}
    for index, item in enumerate(items):
        plan = item.plan
        if plan is None or plan.part or index in superseded:
            continue
        near = [
            i
            for i, other in enumerate(items)
            if i != index
            and (i not in superseded or superseded[i] == index)
            and _candidate(item, other)
        ]
        if not any(is_part(items[i]) for i in near):
            continue
        regions: dict[int, parts.Region] = {}
        unproven: list[int] = []
        for i in near:
            part_plan = items[i].plan
            if part_plan is None:
                continue
            region, doubt = _located(
                plan,
                part_plan,
                _moves(items, aligned, placed, index, i),
                functools.partial(_by_axes, items, index, i),
            )
            if region is not None:
                regions[i] = region
            elif doubt and part_plan.part and i not in superseded:
                unproven.append(i)
        if plan.forced:
            counted = tuple(i for i in regions if i not in superseded)
            if counted or unproven:
                result[index] = Overview(counted, tuple(unproven), forced=True)
            continue
        while True:
            excluded, left, shared = _compare(plan, regions)
            # Снятый дубль нельзя вернуть, пока на его участке остаётся конструкция общего плана.
            entangled = [
                i
                for i in regions
                if i in superseded
                and any(_share(one, regions[i]) >= TOUCHED_SHARE for one in shared)
            ]
            if not entangled:
                break
            for i in entangled:
                del regions[i]
        if excluded or unproven:
            count = sum(1 for one in plan.footprints if one.kind != "opening")
            result[index] = Overview(
                tuple(regions),
                tuple(unproven),
                excluded,
                removed=count - len(left),
                left=len(left),
                shared=len(shared),
            )
    return result


def reduced(item: b3d.BuiltFloor, excluded: frozenset[str]) -> b3d.BuiltFloor:
    """Этаж общего плана без конструкций, которые показаны и посчитаны на листах-частях.

    Габарит, оси и ядра прежние: по ним этаж совмещается и ставится на объект.
    """
    if item.plan is None or not excluded:
        return item
    floor = item.floor
    update: dict[str, object] = {}
    if floor.walls is not None:
        update["walls"] = [wall for wall in floor.walls if wall.id not in excluded]
    if floor.windows is not None:
        update["windows"] = [w for w in floor.windows if w.opening_id not in excluded]
    left = [one for one in item.plan.footprints if one.id not in excluded]
    slabs = [one.rings[0] for one in left if one.kind == "slab"]
    if any(one.kind == "slab" and one.id in excluded for one in item.plan.footprints):
        slabs.sort(key=b3d._polygon_area, reverse=True)
        if slabs:
            outlines = [b3d.simplify_ring(ring) for ring in slabs]
            update |= {"outline": outlines[0], "outline_parts": outlines[1:]}
        else:
            box = b3d.bbox_of([ring for one in left if one.kind == "wall" for ring in one.rings])
            if box is not None:
                update |= {
                    "outline": b3d._rectangle(box),
                    "outline_source": "bbox",
                    "outline_parts": [],
                    "levels": [],
                }
    return dataclasses.replace(item, floor=floor.model_copy(update=update))


# --------------------------------------------------------------------------- пояснения человеку


def messages(
    overview: Overview,
    sheet: b3d.SheetRef,
    built: Sequence[b3d.SheetRef],
    sheets: Sequence[b3d.SheetRef],
    empty: Collection[tuple[uuid.UUID, int, int]] = (),
) -> list[tuple[str, str]]:
    """Код и текст: лист ушёл целиком, вошёл остатком, части не сопоставлены, решение человека."""

    def names(items: Sequence[b3d.SheetRef]) -> str:
        return "; ".join(item.label for item in items)

    counted = names([built[i] for i in overview.parts])
    result: list[tuple[str, str]] = []
    if overview.forced and overview.parts:
        result.append(
            (
                CODE_FORCED,
                f"{sheet.label}: документ включён в расчёт человеком - общий план этажа "
                f"складывается вместе с планами его частей ({counted}), возможен двойной счёт.",
            )
        )
    elif overview.covered:
        result.append(
            (
                CODE_COVERED,
                f"{sheet.label}: общий план этажа, все его конструкции посчитаны на планах "
                f"частей: {counted}.",
            )
        )
    elif overview.excluded:
        text = (
            f"{sheet.label}: общий план этажа складывается остатком. Конструкций посчитано на "
            f"планах частей - {overview.removed} ({counted}), осталось на общем плане - "
            f"{overview.left}."
        )
        if overview.shared:
            text += (
                f" Из оставшихся частично стоят и на планах частей - {overview.shared}: сложены "
                "целиком, возможен двойной счёт."
            )
        waiting = unbuilt_parts(sheets, sheet, empty)
        if waiting:
            text += f" Планы частей без конструкций: {names(waiting)}."
        result.append((CODE_REDUCED, text))
    if overview.unproven:
        result.append(
            (
                CODE_UNPROVEN,
                f"{sheet.label}: общий план этажа, место планов его частей на нём не подтверждено "
                f"({names([built[i] for i in overview.unproven])}) - их конструкции могут быть "
                "сложены дважды.",
            )
        )
    return result
