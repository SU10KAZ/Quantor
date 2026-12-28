"""Помещения экспликации без подписи на плане: что ещё искать и чем строка закрыта (ADR-0072).

Места на листе у такой строки нет: её узнают по номеру, виду и названию. Номера повторяются,
поэтому один контур и одно «не считать» закрывают одну строку; какую из одинаковых - по площади
экспликации. В величины эта площадь не идёт. Без базы и хранилища.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Final

from app.contracts.cad_waterproofing import RoomClass, RoomOwner, WallsExplRow, WallsRooms
from app.models import CadWetRoomDecision
from app.services.cad_wet_rooms import classify, guess_owner, section_names

EXPL_PREFIX: Final = "expl-"
EXPL_SOURCE: Final = "explication"
TEXT_MAX: Final = 200


@dataclass(frozen=True, slots=True)
class WetExplRow:
    id: str
    source: WallsExplRow
    room_class: RoomClass
    owner: RoomOwner | None
    # Кухня целиком: в счёт идёт не она, а её кухонная зона.
    whole_kitchen: bool


@dataclass(frozen=True, slots=True)
class ExplPlace:
    """Чем помещение похоже на строку экспликации: номер, вид и площадь пола (м²)."""

    mark: str
    room_class: RoomClass
    area_m2: float | None
    excluded: bool = False


def engine_expl(rooms: WallsRooms | None) -> list[WetExplRow]:
    """Мокрые и нераспознанные строки; id - по полному списку движка."""
    if rooms is None or rooms.status not in ("ok", "partial"):
        return []
    names = section_names(rooms)
    for row in rooms.expl_unplaced:
        names.setdefault(row.section_title, []).append(row.name)
    result: list[WetExplRow] = []
    for number, row in enumerate(rooms.expl_unplaced, start=1):
        guess = classify(row.name)
        if guess.room_class == "other" and not guess.whole_kitchen:
            continue
        owner = guess_owner(row.name, row.section_title, names[row.section_title])
        result.append(
            WetExplRow(
                f"{EXPL_PREFIX}{number:03d}", row, guess.room_class, owner, guess.whole_kitchen
            )
        )
    return result


def _pairs[A, B](
    left: Sequence[A],
    right: Sequence[B],
    fits: Callable[[A, B], bool],
    areas: Callable[[A, B], tuple[float | None, float | None]],
) -> dict[int, int]:
    """Пары один к одному (номера в списках): сначала самые близкие по площади."""

    def gap(first: A, second: B) -> float:
        one, two = areas(first, second)
        return math.inf if one is None or two is None else abs(one - two)

    options = sorted(
        (gap(first, second), i, j)
        for i, first in enumerate(left)
        for j, second in enumerate(right)
        if fits(first, second)
    )
    result: dict[int, int] = {}
    for _gap, i, j in options:
        if i not in result and j not in result.values():
            result[i] = j
    return result


def match_expl(
    rows: Sequence[WetExplRow], decisions: Sequence[CadWetRoomDecision]
) -> tuple[dict[str, CadWetRoomDecision], list[CadWetRoomDecision]]:
    """«Не считать» по строкам (id - решение) и решения, чьих строк больше нет."""

    def same(decision: CadWetRoomDecision, row: WetExplRow) -> bool:
        return (decision.mark, decision.name, decision.auto_class) == (
            row.source.mark[:TEXT_MAX],
            row.source.name[:TEXT_MAX],
            row.room_class,
        )

    found = _pairs(
        decisions, rows, same, lambda one, two: (one.expl_area_m2, two.source.expl_area_m2)
    )
    lost = [decision for index, decision in enumerate(decisions) if index not in found]
    return {rows[j].id: decisions[i] for i, j in found.items()}, lost


def _closes(place: ExplPlace, row: WetExplRow) -> bool:
    """Тот же номер и вид. Вид строки не распознан - довольно номера: вид назвал человек."""
    number = row.source.mark.strip()
    if not number or place.mark.strip() != number:
        return False
    if row.whole_kitchen:
        # Ложную зону сняли, а настоящую ещё не обвели.
        return place.room_class == "kitchen" and not place.excluded
    return row.room_class in ("unknown", place.room_class)


def closed_expl(
    rows: Sequence[WetExplRow],
    *,
    own: Sequence[ExplPlace],
    held: Sequence[WetExplRow],
    other_views: Sequence[ExplPlace],
) -> set[str]:
    """Id закрытых строк.

    `own` - помещения вида, за которыми ещё нет своей строки экспликации; `other_views` - решённые
    на других видах страницы. Там может быть и то же помещение, что уже подписано здесь, - его
    строки в `held`: при равной близости по площади помещение считается ими, а не потерянной.
    """

    def area(place: ExplPlace, row: WetExplRow) -> tuple[float | None, float | None]:
        return place.area_m2, row.source.expl_area_m2

    closed = {rows[j].id for j in _pairs(own, rows, _closes, area).values()}
    targets = [*held, *(row for row in rows if row.id not in closed)]
    found = _pairs(other_views, targets, _closes, area)
    return closed | {targets[j].id for j in found.values() if j >= len(held)}
