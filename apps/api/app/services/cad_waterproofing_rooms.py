"""Помещения вида листа и решения по ним: грани движка и ручные контуры в одном виде (ADR-0072).

Решение хранит точку внутри помещения: после нового прогона оно находит помещение своего вида,
которое накрывает точку. Без базы и хранилища.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final, Literal

from app.contracts.cad_constructions import WallsDocument
from app.contracts.cad_waterproofing import (
    CadWetManualEdge,
    MmPoint,
    RoomClass,
    RoomOwner,
    RoomStatus,
    WallsRoom,
    WallsRoomOpenEdge,
    WallsRoomOpening,
    WallsRooms,
)
from app.models import CadWetRoomDecision
from app.services import cad_waterproofing_geometry as geometry
from app.services.cad_finishes import FinishFrame
from app.services.cad_roof_geometry import Point, Ring, point_in_area
from app.services.cad_waterproofing_expl import EXPL_SOURCE, WetExplRow, match_expl
from app.services.cad_waterproofing_marks import WetMark, decided_point, skipped_mark
from app.services.cad_wet_rooms import classify, guess_owner, section_names

RoomKind = Literal["room", "kitchen_zone", "manual"]

# Разошлось с сохранённым в решении больше - помещение уже не то, которое видел человек.
AREA_TOLERANCE: Final = 0.02
LENGTH_TOLERANCE: Final = 0.02
# У большого помещения 2 % длины больше двери: пропавшая дверь должна быть заметна.
LENGTH_TOLERANCE_MAX_MM: Final = 500.0
# Пересечение больше этой доли меньшего помещения - одно и то же место.
OVERLAP_SHARE: Final = 0.02
MANUAL_PREFIX: Final = "manual-"


@dataclass(frozen=True, slots=True)
class WetRoom:
    """Помещение до решения человека. Без кадра у ручного контура величин нет."""

    id: str
    kind: RoomKind
    mark: str
    name: str
    section_title: str
    status: RoomStatus
    reasons: list[str]
    expl_area_m2: float | None
    zone_label_m2: float | None
    mark_mm: MmPoint | None
    shell: list[Point]
    holes: list[list[Point]]
    openings: list[WallsRoomOpening]
    open_edges: list[WallsRoomOpenEdge]
    wall_ids: list[str]
    area_mm2: float | None
    perimeter_mm: float | None
    upstand_length_mm: float | None
    auto_class: RoomClass
    auto_owner: RoomOwner | None
    whole_kitchen: bool = False

    @property
    def rings(self) -> list[Ring]:
        return [self.shell, *self.holes]


def manual_id(row_id: uuid.UUID) -> str:
    return f"{MANUAL_PREFIX}{row_id}"


def is_computed(rooms: WallsRooms | None) -> bool:
    return rooms is not None and rooms.status in ("ok", "partial")


def is_floor_plan(document: WallsDocument) -> bool:
    """Лист по заголовку - план этажа (не кровли и не технического уровня)."""
    title = document.heights.title
    return title is not None and title.kind == "floor"


def is_settled(rooms: WallsRooms | None, *, floor_plan: bool) -> bool:
    """Что есть на листе, известно: помещения посчитаны либо это не план этажа.

    `not_floor` у плана этажа - движок не нашёл марок: помещения не посчитаны.
    """
    if rooms is None:
        return False
    return is_computed(rooms) or (rooms.status == "not_floor" and not floor_plan)


def _engine_room(item: WallsRoom, section_rooms: Sequence[str]) -> WetRoom:
    guess = classify(item.name, item.kind)
    return WetRoom(
        id=item.id,
        kind=item.kind,
        mark=item.mark,
        name=item.name,
        section_title=item.section_title,
        status=item.status,
        reasons=item.reasons,
        expl_area_m2=item.expl_area_m2,
        zone_label_m2=item.zone_label_m2,
        mark_mm=item.mark_mm,
        shell=item.shell,
        holes=item.holes,
        openings=item.openings,
        open_edges=item.open_edges,
        wall_ids=item.wall_ids,
        area_mm2=item.area_mm2,
        perimeter_mm=item.perimeter_mm + item.holes_perimeter_mm,
        upstand_length_mm=geometry.upstand_length_mm(item),
        auto_class=guess.room_class,
        auto_owner=guess_owner(item.name, item.section_title, section_rooms),
        whole_kitchen=guess.whole_kitchen,
    )


def engine_rooms(rooms: WallsRooms | None) -> list[WetRoom]:
    """Помещения есть только у посчитанного блока."""
    if rooms is None or not is_computed(rooms):
        return []
    names = section_names(rooms)
    return [_engine_room(item, names[item.section_title]) for item in rooms.items]


def manual_room(row: CadWetRoomDecision, frame: FinishFrame | None) -> WetRoom:
    edges = [CadWetManualEdge.model_validate(edge) for edge in row.edges or []]
    measure = None if frame is None else geometry.measure_contour(row.contour or [], edges, frame)
    return WetRoom(
        id=manual_id(row.id),
        kind="manual",
        mark=row.mark,
        name=row.name,
        section_title="",
        status="ok",
        reasons=[],
        expl_area_m2=None,
        zone_label_m2=None,
        mark_mm=None,
        shell=[] if measure is None else measure.shell,
        holes=[],
        openings=[] if measure is None else measure.openings,
        open_edges=[] if measure is None else measure.open_edges,
        wall_ids=[],
        area_mm2=None if measure is None else measure.area_mm2,
        perimeter_mm=None if measure is None else measure.perimeter_mm,
        upstand_length_mm=None if measure is None else measure.upstand_length_mm,
        # Вид ручного помещения называет человек: выводить не из чего.
        auto_class=_room_class(row.auto_class),
        auto_owner=_owner(row.auto_owner),
    )


# --------------------------------------------------------------------------- значения из базы

_CLASSES: Final[dict[str, RoomClass]] = {
    "bathroom": "bathroom",
    "laundry": "laundry",
    "cleaning": "cleaning",
    "washing": "washing",
    "kitchen": "kitchen",
    "disputed": "disputed",
    "other": "other",
}
_OWNERS: Final[dict[str, RoomOwner]] = {"apartment": "apartment", "tenant": "tenant", "mop": "mop"}


def _room_class(value: str) -> RoomClass:
    return _CLASSES.get(value, "unknown")


def _owner(value: str | None) -> RoomOwner | None:
    return None if value is None else _OWNERS.get(value)


def decided_class(row: CadWetRoomDecision) -> RoomClass:
    return _room_class(row.room_class)


def decided_owner(row: CadWetRoomDecision) -> RoomOwner | None:
    return _owner(row.owner)


# --------------------------------------------------------------------------- сопоставление


def room_at(rooms: Sequence[WetRoom], kind: str, point: Point) -> WetRoom | None:
    """Помещение своего вида под точкой; несколько - меньшее."""
    found = [
        room
        for room in rooms
        if room.kind == kind and room.shell and point_in_area(point, room.shell, room.holes)
    ]
    return min(found, key=lambda room: room.area_mm2 or 0.0, default=None)


@dataclass(frozen=True, slots=True)
class DecisionMatch:
    by_room: dict[str, list[CadWetRoomDecision]]
    # Снятые марки: id марки - решения.
    by_mark: dict[str, list[CadWetRoomDecision]]
    # Снятые строки экспликации: id строки - решение.
    by_expl: dict[str, CadWetRoomDecision]
    # Решения по граням, маркам и строкам, которым на листе больше ничего не соответствует.
    lost: list[CadWetRoomDecision]


def match_decisions(
    rooms: Sequence[WetRoom],
    marks: Sequence[WetMark],
    expl: Sequence[WetExplRow],
    frame: FinishFrame | None,
    decisions: Sequence[CadWetRoomDecision],
) -> DecisionMatch:
    """Решения по граням ищутся по точке, ручные - это само помещение. Без кадра - все потеряны.

    Строке экспликации кадр не нужен: места на листе у неё нет.
    """
    by_room: dict[str, list[CadWetRoomDecision]] = {}
    by_mark: dict[str, list[CadWetRoomDecision]] = {}
    by_expl, lost = match_expl(expl, [row for row in decisions if row.source == EXPL_SOURCE])
    for row in decisions:
        if row.source == EXPL_SOURCE:
            continue
        if row.source == "manual":
            by_room[manual_id(row.id)] = [row]
            continue
        if row.source == "mark":
            mark = None if frame is None else skipped_mark(row, marks, frame)
            if mark is None:
                lost.append(row)
            else:
                by_mark.setdefault(mark.id, []).append(row)
            continue
        point = None if frame is None else decided_point(row, frame)
        room = None if point is None else room_at(rooms, row.room_kind, point)
        if room is None:
            lost.append(row)
        else:
            by_room.setdefault(room.id, []).append(row)
    return DecisionMatch(by_room, by_mark, by_expl, lost)


def doubts(room: WetRoom) -> list[str]:
    """Замечания движка к помещению; сомнение без причины - тоже замечание."""
    return sorted(set(room.reasons)) or (["check"] if room.status == "check" else [])


def is_outdated(row: CadWetRoomDecision, room: WetRoom) -> bool:
    """Помещение под точкой решения уже не то, которое видел человек."""
    if room.area_mm2 is None or row.area_mm2 is None:
        # Ручной контур без кадра: сравнить нечего, он показан как «не определено».
        return False
    if row.auto_class != room.auto_class or row.auto_owner != room.auto_owner:
        return True
    # Снятое замечание решения не отменяет, новое человек не видел.
    if set(doubts(room)) - set(row.reasons):
        return True
    if abs(room.area_mm2 - row.area_mm2) > AREA_TOLERANCE * row.area_mm2:
        return True
    seen, now = row.upstand_length_mm, room.upstand_length_mm
    if seen is None or now is None:
        return (seen is None) != (now is None)
    # Длины хранятся целыми мм.
    return abs(now - seen) > max(min(LENGTH_TOLERANCE * seen, LENGTH_TOLERANCE_MAX_MM), 1.0)


def same_place(first: WetRoom, second: WetRoom) -> bool:
    """Помещения занимают одно место: комната и её кухонная зона, грань и ручной контур."""
    if not first.area_mm2 or not second.area_mm2:
        return False
    shared = geometry.overlap_mm2(first.rings, second.rings)
    return shared > OVERLAP_SHARE * min(first.area_mm2, second.area_mm2)


def overlaps(rooms: Sequence[WetRoom]) -> dict[str, list[str]]:
    """Пары помещений на одном месте: для каждого - id остальных."""
    result: dict[str, list[str]] = {}
    for index, first in enumerate(rooms):
        for second in rooms[index + 1 :]:
            if same_place(first, second):
                result.setdefault(first.id, []).append(second.id)
                result.setdefault(second.id, []).append(first.id)
    return result
