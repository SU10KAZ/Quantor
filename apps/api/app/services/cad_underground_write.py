"""Запись подземной гидроизоляции: части, решения, настройки объекта (ADR-0073).

Записи гидроизоляции одного проекта идут по очереди под общей блокировкой с составами. Пишут по той
ведомости, которую видел человек: её отпечаток изменился - отказ, а не тихая перезапись.
"""

from __future__ import annotations

import uuid
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_underground import (
    MAX_PARTS,
    MAX_PROJECT_POINTS,
    CadUndergroundDecisionsWrite,
    CadUndergroundPartWrite,
    CadUndergroundSettings,
    CadUndergroundSettingsWrite,
    CadUndergroundSheetRef,
)
from app.contracts.cad_underground_params import PartParams, SlopeParams, is_absent
from app.errors import DomainError, ErrorCode, not_found
from app.models import (
    CadUndergroundObject,
    CadUndergroundPart,
    Document,
    DocumentRevision,
    Sheet,
)
from app.services import cad_underground, cad_waterproofing_templates
from app.services.cad_underground_geometry import narrow_size
from app.services.geometry.validity import validate_polygon

MESSAGE_TOO_MANY: Final = f"Частей не больше {MAX_PARTS}"
MESSAGE_TOO_DETAILED: Final = (
    f"Точек во всех частях больше {MAX_PROJECT_POINTS}: обведите участки проще"
)


def _invalid(message: str) -> DomainError:
    return DomainError(ErrorCode.VALIDATION_FAILED, message)


async def _locked(
    session: AsyncSession, project_id: uuid.UUID, seen_sha256: str
) -> cad_underground.UndergroundState:
    """Введённое и калибровки, которые видел человек: дальше запись берёт их отсюда, а не из базы
    заново - иначе решение подтвердило бы масштаб, сменившийся в промежутке."""
    await cad_waterproofing_templates.lock_waterproofing(session, project_id)
    state = await cad_underground.load_state(session, project_id)
    if state.sha256 != seen_sha256:
        raise DomainError(ErrorCode.CAD_UNDERGROUND_OUTDATED)
    return state


async def _check_sheet(
    session: AsyncSession, project_id: uuid.UUID, sheet: CadUndergroundSheetRef
) -> None:
    found = await session.scalar(
        select(Sheet.id)
        .join(DocumentRevision, Sheet.revision_id == DocumentRevision.id)
        .join(Document, DocumentRevision.document_id == Document.id)
        .where(
            Document.project_id == project_id,
            Sheet.revision_id == sheet.revision_id,
            Sheet.page_index == sheet.page_index,
        )
    )
    if found is None:
        raise not_found("Лист")


async def _check_template(
    session: AsyncSession, project_id: uuid.UUID, template_id: uuid.UUID | None
) -> None:
    if template_id is None:
        return
    template = await cad_waterproofing_templates.get_template(
        session, project_id=project_id, template_id=template_id
    )
    if template is None:
        raise not_found("Состав гидроизоляции")
    if template.scope != "underground":
        raise _invalid(f"Состав «{template.name}» не для подземной части")


def _check_shape(body: CadUndergroundPartWrite) -> None:
    """Контур, из которого площади не выйдет, и невозможный скос не сохраняются."""
    if isinstance(body.params, SlopeParams):
        for number, row in enumerate(body.params.rows, start=1):
            size = narrow_size(row)
            if size is not None and min(size) <= 0:
                raise _invalid(f"Строка {number}: скосы сходятся раньше заданной глубины")
    elif body.params.kind == "slab":
        issue = validate_polygon(body.points)
        if issue is not None:
            raise DomainError(ErrorCode.GEOMETRY_INVALID, issue.message, issue=issue.as_payload())
    elif len(set(body.points)) < 2:
        raise _invalid("Участок нулевой длины")


def _stored_params(params: PartParams) -> dict[str, Any]:
    """Параметры для базы. `absent` пишется только когда он есть: прежняя версия портала лишних
    ключей не принимает, и после отката не прочла бы ни одной стены."""
    stored = params.model_dump(mode="json")
    if not is_absent(params):
        stored.pop("absent", None)
    return stored


async def _part(
    session: AsyncSession, project_id: uuid.UUID, part_id: uuid.UUID
) -> CadUndergroundPart:
    row = await session.get(CadUndergroundPart, part_id, populate_existing=True)
    if row is None or row.project_id != project_id:
        raise not_found("Часть подземной гидроизоляции")
    return row


async def save_part(
    session: AsyncSession,
    *,
    project_id: uuid.UUID,
    part_id: uuid.UUID | None,
    body: CadUndergroundPartWrite,
    user_id: uuid.UUID | None,
) -> None:
    """Создать (`part_id` пуст) или заменить часть целиком."""
    _check_shape(body)
    state = await _locked(session, project_id, body.seen_sha256)
    if body.sheet is not None:
        await _check_sheet(session, project_id, body.sheet)
    await _check_template(session, project_id, body.template_id)
    others = sum(len(part.points) for part in state.parts if part.id != part_id)
    if others + len(body.points) > MAX_PROJECT_POINTS:
        raise _invalid(MESSAGE_TOO_DETAILED)
    if part_id is not None:
        row = await _part(session, project_id, part_id)
    else:
        if len(state.parts) >= MAX_PARTS:
            raise _invalid(MESSAGE_TOO_MANY)
        row = CadUndergroundPart(project_id=project_id, created_by=user_id)
        session.add(row)
    sheet = None if body.sheet is None else (body.sheet.revision_id, body.sheet.page_index)
    row.revision_id, row.page_index = (None, None) if sheet is None else sheet
    row.kind = body.params.kind
    row.name = body.name
    row.points = [[x, y] for x, y in body.points]
    row.params = _stored_params(body.params)
    row.source_note = body.source_note
    row.assumption = body.assumption
    row.decision = body.decision
    row.template_id = body.template_id
    row.calibration_id = None
    if sheet is not None and body.params.kind != "slope":
        row.calibration_id = state.calibrations.get(sheet)
    await session.flush()


async def delete_part(
    session: AsyncSession, *, project_id: uuid.UUID, part_id: uuid.UUID, seen_sha256: str
) -> None:
    await _locked(session, project_id, seen_sha256)
    await session.delete(await _part(session, project_id, part_id))
    await session.flush()


async def put_decisions(
    session: AsyncSession, *, project_id: uuid.UUID, body: CadUndergroundDecisionsWrite
) -> None:
    """Решение по нескольким частям; действующая калибровка листа этим подтверждается."""
    state = await _locked(session, project_id, body.seen_sha256)
    rows = [await _part(session, project_id, part_id) for part_id in dict.fromkeys(body.part_ids)]
    for row in rows:
        row.decision = body.decision
        sheet = cad_underground.part_of(row).sheet
        if sheet is not None and row.kind != "slope":
            row.calibration_id = state.calibrations.get(sheet)
    await session.flush()


async def put_settings(
    session: AsyncSession,
    *,
    project_id: uuid.UUID,
    body: CadUndergroundSettingsWrite,
    user_id: uuid.UUID | None,
) -> None:
    await _locked(session, project_id, body.seen_sha256)
    for joint in body.joints:
        await _check_sheet(session, project_id, joint.first)
        await _check_sheet(session, project_id, joint.second)
    row = await session.get(CadUndergroundObject, project_id)
    if row is None:
        row = CadUndergroundObject(project_id=project_id)
        session.add(row)
    fields = body.model_dump(mode="json", include=set(CadUndergroundSettings.model_fields))
    for name, value in fields.items():
        setattr(row, name, value)
    row.updated_by = user_id
    await session.flush()
