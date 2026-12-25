"""Общий план этажа и листы его частей «в осях»: каждый участок в объёмы один раз (ADR-0065).

Общий план (М 1:200) и планы того же этажа по частям (М 1:100) показывают одни и те же стены.
Часть подробнее, поэтому уступает всегда общий план, и только там, где часть действительно стоит:

- конструкция общего плана не складывается, если на её месте стоят конструкции листов-частей;
- конструкция, которой на частях нет, остаётся: участок непостроенной части не теряется;
- не осталось ничего - лист уходит целиком (`covered`);
- плита общего плана, стоящая на частях лишь частично, складывается незакрытой долей;
- место части не подтверждено стенами обоих листов (а где стен почти нет - общими осями и плитой) -
  всё по-прежнему, но с предупреждением.

Чистый расчёт по этажам листов; отпечатки конструкций - `cad_plan_parts`, место частей -
`cad_building3d_overview_places`.
"""

from __future__ import annotations

import dataclasses
import re
import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final

from app.contracts.cad_building3d import CadBuilding3dFloorRead
from app.services import cad_building3d as b3d
from app.services import cad_plan_parts as parts
from app.services.cad_building3d_overview_places import (
    COVERED_SHARE,
    TOUCHED_SHARE,
    Places,
    place_parts,
)
from app.services.calc_sheets import is_forced

CODE_COVERED: Final = "overview_covered"
CODE_REDUCED: Final = "overview_reduced"
CODE_UNPROVEN: Final = "overview_parts_unproven"
CODE_FORCED: Final = "overview_forced"
# Предупреждения, которые касаются объёмов: их повторяет ВОР.
WARNING_CODES: Final = frozenset({CODE_REDUCED, CODE_UNPROVEN, CODE_FORCED})


@dataclass(frozen=True, slots=True)
class Overview:
    """Что решено об общем плане; номера листов - индексы входных этажей.

    `excluded` - конструкции, части плиты и проёмы, посчитанные на листах `parts`; `left` - сколько
    конструкций остаётся, из них `shared` частично стоят и на частях. `unproven` - листы-части, чьё
    место на общем плане не подтверждено. `forced` - человек велел складывать документ всегда:
    части найдены, но из общего плана ничего не убрано. `slab_left` - части плиты, стоящие на
    частях не целиком: адрес -> доля, оставшаяся в расчёте; `slab_covered` - сколько процентов их
    площади стоит на частях. `by_walls` - части, чьё место найдено только по стенам.
    """

    parts: tuple[int, ...]
    unproven: tuple[int, ...]
    excluded: frozenset[str] = frozenset()
    removed: int = 0
    left: int = 0
    shared: int = 0
    forced: bool = False
    slab_left: Mapping[str, float] = field(default_factory=dict)
    slab_covered: int = 0
    by_walls: tuple[int, ...] = ()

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
        axes=parts.axes_range(sheet.stamp_title),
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


def _other_place(first: b3d.BuiltFloor, second: b3d.BuiltFloor) -> bool:
    """Планы разных корпусов или секций."""
    pairs = (
        (first.floor.corps or first.hint[0], second.floor.corps or second.hint[0]),
        (first.floor.section or first.hint[1], second.floor.section or second.hint[1]),
    )
    names = ((_names(one), _names(two)) for one, two in pairs)
    return any(bool(one and two and not one & two) for one, two in names)


def _candidate(overview: b3d.BuiltFloor, other: b3d.BuiltFloor) -> bool:
    """Лист может быть частью общего плана: назван «в осях» либо план корпуса рядом с общим."""
    one, two = overview.plan, other.plan
    if one is None or two is None or one.document_id != two.document_id:
        return False
    if _other_place(overview, other):
        return False
    corps = _names(overview.floor.corps or overview.hint[0])
    other_corps = _names(other.floor.corps or other.hint[0])
    return (
        (two.part or bool(other_corps and (not corps or other_corps < corps)))
        and _same_floor(overview, other)
        and b3d._floor_area_m2(other.floor) < b3d._floor_area_m2(overview.floor)
    )


# --------------------------------------------------------------------------- решение


def _share(item: parts.Footprint, region: parts.Region) -> float:
    """Доля конструкции на участке; у плиты - точная, по контурам, а не по клеткам."""
    if item.kind == "slab":
        return 1.0 - parts.uncovered_share(item, region.slab_rings)
    return parts.wall_share(item, region)


@dataclass(frozen=True, slots=True)
class _Split:
    """Конструкции общего плана относительно участков частей."""

    excluded: frozenset[str]
    left: list[parts.Footprint]
    # Из оставшихся - стены, стоящие и там, и там: складываются целиком.
    shared: list[parts.Footprint]
    slab_left: dict[str, float]
    slab_covered: int


