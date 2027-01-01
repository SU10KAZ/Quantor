"""Вход классификации внутриквартирных перегородок: ответ «Вопросов к документации» и зоны листа.

Высоту маячного ряда (ПЗ АР: перегородки выкладываются «маячным рядом» высотой 188 мм, на всю
высоту их возводит собственник) принимает человек в «Вопросах к документации»; здесь
проверяется область принятого ответа и переводятся в мм DXF зоны помещений листа (квартиры и МОП) по
кадру вида - тем же кодом, что у зон двери 3D-вида. Классификация и выбор высоты - чистые функции
`cad_constructions`. Модель чисел не выдаёт; ответ `norm_assumption` и «в проекте нет» не берутся.
Нет кадра вида или зон - зон нет, причина видна как предупреждение `apartment_zones_missing`.
Там же читается ответ «Отделка квартир» (`without_finish` - квартиры сдаются без отделки):
внутриквартирные двери и отделка квартир не учитываются; нет ответа - ничего не исключается.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad import CadFrameRead
from app.contracts.cad_constructions import CadSheetFloorTitle
from app.errors import ErrorCode, http_error
from app.models import CadZone, DocQuestionAnswer, Job
from app.services import cad as cad_service
from app.services import cad_floor3d, cad_views, cad_zones, cad_zones_review
from app.services.cad_constructions import (
    FINISHING_WITH,
    FINISHING_WITHOUT,
    ApartmentFinishing,
    PartitionContext,
    PartitionHeight,
    PartitionZone,
)
from app.services.consistency.doc_questions import DocQuestionCode, question_by_code
from app.storage.base import ObjectNotFoundError, ObjectStorage, StorageUnavailableError

ROOM_KINDS: Final = ("room_apartment", "room_mop")
# Ответы, которые считаются подтверждёнными данными проекта; `document` - прочитано из документа.
_ANSWER_SOURCES: Final = ("document", "manual")

# Контракт ADR-0078 нужен и в образе API без инструментов офлайн-сборки IFC.
_CAD_VALUE_SOURCES: Final = {
    "manual": "confirmed",
    "observed": "auto_parsed",
    "document": "auto_parsed",
    "facade": "auto_parsed",
    "derived": "rule_derived",
    "derived_stack": "rule_derived",
    "ai_resolved": "ai_resolved",
    "ai_coordination": "ai_resolved",
    "assumption": "skill_assumption",
    "norm_assumption": "skill_assumption",
    "inferred": "skill_assumption",
    "default": "skill_assumption",
}


def map_cad_value_source(source: str) -> str:
    try:
        return _CAD_VALUE_SOURCES[source]
    except KeyError as error:
        raise ValueError("Неизвестный источник параметра CAD") from error


def resolution_source(source: str | None) -> str | None:
    return None if source is None else map_cad_value_source(source)


def _exact_height(value: object) -> int | None:
    if not isinstance(value, dict) or value.get("qualifier") is not None:
        return None
    numbers = value.get("numbers")
    if not isinstance(numbers, list) or len(numbers) != 1:
        return None
    first = numbers[0]
    return first if isinstance(first, int) and not isinstance(first, bool) else None


@dataclass(frozen=True, slots=True)
class ScopedHeight:
    """Снимок ответа для проверки области уже после чтения заголовка из walls.json."""

    scope_building: str | None
    scope_section: str | None
    height: PartitionHeight | None


async def _answer_rows(
    session: AsyncSession,
    *,
    project_id: uuid.UUID,
    code: DocQuestionCode,
) -> list[DocQuestionAnswer]:
    rows = await session.scalars(
        select(DocQuestionAnswer)
        .where(
            DocQuestionAnswer.project_id == project_id,
            DocQuestionAnswer.question_code == code.value,
            DocQuestionAnswer.source.in_(_ANSWER_SOURCES),
        )
        .order_by(DocQuestionAnswer.confirmed_at.desc(), DocQuestionAnswer.id)
        .execution_options(populate_existing=True)
    )
    return list(rows)


def _applicable_answers[T: (DocQuestionAnswer, ScopedHeight)](
    rows: Sequence[T], title: CadSheetFloorTitle | None
) -> list[T]:
    """При неизвестной области нельзя исключить локальное исключение."""
    building = title.corps if title else None
    section = title.section if title else None
    applicable: list[T] = []
    for row in rows:
        scope = ((row.scope_building, building), (row.scope_section, section))
        if any(
            required is not None and actual and required != actual for required, actual in scope
        ):
            continue
        if any(required is not None and not actual for required, actual in scope):
            return []
        applicable.append(row)
    return applicable


async def height_answers(
    session: AsyncSession,
    *,
    project_id: uuid.UUID,
    code: DocQuestionCode,
) -> tuple[ScopedHeight, ...]:
    question = question_by_code(code)
    rows = await _answer_rows(session, project_id=project_id, code=code)
    answers = []
    for row in rows:
        number = _exact_height(row.value)
        height = None
        if number is not None and question.min_mm <= number <= question.max_mm:
            height = PartitionHeight(
                height_mm=number,
                source="observed" if row.source == "document" else "manual",
                answer_id=row.id,
                file_name=row.file_name,
                page_index=row.page_index,
                quote=row.quote,
            )
        # Невалидный ответ тоже участвует в проверке конфликтов своей области.
        answers.append(ScopedHeight(row.scope_building, row.scope_section, height))
    return tuple(answers)


def height_for_view(
    answers: Sequence[ScopedHeight], title: CadSheetFloorTitle | None
) -> PartitionHeight | None:
    """Единая принятая высота для вида. Дата не разрешает конфликт областей."""
    applicable = _applicable_answers(answers, title)
    if not applicable:
        return None
    first = applicable[0].height
    if first is None or any(
        row.height is None or row.height.height_mm != first.height_mm for row in applicable
    ):
        return None
    return first


async def accepted_answer_height(
    session: AsyncSession,
    *,
    project_id: uuid.UUID,
    code: DocQuestionCode,
    title: CadSheetFloorTitle | None = None,
) -> PartitionHeight | None:
    return height_for_view(await height_answers(session, project_id=project_id, code=code), title)


async def apartment_partition_height(
    session: AsyncSession, *, project_id: uuid.UUID, title: CadSheetFloorTitle | None = None
) -> PartitionHeight | None:
    """Принятая высота маячного ряда внутриквартирных перегородок."""
    return await accepted_answer_height(
        session, project_id=project_id, code=DocQuestionCode.APARTMENT_PARTITION_HEIGHT, title=title
    )


async def lift_door_height(
    session: AsyncSession, *, project_id: uuid.UUID, title: CadSheetFloorTitle | None = None
) -> PartitionHeight | None:
    """Принятая высота проёма двери шахты лифта."""
    return await accepted_answer_height(
        session, project_id=project_id, code=DocQuestionCode.LIFT_DOOR_HEIGHT, title=title
    )


def _answer_code(value: Any) -> str | None:
    code = value.get("code") if isinstance(value, dict) else None
    return code if code in (FINISHING_WITHOUT, FINISHING_WITH) else None


async def apartment_finishing(
    session: AsyncSession, *, project_id: uuid.UUID, title: CadSheetFloorTitle | None = None
) -> ApartmentFinishing | None:
    """Без однозначного ответа для вида не исключаем внутриквартирные двери."""
    rows = _applicable_answers(
        await _answer_rows(
            session, project_id=project_id, code=DocQuestionCode.APARTMENT_FINISHING
        ),
        title,
    )
    result: ApartmentFinishing | None = None
    for row in rows:
        code = _answer_code(row.value)
        if code is None or (result is not None and result.code != code):
            return None
        if result is not None:
            continue
        result = ApartmentFinishing(
            code=code,
            source="observed" if row.source == "document" else "manual",
            answer_id=row.id,
            file_name=row.file_name,
            page_index=row.page_index,
            quote=row.quote,
        )
    return result


async def apartment_without_finish(session: AsyncSession, *, project_id: uuid.UUID) -> bool:
    """Принят ответ «Отделка квартир: без отделки»; нет ответа - `False` (ничего не исключается)."""
    answer = await apartment_finishing(session, project_id=project_id)
    return answer is not None and answer.without_finish


async def _artifact_json(
    storage: ObjectStorage, parent: Job, revision_id: uuid.UUID, attempt: int, name: str
) -> Any:
    artifact = cad_service.find_artifact(parent, name, attempt)
    if artifact is None:
        return None
    key = cad_service.artifact_storage_key(revision_id, parent.id, attempt, name)
    if artifact.get("key") != key:
        return None
    try:
        return await cad_views.read_json(storage, key)
    except ObjectNotFoundError:
        return None
    except StorageUnavailableError as error:
        raise http_error(ErrorCode.STORAGE_UNAVAILABLE) from error
    except (cad_views.ArtifactTooLargeError, ValueError):
        return None


@dataclass(frozen=True, slots=True)
class RoomFootprint:
    kind: str
    apartment_no: str | None
    room_type: str | None
    points: tuple[tuple[float, float], ...]

    @classmethod
    def from_zone(cls, zone: CadZone) -> RoomFootprint:
        return cls(
            zone.kind,
            zone.apartment_no,
            cad_zones.effective_room_type(zone.kind, zone.room_type, zone.name)[0],
            tuple((x, y) for x, y in zone.points),
        )


def partition_zones_mm(
    rooms: Sequence[RoomFootprint], frame: CadFrameRead, width_pt: float, height_pt: float
) -> list[PartitionZone]:
    origin = frame.origin_pt
    factor = frame.mm_per_pdf_point
    if not frame.confirmed or origin is None or factor is None:
        return []
    mapped = cad_floor3d.room_zones_to_mm(
        [cad_floor3d.RoomZoneNormalized(room.kind, room.points) for room in rooms],
        page_width_pt=width_pt,
        page_height_pt=height_pt,
        origin_pt=origin,
        mm_per_pdf_point=factor,
    )
    return [
        PartitionZone(room.kind, room.apartment_no, [[x, y] for x, y in mm.shell], room.room_type)
        for room, mm in zip(rooms, mapped, strict=True)
    ]


async def sheet_partition_zones(
    session: AsyncSession,
    storage: ObjectStorage,
    *,
    parent: Job,
    revision_id: uuid.UUID,
    page_index: int,
    view: int,
) -> list[PartitionZone]:
    """Зоны квартир и МОП листа в мм DXF вида; нет зон, кадра или геометрии страницы - пусто."""
    # Зоны, отклонённые сверкой с экспликацией, перегородки не классифицируют до принятия.
    rows = [
        zone
        for zone in cad_zones_review.usable(
            await cad_zones.list_zones(session, revision_id=revision_id, page_index=page_index)
        )
        if zone.kind in ROOM_KINDS and len(zone.points) >= 3
    ]
    if not rows:
        return []
    attempt = cad_service.current_result(parent).get("attempt")
    if type(attempt) is not int:
        return []
    folder = cad_service.view_folder(page_index, view)
    scale = cad_views.scale_from(
        await _artifact_json(storage, parent, revision_id, attempt, f"{folder}/scale.json")
    )
    checks = await _artifact_json(
        storage, parent, revision_id, attempt, f"{folder}/cad_checks.json"
    )
    frame = cad_views.frame_from(scale, checks)
    page = (
        await cad_zones.page_scales(session, revision_id=revision_id, page_indexes={page_index})
    ).get(page_index)
    geometry = None if page is None else page.geometry
    if geometry is None:
        return []
    return partition_zones_mm(
        [RoomFootprint.from_zone(zone) for zone in rows],
        frame,
        float(geometry.display_width_pt),
        float(geometry.display_height_pt),
    )


async def load_partition_context(
    session: AsyncSession,
    storage: ObjectStorage,
    *,
    project_id: uuid.UUID,
    parent: Job,
    revision_id: uuid.UUID,
    page_index: int,
    view: int,
    title: CadSheetFloorTitle | None,
) -> PartitionContext:
    """Маячный ряд, дверь лифта, отделка квартир и зоны помещений листа: вход расчёта и 3D этажа."""
    height = await apartment_partition_height(session, project_id=project_id, title=title)
    lift_height = await lift_door_height(session, project_id=project_id, title=title)
    finishing = await apartment_finishing(session, project_id=project_id, title=title)
    zones = await sheet_partition_zones(
        session,
        storage,
        parent=parent,
        revision_id=revision_id,
        page_index=page_index,
        view=view,
    )
    return PartitionContext(
        zones=zones, height=height, lift_door_height=lift_height, finishing=finishing
    )
