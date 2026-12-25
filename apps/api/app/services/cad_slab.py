"""Плита перекрытия как конструкция листа: вход расчёта из walls.json и решений по отверстиям.

Модуль только читает `WallsFloorExtras` и ключи отверстий из `cad_floor3d`; величины считает
`cad_constructions.compute_sheet`. Отверстие включено, если решения человека нет или оно
`enabled=true` (то же правило, что в 3D-виде этажа, ADR-0039).

У листа из двух корпусов плита состоит из нескольких частей (cad_walls v1.27): по конструкции на
часть, площадь каждой - своя; итог по листу - сумма частей.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

from pydantic import BaseModel, ConfigDict

from app.contracts.cad_constructions import CadConstructionProps
from app.contracts.cad_floor3d import WallsFloorExtras
from app.services.cad_constructions import SLAB_ID, SlabInput, slab_ids, slab_main_index
from app.services.cad_facade_windows import point_in_ring
from app.services.cad_floor3d import hole_keys, ring_centroid

Ring = list[list[float]]
Hole = tuple[Ring, float]

# Допуски «тот же контур» после пересчёта: дрожание вершин, не новая геометрия.
OUTLINE_SHIFT_MM: Final = 50.0
OUTLINE_AREA_SHARE: Final = 0.001


class SlabOutline(BaseModel):
    """Отпечаток части плиты: габарит, центроид, площадь брутто и отверстия файла, мм.

    Отверстия - все из файла, без решений человека: его собственное «не отверстие» принятие не
    снимает, а пропавшее или новое отверстие меняет принятую площадь.
    """

    model_config = ConfigDict(extra="ignore")

    bbox: tuple[float, float, float, float]
    centroid: tuple[float, float]
    area_mm2: float
    hole_count: int
    hole_area_mm2: float

    def same_as(self, other: SlabOutline) -> bool:
        ours, theirs = (*self.bbox, *self.centroid), (*other.bbox, *other.centroid)
        area_tolerance = OUTLINE_AREA_SHARE * self.area_mm2
        return (
            all(abs(a - b) <= OUTLINE_SHIFT_MM for a, b in zip(ours, theirs, strict=True))
            and abs(self.area_mm2 - other.area_mm2) <= area_tolerance
            and self.hole_count == other.hole_count
            and abs(self.hole_area_mm2 - other.hole_area_mm2) <= area_tolerance
        )


def slab_outlines(extras: WallsFloorExtras) -> dict[str, SlabOutline]:
    """Отпечатки частей плиты текущего файла по адресам `slab`, `slab-N`."""
    return {
        item.id: SlabOutline(
            bbox=(
                min(p[0] for p in item.shell),
                min(p[1] for p in item.shell),
                max(p[0] for p in item.shell),
                max(p[1] for p in item.shell),
            ),
            centroid=ring_centroid(item.shell),
            area_mm2=item.area_mm2,
            hole_count=len(item.holes),
            hole_area_mm2=sum(area for _shell, area in item.holes),
        )
        for item in slab_inputs(extras, {})
        if item.shell
    }


def drop_stale_acceptance(
    props: Mapping[str, tuple[CadConstructionProps, bool]],
    accepted_outlines: Mapping[str, SlabOutline | None],
    current: Mapping[str, SlabOutline],
) -> tuple[dict[str, tuple[CadConstructionProps, bool]], list[str]]:
    """Снимает «принято» у частей плиты, чей контур не тот, что принимал человек.

    `accepted_outlines` - контуры при принятии; `None` - контур не сохранён, сверить не с чем.
    Возвращает параметры и адреса, у которых принятие устарело. Параметры (толщина) остаются.
    """
    checked = dict(props)
    stale: list[str] = []
    for key, outline in current.items():
        entry = checked.get(key)
        if entry is None or not entry[1]:
            continue
        before = accepted_outlines.get(key)
        if before is None or not before.same_as(outline):
            checked[key] = (entry[0], False)
            stale.append(key)
    return checked, stale


def slab_inputs(extras: WallsFloorExtras, decisions: Mapping[str, bool]) -> list[SlabInput]:
    """Части плиты листа с включёнными отверстиями; в файле нет плиты (старый файл) — пусто.

    Идентификатор плиты в разборе не читается (`id` из walls.json игнорируется): адрес основной
    (самой большой) части в параметрах конструкций всегда `slab`, остальных - `slab-N` по позиции
    части в `parts`. Основная часть идёт первой. Отверстие относится к части, внутри которой его
    центроид; не попало ни в одну - к основной. Файл без `parts` - одна плита на весь контур.
    """
    slab = extras.slab
    if slab is None:
        return []
    keys = hole_keys(extras)
    holes: list[Hole] = [
        (hole.shell, hole.area_mm2)
        for key, hole in zip(keys, extras.slab_holes, strict=True)
        if decisions.get(key) is not False
    ]
    if len(slab.parts) <= 1:
        return [SlabInput(id=SLAB_ID, shell=slab.shell, area_mm2=slab.area_mm2, holes=holes)]
    ids = slab_ids(slab)
    main = slab_main_index(slab)
    by_part: list[list[Hole]] = [[] for _ in slab.parts]
    for hole in holes:
        cx, cy = ring_centroid(hole[0])
        owner = next(
            (i for i, part in enumerate(slab.parts) if point_in_ring(cx, cy, part.shell)), main
        )
        by_part[owner].append(hole)
    order = [main, *(i for i in range(len(slab.parts)) if i != main)]
    return [
        SlabInput(
            id=ids[i],
            shell=slab.parts[i].shell,
            area_mm2=slab.parts[i].area_mm2,
            holes=by_part[i],
        )
        for i in order
    ]
