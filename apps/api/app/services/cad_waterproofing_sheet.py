"""Ведомость мокрых помещений вида листа: величины, суммы и предупреждения (ADR-0072).

Величина помещения = пол + длина завода x высота завода из состава; на число слоёв не умножается.
В «принято» входит только принятое человеком помещение с подходящим составом. Спорное, не
проверенное, без состава и с неизвестным видом - отдельными суммами. Не посчитано - `null`, не ноль.
Суммы - на один этаж: на типовые этажи умножает сборка проекта. Без базы и хранилища.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from app.contracts.cad_waterproofing import (
    CadWaterproofingTemplateRead,
    CadWetPreviousRead,
    CadWetRoomRead,
    CadWetSheetRead,
    CadWetSumRead,
    CadWetTotalsRead,
    CadWetUnplacedRead,
    CadWetWarningRead,
    RoomClass,
    RoomOwner,
    WallsRooms,
    WetDecision,
    WetWarningCode,
)
from app.models import CadWetRoomDecision
from app.services import cad_waterproofing_rooms as rooms_service
from app.services.cad_finishes import FinishFrame
from app.services.cad_roof_geometry import point_in_area
from app.services.cad_waterproofing_expl import engine_expl
from app.services.cad_waterproofing_expl_sheet import read_expl
from app.services.cad_waterproofing_marks import WetMark, engine_marks, linked_mark
from app.services.cad_waterproofing_rooms import WetRoom
from app.services.cad_waterproofing_views import taken_on_other_views

MM2_PER_M2: Final = 1_000_000.0
MM_PER_M: Final = 1000.0
COUNTED_CLASSES: Final[frozenset[RoomClass]] = frozenset(
    {"bathroom", "laundry", "cleaning", "washing", "kitchen"}
)
MESSAGE_NOT_COMPUTED: Final = "Помещения не посчитаны: пересчитайте конструкции листа"
MESSAGE_FLOOR_WITHOUT_ROOMS: Final = (
    "По заголовку лист - план этажа, но марки помещений на нём не найдены: помещения не посчитаны"
)


@dataclass(frozen=True, slots=True)
class WetSheetKey:
    """Вид листа, к которому привязаны решения: не зависит от задания прогона."""

    project_id: uuid.UUID
    revision_id: uuid.UUID
    page_index: int
    view: int


def template_fits(
    template: CadWaterproofingTemplateRead, room_class: RoomClass, owner: RoomOwner | None
) -> bool:
    """Состав назначен этому классу и владельцу: от них зависит основание."""
    return (
        template.scope == "rooms"
        and room_class in template.room_classes
        and owner in template.owners
    )


def _m2(area_mm2: float) -> float:
    return area_mm2 / MM2_PER_M2


def _m(length_mm: float | None) -> float | None:
    return None if length_mm is None else length_mm / MM_PER_M


def _previous(row: CadWetRoomDecision) -> CadWetPreviousRead | None:
    if row.area_mm2 is None:
        return None
    return CadWetPreviousRead(
        decision="excluded" if row.decision == "excluded" else "accepted",
        area_m2=_m2(row.area_mm2),
        upstand_length_m=_m(row.upstand_length_mm),
        room_class=rooms_service.decided_class(row),
        owner=rooms_service.decided_owner(row),
        template_id=row.template_id,
        reasons=row.reasons,
    )


def _decision(row: CadWetRoomDecision | None) -> WetDecision | None:
    if row is None:
        return None
    return "excluded" if row.decision == "excluded" else "accepted"


def _room_read(
    room: WetRoom,
    rows: Sequence[CadWetRoomDecision],
    templates: Sequence[CadWaterproofingTemplateRead],
    linked: WetMark | None,
) -> CadWetRoomRead:
    outdated = len(rows) == 1 and rooms_service.is_outdated(rows[0], room)
    row = rows[0] if len(rows) == 1 and not outdated else None
    room_class = room.auto_class if row is None else rooms_service.decided_class(row)
    owner = room.auto_owner if row is None else rooms_service.decided_owner(row)
    fitting = [item for item in templates if template_fits(item, room_class, owner)]
    # Состав, который решению больше не подходит, не даёт ни величины, ни основания.
    template = None if row is None else next((t for t in fitting if t.id == row.template_id), None)
    upstand = (
        None
        if template is None or template.upstand_mm is None or room.upstand_length_mm is None
        else room.upstand_length_mm * template.upstand_mm / MM2_PER_M2
    )
    floor = None if room.area_mm2 is None else _m2(room.area_mm2)
    return CadWetRoomRead(
        id=room.id,
        kind=room.kind,
        mark=room.mark,
        name=room.name,
        section_title=room.section_title,
        status=room.status,
        reasons=room.reasons,
        expl_area_m2=room.expl_area_m2,
        zone_label_m2=room.zone_label_m2,
        mark_mm=room.mark_mm,
        shell=room.shell,
        holes=room.holes,
        openings=room.openings,
        open_edges=room.open_edges,
        wall_ids=room.wall_ids,
        area_m2=floor,
        perimeter_m=_m(room.perimeter_mm),
        upstand_length_m=_m(room.upstand_length_mm),
        auto_class=room.auto_class,
        auto_owner=room.auto_owner,
        room_class=room_class,
        owner=owner,
        decision=_decision(row),
        conflict=len(rows) > 1,
        overlaps_with=[],
        overlaps_views=[],
        linked_mark_id=None if linked is None else linked.id,
        previous=_previous(rows[0]) if outdated else None,
        template_id=None if template is None else template.id,
        template_name=None if template is None else template.name,
        basis=None if template is None else template.basis,
        suggested_template_id=fitting[0].id if len(fitting) == 1 else None,
        upstand_mm=None if template is None else template.upstand_mm,
        upstand_m2=upstand,
        total_m2=None if floor is None or upstand is None else floor + upstand,
        counted=False,
    )


# --------------------------------------------------------------------------- суммы


def _sum(rows: Sequence[CadWetRoomRead]) -> CadWetSumRead:
    floor = sum((row.area_m2 or 0.0 for row in rows), 0.0)
    parts = [row.upstand_m2 for row in rows if row.upstand_m2 is not None]
    upstand = sum(parts, 0.0) if len(parts) == len(rows) else None
    return CadWetSumRead(
        rooms=len(rows),
        floor_m2=floor,
        upstand_m2=upstand,
        total_m2=None if upstand is None else floor + upstand,
    )


@dataclass(frozen=True, slots=True)
class _Groups:
    """Каждое помещение с величинами - ровно в одной группе; конфликты - ни в одной."""

    accepted: list[CadWetRoomRead]
    no_template: list[CadWetRoomRead]
    unreviewed: list[CadWetRoomRead]
    disputed: list[CadWetRoomRead]
    unknown: list[CadWetRoomRead]
    excluded: list[CadWetRoomRead]


def _group(rows: Sequence[CadWetRoomRead]) -> _Groups:
    groups = _Groups([], [], [], [], [], [])
    for row in rows:
        if row.conflict or row.area_m2 is None:
            continue
        if row.decision == "excluded":
            groups.excluded.append(row)
        elif row.room_class == "disputed":
            groups.disputed.append(row)
        elif row.room_class == "unknown":
            groups.unknown.append(row)
        elif row.room_class not in COUNTED_CLASSES:
            continue
        elif row.decision is None:
            groups.unreviewed.append(row)
        elif row.total_m2 is None:
            groups.no_template.append(row)
        else:
            row.counted = True
            groups.accepted.append(row)
    return groups


def _totals(groups: _Groups, *, computed: bool, has_manual: bool) -> CadWetTotalsRead:
    """Блока нет - известны только ручные помещения; нет и их - «не посчитано».

    Спорных среди ручных нет - спорное без блока не посчитано: ноль означал бы, что цехов нет.
    """

    def human(rows: Sequence[CadWetRoomRead]) -> CadWetSumRead | None:
        return _sum(rows) if computed or has_manual else None

    def engine(rows: Sequence[CadWetRoomRead]) -> CadWetSumRead | None:
        return _sum(rows) if computed else None

    accepted = groups.accepted
    return CadWetTotalsRead(
        accepted=human(accepted),
        requirement=human([row for row in accepted if row.basis == "requirement"]),
        assumption=human([row for row in accepted if row.basis == "assumption"]),
        owner=human([row for row in accepted if row.basis == "owner"]),
        no_template=human(groups.no_template),
        disputed=human(groups.disputed) if computed or groups.disputed else None,
        unreviewed=engine(groups.unreviewed),
        unknown=engine(groups.unknown),
        excluded=engine(groups.excluded),
    )


# --------------------------------------------------------------------------- ведомость


def _without_zone(rooms: Sequence[WetRoom], rows: dict[str, CadWetRoomRead]) -> set[str]:
    """Кухни целиком, внутри которых нет ни найденной, ни обведённой кухонной зоны.

    Исключённая зона не в счёт: ложную сняли, а настоящую ещё не обвели.
    """
    zones = [
        room
        for room in rooms
        if room.kind != "room"
        and room.shell
        and rows[room.id].room_class == "kitchen"
        and rows[room.id].decision != "excluded"
    ]
    return {
        room.id
        for room in rooms
        if room.whole_kitchen
        and rows[room.id].decision is None
        and not any(rooms_service.same_place(room, zone) for zone in zones)
    }


def _covering(
    mark: WetMark,
    zones: Sequence[WetRoom],
    links: Mapping[str, WetMark | None],
    rows: Mapping[str, CadWetRoomRead],
) -> str | None:
    """Контур, который закрывает марку: привязанный к ней, иначе накрывший её точку.

    Кухню целиком закрывает только кухонная зона: чужой контур на её марке зоны не заменяет.
    """
    fitting = [
        zone
        for zone in zones
        if zone.shell and (not mark.whole_kitchen or rows[zone.id].room_class == "kitchen")
    ]
    bound = [zone for zone in fitting if (link := links.get(zone.id)) and link.id == mark.id]
    under = [z for z in fitting if point_in_area(mark.source.mark_mm, z.shell, z.holes)]
    return next((zone.id for zone in [*bound, *under]), None)


def _found_zone(
    mark: WetMark,
    marks: Sequence[WetMark],
    everything: Sequence[WetRoom],
    rows: Mapping[str, CadWetRoomRead],
) -> str | None:
    """Кухонная зона движка с маркой этой кухни: сама кухня без грани, но в счёт идёт зона.

    Номер на листе не один - какой из кухонь зона, неизвестно. Исключённая зона марку не закрывает.
    """
    if not mark.whole_kitchen:
        return None
    own = (mark.source.mark, mark.source.section_title)
    if not own[0] or sum((m.source.mark, m.source.section_title) == own for m in marks) > 1:
        return None
    zones = [
        room.id
        for room in everything
        if room.kind == "kitchen_zone"
        and (room.mark, room.section_title) == own
        and rows[room.id].decision != "excluded"
        and rows[room.id].room_class == "kitchen"
    ]
    return zones[0] if len(zones) == 1 else None


def _unplaced(
    marks: Sequence[WetMark],
    everything: Sequence[WetRoom],
    links: Mapping[str, WetMark | None],
    rows: Mapping[str, CadWetRoomRead],
    skipped: Collection[str],
) -> list[CadWetUnplacedRead]:
    result: list[CadWetUnplacedRead] = []
    drawn = [room for room in everything if room.kind == "manual"]
    for mark in marks:
        source = mark.source
        covered = _covering(mark, drawn, links, rows) or _found_zone(mark, marks, everything, rows)
        matters = (
            mark.whole_kitchen or mark.room_class in COUNTED_CLASSES or mark.room_class == "unknown"
        )
        result.append(
            CadWetUnplacedRead(
                id=mark.id,
                mark=source.mark,
                name=source.name,
                section_title=source.section_title,
                expl_area_m2=source.expl_area_m2,
                mark_mm=source.mark_mm,
                reason=source.reason,
                room_class=mark.room_class,
                owner=mark.owner,
                whole_kitchen=mark.whole_kitchen,
                covered_by=covered,
                decision="excluded" if mark.id in skipped else None,
                unresolved=matters and covered is None and mark.id not in skipped,
            )
        )
    return result


def build_wet_sheet(
    *,
    key: WetSheetKey,
    rooms: WallsRooms | None,
    frame: FinishFrame | None,
    decisions: Sequence[CadWetRoomDecision],
    templates: Sequence[CadWaterproofingTemplateRead],
    walls_sha256: str,
    other_views: Sequence[CadWetRoomDecision] = (),
    floor_plan: bool = False,
) -> CadWetSheetRead:
    """`other_views` - решения по помещениям на других видах страницы, принятые и исключённые;
    `floor_plan` - вид листа по заголовку."""
    computed = rooms_service.is_computed(rooms)
    manual = [rooms_service.manual_room(row, frame) for row in decisions if row.source == "manual"]
    everything = [*rooms_service.engine_rooms(rooms), *manual]
    marks = engine_marks(rooms)
    expl = engine_expl(rooms)
    match = rooms_service.match_decisions(everything, marks, expl, frame, decisions)
    links = {
        rooms_service.manual_id(row.id): linked_mark(row, marks, frame)
        for row in decisions
        if row.source == "manual"
    }
    rows = {
        room.id: _room_read(room, match.by_room.get(room.id, []), templates, links.get(room.id))
        for room in everything
    }

    # Одно место, принятое дважды, не складывается: ни одна из величин в итог не идёт.
    taken = [room for room in everything if rows[room.id].decision == "accepted"]
    shared = rooms_service.overlaps(taken)
    for room_id, others in shared.items():
        rows[room_id].conflict = True
        rows[room_id].overlaps_with = others
    away = [row for row in other_views if row.decision == "accepted"]
    for room_id, views in taken_on_other_views(taken, frame, away).items():
        rows[room_id].conflict = True
        rows[room_id].overlaps_views = views

    no_zone = _without_zone(everything, rows)
    shown = [
        row
        for row in rows.values()
        if row.room_class != "other" or row.id in no_zone or match.by_room.get(row.id)
    ]
    # Решения есть, а кадра нет: какие помещения приняты, неизвестно.
    frame_missing = frame is None and bool(decisions)
    resolved = computed and not frame_missing
    groups = _group(shown)
    unplaced = _unplaced(marks, everything, links, rows, match.by_mark)
    unsigned = read_expl(
        expl,
        everything=everything,
        marks=marks,
        reads=rows,
        links=links,
        unplaced=unplaced,
        skipped=match.by_expl,
        other_views=other_views,
    )
    # Блок не построен или нет кадра - потерянные решения от живых не отличить.
    settled = rooms_service.is_settled(rooms, floor_plan=floor_plan)
    known = frame is not None and settled
    lost = len(match.lost) if known else 0
    template_ids = {row.id: row.template_id for row in decisions}
    mismatch = [
        row.id
        for row in groups.no_template
        if any(template_ids[item.id] is not None for item in match.by_room[row.id])
    ]
    warnings: list[CadWetWarningRead] = []

    def warn(code: WetWarningCode, room_ids: Sequence[str] = (), *, when: bool = False) -> None:
        if room_ids or when:
            warnings.append(CadWetWarningRead(code=code, room_ids=list(room_ids)))

    def ids(selected: Sequence[CadWetRoomRead]) -> list[str]:
        return [row.id for row in selected]

    warn("rooms_not_computed", when=not settled)
    warn("engine_skipped", when=rooms is not None and bool(rooms.steps_skipped))
    warn("frame_missing", when=frame_missing)
    warn("decision_lost", when=lost > 0)
    warn("decision_conflict", [key_ for key_, found in match.by_room.items() if len(found) > 1])
    warn("rooms_overlap", [r.id for r in shown if r.overlaps_with or r.overlaps_views])
    warn("decision_outdated", ids([row for row in shown if row.previous is not None]))
    warn("unreviewed", ids(groups.unreviewed))
    warn("class_unknown", ids(groups.unknown))
    warn("no_template", [row.id for row in groups.no_template if row.id not in mismatch])
    warn("template_mismatch", mismatch)
    warn("marks_unplaced", when=any(m.unresolved and not m.whole_kitchen for m in unplaced))
    warn("expl_unplaced", when=any(r.unresolved and not r.whole_kitchen for r in unsigned))
    kitchens = [mark.id for mark in unplaced if mark.unresolved and mark.whole_kitchen]
    kitchens += [row.id for row in unsigned if row.unresolved and row.whole_kitchen]
    warn("kitchen_zone_missing", [row.id for row in shown if row.id in no_zone] + kitchens)
    warn(
        "upstand_undefined",
        ids([row for row in shown if row.area_m2 is not None and row.upstand_length_m is None]),
    )
    # Кухня без грани видна: её кухонную зону надо обвести. Снятая марка видна, чтобы её вернуть.
    listed = [
        mark
        for mark in unplaced
        if mark.room_class != "other" or mark.whole_kitchen or mark.decision is not None
    ]
    has_manual = any(room.shell for room in manual)
    message = None if rooms is None else rooms.message or None
    if not settled and rooms is not None and rooms.status == "not_floor":
        message = MESSAGE_FLOOR_WITHOUT_ROOMS
    elif message is None and not settled:
        message = MESSAGE_NOT_COMPUTED
    return CadWetSheetRead(
        revision_id=key.revision_id,
        page_index=key.page_index,
        view=key.view,
        walls_sha256=walls_sha256,
        status=None if rooms is None else rooms.status,
        message=message,
        marks_total=rooms.marks_total if rooms is not None and computed else None,
        rooms=shown,
        other_rooms=len(rows) - len(shown),
        unplaced=listed,
        other_unplaced=len(unplaced) - len(listed),
        expl_unplaced=unsigned,
        expl_absent_rows=(rooms.expl_absent_rows or 0) if rooms is not None else 0,
        totals=_totals(groups, computed=resolved, has_manual=has_manual and not frame_missing),
        lost_decisions=lost,
        incomplete=bool(warnings),
        warnings=warnings,
    )
