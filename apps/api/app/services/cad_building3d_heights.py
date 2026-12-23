"""Высоты перегородок для общего вида здания. Снимок данных до параллельной сборки этажей."""

from __future__ import annotations

import hashlib
import uuid
from collections import defaultdict
from collections.abc import Collection
from dataclasses import dataclass

from pydantic import TypeAdapter
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad import CadFrameRead
from app.contracts.cad_constructions import CadConstructionProps, WallsDocument
from app.models import CadConstructionProps as PropsRow
from app.models import CadZone, PageGeometry, Sheet
from app.services import cad_constructions as calc
from app.services import cad_partitions, cad_zones_review
from app.services.cad_partitions import RoomFootprint, ScopedHeight
from app.services.consistency.doc_questions import DocQuestionCode

View = tuple[uuid.UUID, int, int]
_rooms = TypeAdapter(tuple[RoomFootprint, ...])


@dataclass(frozen=True, slots=True)
class WallInputs:
    props: calc.PropsByKey
    rooms: tuple[RoomFootprint, ...]
    page_pt: tuple[float, float] | None
    answers: tuple[ScopedHeight, ...]

    def cache_key(self) -> tuple[object, ...]:
        # В кеше не оставляем ни контуры комнат, ни тексты ответов. Заголовок вида и кадр
        # уже привязаны к ключам неизменяемых артефактов в _sheet_key.
        return (
            tuple(sorted((k, p.purpose, p.height_override_mm) for k, (p, _) in self.props.items())),
            self.page_pt,
            hashlib.sha256(_rooms.dump_json(self.rooms)).digest(),
            tuple(
                (a.scope_building, a.scope_section, a.height.height_mm if a.height else None)
                for a in self.answers
            ),
        )

    def resolve(
        self, document: WallsDocument, frame: CadFrameRead | None, levels: calc.EffectiveLevels
    ) -> WallDecisions:
        zones = (
            cad_partitions.partition_zones_mm(self.rooms, frame, *self.page_pt)
            if frame is not None and self.page_pt is not None
            else []
        )
        answer = cad_partitions.height_for_view(self.answers, document.heights.title)
        context = calc.PartitionContext(zones, answer)
        classes = calc.classify_partitions(document.constructions, self.props, zones)
        rules = calc.partition_heights_by_id(classes, context)
        heights: dict[str, int] = {}
        pending: set[str] = set()
        defaults = CadConstructionProps()
        for key in rules.keys() | self.props.keys():
            props = self.props.get(key, (defaults, False))[0]
            chosen = calc.construction_height(props, levels, rules.get(key))
            if chosen.basis not in ("manual", "apartment_partition", "partition_unresolved"):
                continue  # обычный верх определяют отметки и соседние этажи после совмещения
            if chosen.height_mm is None:
                pending.add(key)
            else:
                heights[key] = chosen.height_mm
        review = calc.review_openings(document, rules, self.props, levels)
        return WallDecisions(
            heights,
            pending,
            review.pending | review.marker_gaps,
            [*calc.partition_warnings(context, rules, self.props), *review.warnings],
        )


@dataclass(frozen=True, slots=True)
class WallDecisions:
    heights: dict[str, int]
    pending: set[str]
    skipped_openings: frozenset[str]
    warnings: list[tuple[str, str]]


async def load_inputs(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    views: Collection[View],
) -> dict[View, WallInputs]:
    """По одному запросу на параметры, зоны с размерами страниц и ответы для всех видов."""
    revisions = {key[0] for key in views}
    if not revisions:
        return {}
    props: dict[View, dict[str, tuple[CadConstructionProps, bool]]] = defaultdict(dict)
    for row in await session.scalars(
        select(PropsRow)
        .where(
            PropsRow.workspace_id == workspace_id,
            PropsRow.revision_id.in_(revisions),
            PropsRow.props["height_override_mm"].astext.is_not(None)
            | PropsRow.props["purpose"].astext.is_not(None),
        )
        .execution_options(populate_existing=True)
    ):
        value = CadConstructionProps.model_validate(row.props)
        if value.height_override_mm is not None or value.purpose is not None:
            props[row.revision_id, row.page_index, row.view][row.construction_key] = (
                value,
                row.accepted,
            )
    rooms: dict[tuple[uuid.UUID, int], list[RoomFootprint]] = defaultdict(list)
    sizes: dict[tuple[uuid.UUID, int], tuple[float, float]] = {}
    rows = await session.execute(
        select(CadZone, PageGeometry.display_width_pt, PageGeometry.display_height_pt)
        .join(
            Sheet,
            (Sheet.revision_id == CadZone.revision_id) & (Sheet.page_index == CadZone.page_index),
        )
        .join(PageGeometry, PageGeometry.sheet_id == Sheet.id)
        .where(
            CadZone.workspace_id == workspace_id,
            CadZone.project_id == project_id,
            CadZone.revision_id.in_(revisions),
            CadZone.kind.in_(cad_partitions.ROOM_KINDS),
            CadZone.quality_status != cad_zones_review.QUALITY_FAILED,
        )
        .order_by(CadZone.id)
        .execution_options(populate_existing=True)
    )
    for zone, width, height in rows:
        if len(zone.points) >= 3:
            page = (zone.revision_id, zone.page_index)
            rooms[page].append(RoomFootprint.from_zone(zone))
            sizes[page] = (float(width), float(height))
    answers = (
        await cad_partitions.height_answers(
            session, project_id=project_id, code=DocQuestionCode.APARTMENT_PARTITION_HEIGHT
        )
        if rooms
        else ()
    )
    return {
        key: WallInputs(
            props.get(key, {}),
            tuple(rooms.get(key[:2], [])),
            sizes.get(key[:2]),
            answers if key[:2] in rooms else (),
        )
        for key in views
        if key in props or key[:2] in rooms
    }
