"""Марки помещений без замкнутой грани: «не считать» и связь с ручным контуром (ADR-0072).

Номера в пределах листа повторяются (образец в условных обозначениях носит номер настоящего
помещения), поэтому решение помнит точку марки, а не её id или текст. Без базы и хранилища.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from app.contracts.cad_waterproofing import (
    RoomClass,
    RoomOwner,
    WallsRooms,
    WallsUnplacedMark,
)
from app.models import CadWetRoomDecision
from app.services.cad_finishes import FinishFrame
from app.services.cad_roof_geometry import Point, norm_to_mm
from app.services.cad_wet_rooms import classify, guess_owner, section_names
from app.services.geometry.transform import NormalizedPoint

MARK_PREFIX: Final = "mark-"
# Текст PDF от прогона не меняется: запас только на округление и иной выбор точки подписи.
MARK_TOLERANCE_MM: Final = 300.0
TEXT_MAX: Final = 200


@dataclass(frozen=True, slots=True)
class WetMark:
    id: str
    source: WallsUnplacedMark
    room_class: RoomClass
    owner: RoomOwner | None
    # Кухня целиком: в счёт идёт не она, а её кухонная зона.
    whole_kitchen: bool


def engine_marks(rooms: WallsRooms | None) -> list[WetMark]:
    if rooms is None or rooms.status not in ("ok", "partial"):
        return []
    names = section_names(rooms)
    result: list[WetMark] = []
    for number, mark in enumerate(rooms.marks_unplaced, start=1):
        guess = classify(mark.name)
        owner = guess_owner(mark.name, mark.section_title, names.get(mark.section_title, ()))
        result.append(
            WetMark(
                f"{MARK_PREFIX}{number:03d}", mark, guess.room_class, owner, guess.whole_kitchen
            )
        )
    return result


def _nearest(marks: Sequence[WetMark], point: Point) -> WetMark | None:
    best = min(marks, key=lambda mark: math.dist(mark.source.mark_mm, point), default=None)
    if best is None or math.dist(best.source.mark_mm, point) > MARK_TOLERANCE_MM:
        return None
    return best


def decided_point(row: CadWetRoomDecision, frame: FinishFrame) -> Point | None:
    """Место решения в мм вида; у строки экспликации без подписи на плане его нет."""
    if row.x_norm is None or row.y_norm is None:
        return None
    return norm_to_mm(NormalizedPoint(row.x_norm, row.y_norm), frame)


def skipped_mark(
    row: CadWetRoomDecision, marks: Sequence[WetMark], frame: FinishFrame
) -> WetMark | None:
    """Марка, которую сняли: на том же месте, с тем же номером и того же вида помещения."""
    same = [
        mark
        for mark in marks
        if mark.source.mark[:TEXT_MAX] == row.mark and mark.room_class == row.auto_class
    ]
    point = decided_point(row, frame)
    return None if point is None else _nearest(same, point)


def linked_mark(
    row: CadWetRoomDecision, marks: Sequence[WetMark], frame: FinishFrame | None
) -> WetMark | None:
    """Марка, к которой человек привязал контур; получила грань или исчезла - `None`."""
    if frame is None or row.linked_x_norm is None or row.linked_y_norm is None:
        return None
    return _nearest(marks, norm_to_mm(NormalizedPoint(row.linked_x_norm, row.linked_y_norm), frame))