def _compare(plan: parts.PlanSheet, regions: Mapping[int, parts.Region]) -> _Split:
    union = parts.Region()
    for region in regions.values():
        union.add(region)
    excluded: set[str] = set()
    left: list[parts.Footprint] = []
    shared: list[parts.Footprint] = []
    slab_left: dict[str, float] = {}
    area = covered = 0.0
    for item in plan.footprints:
        if item.kind == "opening":
            continue
        share = _share(item, union)
        if share >= COVERED_SHARE:
            excluded.add(item.id)
            continue
        left.append(item)
        if item.kind == "slab":
            if share <= TOUCHED_SHARE:
                continue
            # Двойного счёта нет: в объёмы идёт только незакрытая доля.
            slab_left[item.id] = round(1.0 - share, 4)
            size = b3d._polygon_area(item.rings[0])
            area += size
            covered += size * share
        elif parts.stands_on(item, union):
            shared.append(item)
    for item in plan.footprints:
        # Проём следует за своей стеной; без стен рядом - за таким же проёмом на части.
        if item.kind == "opening" and (
            all(host in excluded for host in item.hosts)
            if item.hosts
            else parts.opening_known(item, union)
        ):
            excluded.add(item.id)
    percent = round(100 * covered / area) if area else 0
    return _Split(frozenset(excluded), left, shared, slab_left, percent)


def _settled(items: Sequence[b3d.BuiltFloor], found: Mapping[int, Places]) -> dict[int, Places]:
    """Часть стоит на одном месте здания, поэтому уменьшает один общий план.

    Одинаковые секции подходят части обе. Нашлась часть на планах разных секций (или хотя бы на
    одном из них - только по стенам) - какой из них её, не доказано, и не уменьшается ни один.
    Общий план одного места, начерченный дважды, часть заменяет в обоих экземплярах.
    """
    result = dict(found)
    for i in {part for places in found.values() for part in places.regions}:
        on = [index for index, places in found.items() if i in places.regions]
        if len(on) < 2 or not (
            any(i in found[index].by_walls for index in on)
            or any(_other_place(items[a], items[b]) for a in on for b in on if a < b)
        ):
            continue
        for index in on:
            places = result[index]
            result[index] = Places(
                {j: region for j, region in places.regions.items() if j != i},
                tuple(sorted({*places.unproven, i})) if is_part(items[i]) else places.unproven,
                tuple(j for j in places.by_walls if j != i),
            )
    return result


def find_overviews(
    items: Sequence[b3d.BuiltFloor],
    aligned: Sequence[CadBuilding3dFloorRead],
    superseded: Mapping[int, int],
) -> dict[int, Overview]:
    """Общие планы этажей и что из них уже стоит на листах-частях.

    `superseded` - дубли, снятые сравнением листа с листом (`find_superseded`). Часть, снятая как
    дубль этого же общего плана, возвращается вместо него, когда общий план её участок отдаёт
    целиком; иначе она остаётся снятой, а её участок считается по общему плану.
    """
    planned = [i for i, item in enumerate(items) if item.plan is not None]
    if not any(is_part(items[i]) for i in planned):
        return {}
    placed: dict[int, Places] = {}
    for index in planned:
        item = items[index]
        plan = item.plan
        if plan is None or plan.part or index in superseded:
            continue
        near = [
            i
            for i in planned
            if i != index
            and (i not in superseded or superseded[i] == index)
            and _candidate(item, items[i])
        ]
        if not any(is_part(items[i]) for i in near):
            continue
        placed[index] = place_parts(items, aligned, index, near, superseded)
    result: dict[int, Overview] = {}
    for index, found in _settled(items, placed).items():
        plan = items[index].plan
        if plan is None:
            continue
        regions = found.regions
        unproven = tuple(i for i in found.unproven if i not in superseded)
        if plan.forced:
            counted = tuple(i for i in regions if i not in superseded)
            if counted or unproven:
                walls = tuple(i for i in found.by_walls if i in counted)
                result[index] = Overview(counted, unproven, forced=True, by_walls=walls)
            continue
        while True:
            split = _compare(plan, regions)
            # Снятый дубль нельзя вернуть, пока на его участке остаётся конструкция общего плана.
            entangled = [
                i
                for i in regions
                if i in superseded and any(parts.stands_on(one, regions[i]) for one in split.shared)
            ]
            if not entangled:
                break
            for i in entangled:
                del regions[i]
        if split.excluded or split.slab_left or unproven:
            count = sum(1 for one in plan.footprints if one.kind != "opening")
            result[index] = Overview(
                tuple(regions),
                unproven,
                split.excluded,
                removed=count - len(split.left),
                left=len(split.left),
                shared=len(split.shared),
                slab_left=split.slab_left,
                slab_covered=split.slab_covered,
                by_walls=tuple(i for i in found.by_walls if i in regions),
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
    elif overview.excluded or overview.slab_left:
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
        if overview.slab_left:
            text += (
                f" Плита общего плана учтена частью: {overview.slab_covered} % площади стоит на "
                "планах частей."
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
