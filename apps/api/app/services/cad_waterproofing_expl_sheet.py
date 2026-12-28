"""Строки экспликации без подписи на плане в ведомости листа: какие закрыты, какие ждут (ADR-0072).

Незакрытая мокрая строка делает лист неполным, как марка без контура. Без базы и хранилища.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Final

from app.contracts.cad_waterproofing import (
    CadWetExplRead,
    CadWetRoomRead,
    CadWetUnplacedRead,
    WallsExplRow,
)
from app.models import CadWetRoomDecision
from app.services import cad_waterproofing_rooms as rooms_service
from app.services.cad_waterproofing_expl import ExplPlace, WetExplRow, closed_expl
from app.services.cad_waterproofing_marks import WetMark
from app.services.cad_waterproofing_rooms import WetRoom

MM2_PER_M2: Final = 1_000_000.0


def _area(area_mm2: float | None) -> float | None:
    return None if area_mm2 is None else area_mm2 / MM2_PER_M2


def _held(
    everything: Sequence[WetRoom], marks: Sequence[WetMark], reads: Mapping[str, CadWetRoomRead]
) -> list[WetExplRow]:
    """Строки, которые движок уже отдал помещениям и маркам этого вида."""
    result = [
        WetExplRow(
            room.id,
            WallsExplRow(mark=room.mark, name=room.name, expl_area_m2=room.expl_area_m2),
            reads[room.id].room_class,
            None,
            room.whole_kitchen,
        )
        for room in everything
        if room.kind == "room" and room.expl_area_m2 is not None
    ]
    for mark in marks:
        source = mark.source
        if source.expl_area_m2 is not None:
            row = WallsExplRow(mark=source.mark, name=source.name, expl_area_m2=source.expl_area_m2)
            result.append(WetExplRow(mark.id, row, mark.room_class, None, mark.whole_kitchen))
    return result


def _own(
    everything: Sequence[WetRoom],
    reads: Mapping[str, CadWetRoomRead],
    links: Mapping[str, WetMark | None],
    unplaced: Sequence[CadWetUnplacedRead],
    held: Sequence[WetExplRow],
) -> list[ExplPlace]:
    """Решённые помещения вида, за которыми своей строки экспликации ещё нет.

    Помещение со своей строкой, контур вместо него и контур марки того же номера потерянную строку
    не закрывают: иначе второй санузел с тем же номером пропал бы молча.
    """
    faces = [room for room in everything if room.kind == "room" and room.expl_area_m2 is not None]
    numbers = {row.source.mark.strip() for row in held if row.whole_kitchen}
    result: list[ExplPlace] = []
    for room in everything:
        read, number = reads[room.id], room.mark.strip()
        if room.kind == "manual":
            taken = (
                links.get(room.id) is not None
                or any(m.covered_by == room.id and m.mark.strip() == number for m in unplaced)
                or any(
                    face.mark.strip() == number and rooms_service.same_place(room, face)
                    for face in faces
                )
            )
        elif read.decision is None:
            continue
        else:
            # Зона подписанной кухни закрывает её, а не вторую кухню с тем же номером.
            taken = number in numbers if room.kind == "kitchen_zone" else room in faces
        if not taken:
            result.append(
                ExplPlace(
                    room.mark, read.room_class, _area(room.area_mm2), read.decision == "excluded"
                )
            )
    return result


def read_expl(
    rows: Sequence[WetExplRow],
    *,
    everything: Sequence[WetRoom],
    marks: Sequence[WetMark],
    reads: Mapping[str, CadWetRoomRead],
    links: Mapping[str, WetMark | None],
    unplaced: Sequence[CadWetUnplacedRead],
    skipped: Mapping[str, CadWetRoomDecision],
    other_views: Sequence[CadWetRoomDecision],
) -> list[CadWetExplRead]:
    """`skipped` - «не считать» по id строки; `other_views` - решённое на других видах страницы."""
    if not rows:
        return []
    held = _held(everything, marks, reads)
    closed = closed_expl(
        # Снятая строка контура не ждёт: он достаётся следующей с тем же номером.
        [row for row in rows if row.id not in skipped],
        own=_own(everything, reads, links, unplaced, held),
        held=held,
        other_views=[
            ExplPlace(
                row.mark,
                rooms_service.decided_class(row),
                _area(row.area_mm2),
                row.decision == "excluded",
            )
            for row in other_views
        ],
    )
    return [
        CadWetExplRead(
            id=row.id,
            mark=row.source.mark,
            name=row.source.name,
            section_title=row.source.section_title,
            expl_area_m2=row.source.expl_area_m2,
            room_class=row.room_class,
            owner=row.owner,
            whole_kitchen=row.whole_kitchen,
            covered=row.id in closed,
            decision="excluded" if row.id in skipped else None,
            # Спорное в итог не идёт: обводить его не требуют, как и марку.
            unresolved=(
                row.room_class != "disputed" and row.id not in closed and row.id not in skipped
            ),
        )
        for row in rows
    ]
