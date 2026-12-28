"""Запись решений по мокрым помещениям: принять, исключить, снять марку, обвести (ADR-0072).

Снимают и помещение экспликации, которого на плане не нашли. Записи одного проекта идут по очереди
под своей блокировкой, хранилище читается до неё. Чтение ведомости - `cad_waterproofing`.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_constructions import WallsDocument
from app.contracts.cad_waterproofing import (
    CadWaterproofingTemplateRead,
    CadWetManualRoomWrite,
    CadWetRoomDecisionWrite,
    RoomClass,
    RoomOwner,
)
from app.errors import DomainError, ErrorCode, not_found
from app.models import CadWetRoomDecision
from app.services import (
    cad_waterproofing,
    cad_waterproofing_geometry,
    cad_waterproofing_templates,
)
from app.services import cad_waterproofing_rooms as rooms_service
from app.services import cad_waterproofing_views as views_service
from app.services.cad_finishes import FinishFrame
from app.services.cad_roof_geometry import Point, Ring, mm_to_norm, representative_point
from app.services.cad_waterproofing_expl import (
    EXPL_PREFIX,
    EXPL_SOURCE,
    WetExplRow,
    engine_expl,
)
from app.services.cad_waterproofing_marks import MARK_PREFIX, TEXT_MAX, WetMark, engine_marks
from app.services.cad_waterproofing_rooms import WetRoom
from app.services.cad_waterproofing_sheet import WetSheetKey, template_fits
from app.services.geometry.transform import NormalizedPoint

MESSAGE_NO_FRAME: Final = "Кадр листа не подтверждён: решение по помещению не сохранить"
MESSAGE_NO_FRAME_MANUAL: Final = "Кадр листа не подтверждён: площадь контура не определить"
MESSAGE_LOST_UNKNOWN: Final = "Помещения не посчитаны: потерянные решения не определить"


def _invalid(message: str) -> DomainError:
    return DomainError(ErrorCode.VALIDATION_FAILED, message)


def _label(room: WetRoom) -> str:
    return " ".join(part for part in (room.mark, room.name) if part) or room.id


@dataclass(frozen=True, slots=True)
class _State:
    """Помещения, марки без грани, строки без подписи и решения вида под блокировкой."""

    rooms: list[WetRoom]
    marks: list[WetMark]
    expl: list[WetExplRow]
    match: rooms_service.DecisionMatch
    frame: FinishFrame

    def room(self, room_id: str) -> WetRoom:
        room = next((item for item in self.rooms if item.id == room_id), None)
        if room is None:
            raise not_found("Помещение")
        return room

    def mark(self, mark_id: str) -> WetMark:
        mark = next((item for item in self.marks if item.id == mark_id), None)
        if mark is None:
            raise not_found("Марка помещения")
        return mark

    def expl_row(self, row_id: str) -> WetExplRow:
        row = next((item for item in self.expl if item.id == row_id), None)
        if row is None:
            raise not_found("Помещение экспликации")
        return row


async def _locked_state(
    session: AsyncSession, key: WetSheetKey, document: WallsDocument, frame: FinishFrame
) -> _State:
    await cad_waterproofing_templates.lock_waterproofing(session, key.project_id)
    decisions = await cad_waterproofing.load_decisions(session, key)
    rooms = [
        *rooms_service.engine_rooms(document.rooms),
        *(rooms_service.manual_room(row, frame) for row in decisions if row.source == "manual"),
    ]
    marks = engine_marks(document.rooms)
    expl = engine_expl(document.rooms)
    match = rooms_service.match_decisions(rooms, marks, expl, frame, decisions)
    return _State(rooms, marks, expl, match, frame)


def _anchor(
    shell: Ring, holes: Sequence[Ring], frame: FinishFrame
) -> tuple[Point, NormalizedPoint]:
    """Точка внутри помещения: в мм вида и нормализованная."""
    inner = representative_point(shell, holes)
    if inner is None:
        raise _invalid("Контур помещения непригоден для решения")
    return inner, _on_page(inner, frame)


def _on_page(at: Point, frame: FinishFrame) -> NormalizedPoint:
    point = mm_to_norm(at, frame)
    if not (0.0 <= point.x <= 1.0 and 0.0 <= point.y <= 1.0):
        raise _invalid("Помещение вне страницы листа")
    return point


def _accepted_as(
    room: WetRoom, body: CadWetRoomDecisionWrite, previous: Sequence[CadWetRoomDecision]
) -> tuple[RoomClass, RoomOwner]:
    """Класс и владелец: названные сейчас, действующего решения или выведенные."""
    room_class, owner = room.auto_class, room.auto_owner
    if (
        len(previous) == 1
        and previous[0].decision == "accepted"
        and not rooms_service.is_outdated(previous[0], room)
    ):
        room_class = rooms_service.decided_class(previous[0])
        owner = rooms_service.decided_owner(previous[0])
    room_class, owner = body.room_class or room_class, body.owner or owner
    if room_class in ("other", "unknown"):
        raise _invalid(f"{_label(room)}: укажите вид мокрого помещения")
    if owner is None:
        raise _invalid(f"{_label(room)}: укажите, чьё помещение - квартиры, арендатора или МОП")
    return room_class, owner


def _check_template(
    templates: Sequence[CadWaterproofingTemplateRead],
    template_id: uuid.UUID | None,
    room_class: RoomClass,
    owner: RoomOwner,
) -> None:
    if template_id is None:
        return
    template = next((item for item in templates if item.id == template_id), None)
    if template is None:
        raise not_found("Состав гидроизоляции")
    if not template_fits(template, room_class, owner):
        raise _invalid(f"Состав «{template.name}» не назначен этому виду помещений или владельцу")


def _upstand_length(room: WetRoom) -> int:
    if room.upstand_length_mm is None:
        raise _invalid(
            f"{_label(room)}: проёмы длиннее периметра, длина завода не определена - "
            "исключите помещение и обведите его вручную"
        )
    return round(room.upstand_length_mm)


async def _decide_engine(
    session: AsyncSession,
    *,
    key: WetSheetKey,
    state: _State,
    room: WetRoom,
    body: CadWetRoomDecisionWrite,
    templates: Sequence[CadWaterproofingTemplateRead],
    user_id: uuid.UUID | None,
) -> None:
    """Решение помещения заменяет все прежние, накрывавшие его (так снимается и конфликт)."""
    previous = state.match.by_room.get(room.id, [])
    room_class, owner = room.auto_class, room.auto_owner
    if body.decision == "accepted":
        room_class, owner = _accepted_as(room, body, previous)
        _check_template(templates, body.template_id, room_class, owner)
        _upstand_length(room)
    area = round(room.area_mm2 or 0.0)
    inner, point = _anchor(room.shell, room.holes, state.frame)
    if area <= 0 or rooms_service.room_at(state.rooms, room.kind, inner) is not room:
        raise _invalid(f"{_label(room)}: контур помещения непригоден для решения")
    for row in previous:
        await session.delete(row)
    length = room.upstand_length_mm
    session.add(
        CadWetRoomDecision(
            project_id=key.project_id,
            revision_id=key.revision_id,
            page_index=key.page_index,
            view=key.view,
            x_norm=point.x,
            y_norm=point.y,
            source="engine",
            room_kind=room.kind,
            decision=body.decision,
            mark=room.mark[:TEXT_MAX],
            name=room.name[:TEXT_MAX],
            room_class=room_class,
            owner=owner,
            auto_class=room.auto_class,
            auto_owner=room.auto_owner,
            area_mm2=area,
            upstand_length_mm=None if length is None else round(length),
            reasons=rooms_service.doubts(room),
            outline=[
                [[x, y] for x, y in ring]
                for ring in views_service.norm_rings(room.rings, state.frame)
            ],
            template_id=body.template_id,
            created_by=user_id,
        )
    )


async def _skip_mark(
    session: AsyncSession,
    *,
    key: WetSheetKey,
    state: _State,
    mark: WetMark,
    body: CadWetRoomDecisionWrite,
    user_id: uuid.UUID | None,
) -> None:
    """«Не считать» марку без грани: лист больше не ждёт по ней контура."""
    label = " ".join(part for part in (mark.source.mark, mark.source.name) if part) or mark.id
    if body.decision != "excluded":
        raise _invalid(f"{label}: у марки нет контура - обведите помещение вручную")
    point = _on_page(mark.source.mark_mm, state.frame)
    for row in state.match.by_mark.get(mark.id, []):
        await session.delete(row)
    session.add(
        CadWetRoomDecision(
            project_id=key.project_id,
            revision_id=key.revision_id,
            page_index=key.page_index,
            view=key.view,
            x_norm=point.x,
            y_norm=point.y,
            source="mark",
            room_kind="mark",
            decision="excluded",
            mark=mark.source.mark[:TEXT_MAX],
            name=mark.source.name[:TEXT_MAX],
            room_class=mark.room_class,
            owner=mark.owner,
            auto_class=mark.room_class,
            auto_owner=mark.owner,
            created_by=user_id,
        )
    )


async def _skip_expl(
    session: AsyncSession,
    *,
    key: WetSheetKey,
    state: _State,
    row: WetExplRow,
    body: CadWetRoomDecisionWrite,
    user_id: uuid.UUID | None,
) -> None:
    """«Не считать» помещение экспликации, которого на плане не нашли. Точки у решения нет."""
    source = row.source
    if body.decision != "excluded":
        label = " ".join(part for part in (source.mark, source.name) if part) or row.id
        raise _invalid(f"{label}: на плане помещение не найдено - обведите его вручную")
    if (previous := state.match.by_expl.get(row.id)) is not None:
        await session.delete(previous)
    session.add(
        CadWetRoomDecision(
            project_id=key.project_id,
            revision_id=key.revision_id,
            page_index=key.page_index,
            view=key.view,
            source=EXPL_SOURCE,
            room_kind=EXPL_SOURCE,
            decision="excluded",
            mark=source.mark[:TEXT_MAX],
            name=source.name[:TEXT_MAX],
            room_class=row.room_class,
            owner=row.owner,
            auto_class=row.room_class,
            auto_owner=row.owner,
            expl_area_m2=source.expl_area_m2,
            created_by=user_id,
        )
    )


def _decide_manual(
    row: CadWetRoomDecision,
    room: WetRoom,
    body: CadWetRoomDecisionWrite,
    templates: Sequence[CadWaterproofingTemplateRead],
) -> None:
    """Ручное помещение уже принято: меняются вид, владелец и состав, величины подтверждаются."""
    if body.decision == "excluded":
        raise _invalid("Ручной контур не исключают, а удаляют")
    room_class = body.room_class or rooms_service.decided_class(row)
    owner = body.owner or rooms_service.decided_owner(row)
    if owner is None or room.area_mm2 is None:
        raise _invalid(f"{_label(room)}: помещение не определено")
    _check_template(templates, body.template_id, room_class, owner)
    row.room_class = row.auto_class = room_class
    row.owner = row.auto_owner = owner
    row.template_id = body.template_id
    row.area_mm2 = round(room.area_mm2)
    row.upstand_length_mm = _upstand_length(room)


async def put_decisions(
    session: AsyncSession,
    *,
    key: WetSheetKey,
    document: WallsDocument,
    frame: FinishFrame | None,
    items: Sequence[CadWetRoomDecisionWrite],
    user_id: uuid.UUID | None,
) -> None:
    """Пачка решений целиком или никак. Сомнительные помещения (`check`) принимают по одному."""
    if frame is None:
        raise DomainError(ErrorCode.CAD_CALIBRATION_REQUIRED, MESSAGE_NO_FRAME)
    state = await _locked_state(session, key, document, frame)
    skips = [item for item in items if item.room_id.startswith(MARK_PREFIX)]
    listed = [item for item in items if item.room_id.startswith(EXPL_PREFIX)]
    pairs = [
        (state.room(item.room_id), item)
        for item in items
        if item not in skips and item not in listed
    ]
    doubtful = [
        _label(room)
        for room, item in pairs
        if room.status == "check" and item.decision == "accepted"
    ]
    if doubtful and len(items) > 1:
        raise _invalid(
            "Помещения с замечаниями движка принимают по одному: " + ", ".join(doubtful[:10])
        )
    # Составы читаются под блокировкой: иначе состав успеют удалить до записи решения.
    templates = await cad_waterproofing_templates.read_templates(session, project_id=key.project_id)
    for item in skips:
        await _skip_mark(
            session, key=key, state=state, mark=state.mark(item.room_id), body=item, user_id=user_id
        )
    for item in listed:
        await _skip_expl(
            session,
            key=key,
            state=state,
            row=state.expl_row(item.room_id),
            body=item,
            user_id=user_id,
        )
    for room, item in pairs:
        if room.kind == "manual":
            _decide_manual(state.match.by_room[room.id][0], room, item, templates)
        else:
            await _decide_engine(
                session,
                key=key,
                state=state,
                room=room,
                body=item,
                templates=templates,
                user_id=user_id,
            )
    await session.flush()


async def add_manual_room(
    session: AsyncSession,
    *,
    key: WetSheetKey,
    document: WallsDocument,
    frame: FinishFrame | None,
    area: views_service.ViewArea | None,
    body: CadWetManualRoomWrite,
    user_id: uuid.UUID | None,
) -> None:
    """Помещение, обведённое человеком: сразу принято, площадь и длину завода считает сервер."""
    if frame is None or area is None:
        raise DomainError(ErrorCode.CAD_CALIBRATION_REQUIRED, MESSAGE_NO_FRAME_MANUAL)
    contour = [[x, y] for x, y in body.contour]
    cad_waterproofing_geometry.check_contour(contour)
    views_service.check_inside(contour, frame, area)
    measure = cad_waterproofing_geometry.measure_contour(contour, body.edges, frame)
    if round(measure.area_mm2) <= 0 or measure.upstand_length_mm is None:
        raise _invalid("Контур помещения не даёт площади")
    _inner, point = _anchor(measure.shell, [], frame)
    state = await _locked_state(session, key, document, frame)
    linked = None
    if body.mark_id is not None:
        mark = state.mark(body.mark_id)
        if mark.whole_kitchen and body.room_class != "kitchen":
            raise _invalid("К марке кухни привязывают кухонную зону: выберите вид «кухня»")
        linked = _on_page(mark.source.mark_mm, frame)
        # Обвели - значит, считают: прежнее «не считать» больше не действует.
        for row in state.match.by_mark.get(mark.id, []):
            await session.delete(row)
    templates = await cad_waterproofing_templates.read_templates(session, project_id=key.project_id)
    _check_template(templates, body.template_id, body.room_class, body.owner)
    session.add(
        CadWetRoomDecision(
            project_id=key.project_id,
            revision_id=key.revision_id,
            page_index=key.page_index,
            view=key.view,
            x_norm=point.x,
            y_norm=point.y,
            source="manual",
            room_kind="manual",
            decision="accepted",
            mark=body.mark,
            name=body.name,
            room_class=body.room_class,
            owner=body.owner,
            auto_class=body.room_class,
            auto_owner=body.owner,
            area_mm2=round(measure.area_mm2),
            upstand_length_mm=round(measure.upstand_length_mm),
            template_id=body.template_id,
            contour=contour,
            edges=[edge.model_dump() for edge in body.edges],
            linked_x_norm=None if linked is None else linked.x,
            linked_y_norm=None if linked is None else linked.y,
            created_by=user_id,
        )
    )
    await session.flush()


async def delete_room(
    session: AsyncSession,
    *,
    key: WetSheetKey,
    document: WallsDocument,
    frame: FinishFrame | None,
    room_id: str,
) -> None:
    """Помещение, марка и строка экспликации снова «не проверены», ручной контур удаляется.

    Кадр ручному контуру не нужен.
    """
    if room_id.startswith(rooms_service.MANUAL_PREFIX):
        await cad_waterproofing_templates.lock_waterproofing(session, key.project_id)
        rows = [
            row
            for row in await cad_waterproofing.load_decisions(session, key)
            if row.source == "manual" and rooms_service.manual_id(row.id) == room_id
        ]
        if not rows:
            raise not_found("Помещение")
    else:
        if frame is None:
            raise DomainError(ErrorCode.CAD_CALIBRATION_REQUIRED, MESSAGE_NO_FRAME)
        state = await _locked_state(session, key, document, frame)
        if room_id.startswith(MARK_PREFIX):
            rows = state.match.by_mark.get(state.mark(room_id).id, [])
        elif room_id.startswith(EXPL_PREFIX):
            skipped = state.match.by_expl.get(state.expl_row(room_id).id)
            rows = [] if skipped is None else [skipped]
        else:
            rows = state.match.by_room.get(state.room(room_id).id, [])
    for row in rows:
        await session.delete(row)
    await session.flush()


async def delete_lost_decisions(
    session: AsyncSession,
    *,
    key: WetSheetKey,
    document: WallsDocument,
    frame: FinishFrame | None,
) -> None:
    """Удалить решения, не нашедшие помещения текущего прогона.

    Помещения не посчитаны или нет кадра - отказ: иначе «потерянными» оказались бы живые решения.
    """
    floor_plan = rooms_service.is_floor_plan(document)
    if not rooms_service.is_settled(document.rooms, floor_plan=floor_plan):
        raise _invalid(MESSAGE_LOST_UNKNOWN)
    if frame is None:
        raise DomainError(ErrorCode.CAD_CALIBRATION_REQUIRED, MESSAGE_LOST_UNKNOWN)
    state = await _locked_state(session, key, document, frame)
    for row in state.match.lost:
        await session.delete(row)
    await session.flush()
